from typing import Annotated, Literal

import sqlalchemy
from pydantic import AwareDatetime, BaseModel, Field

from infonium.anchor import Anchor
from infonium.document import Tagged, TextRange
from infonium.finding.hits import MarkedText, Needle, excerpt, found_in, sentence_holding
from infonium.finding.index import Holder, Place, indexed_text_table
from infonium.finding.ranking import RankedHolder
from infonium.library import (
    TIMESTAMP,
    Item,
    Origin,
    OwnerTransaction,
    Read,
    item_table,
    kept_document_id,
    media_type_table,
)
from infonium.note import (
    OPENING_CHARACTERS,
    kept_changed,
    kept_opening,
    kept_title,
    note_passage_table,
    note_table,
)

# What a search shows of each item and note it found.

# What is read of a note for the words to mark in it: this many of its texts that hold words of
# the query at most, and this many words they hold.
MOST_MARKED_TEXTS = 20
MOST_MARKED_WORDS = 20
SOURCE = "source"


class TranslatedHit(BaseModel):
    # A hit in the translation: what the stretch of the source at the anchor says in the reading
    # language, and the sentence of it that holds the hit.
    text: str
    sentence: TextRange


class FoundPassage(BaseModel):
    # The passage of an item that holds a hit: the sentence shown, the words of the query marked
    # in it, and where it stands in the item's document, as a citation's anchor gives it. A hit in
    # the translation is anchored at the stretch of the source that the translation's text says.
    words: MarkedText
    anchor: Anchor
    translation: TranslatedHit | None


class FoundItem(Tagged):
    # An item that holds every word of the query, with its title, the words of the query marked in
    # it, and the passage that holds them best; none where its title alone holds them all.
    kind: Literal[Holder.ITEM] = Holder.ITEM
    id: str
    title: MarkedText
    origin: Origin
    added: AwareDatetime
    media_type: str | None
    passage: FoundPassage | None


class FoundNote(Tagged):
    # A note that holds every word of the query: its title, the words of the query marked in it,
    # how its Markdown begins, the sentence that holds them best, none where its title alone
    # holds them all, the words of it that hit, for the note to mark, how many items it cites, and
    # when it was changed.
    kind: Literal[Holder.NOTE] = Holder.NOTE
    id: str
    title: MarkedText
    opening: str
    sentence: MarkedText | None
    words: list[str]
    cites: int
    changed: AwareDatetime


Found = Annotated[FoundItem | FoundNote, Field(discriminator="kind")]


class Findings(BaseModel):
    # A page of what a search found, best first, with how many items and notes it found in all,
    # whether more follow the page, and whether a part of the library is not searched yet.
    building: bool
    items: int
    notes: int
    found: list[Found]
    more: bool


class HitText(BaseModel):
    # A text of an item that holds a hit, as the passage shown of it is made: where it stands, and,
    # of a segment of a translation, the text of the block it translates.
    place: Place
    document_id: str
    block_number: int | None
    segment_start: int | None
    segment_end: int | None
    text: str
    source: str | None


def found_passage(hit: HitText, needles: list[Needle]) -> FoundPassage | None:
    # The passage shown of a text that holds a hit; none of a title, which is shown as the title.
    found = found_in(hit.text, needles)
    sentence = sentence_holding(hit.text, found)
    match hit:
        case HitText(place=Place.TEXT, block_number=int(block_number)):
            anchor = Anchor(
                document_id=hit.document_id,
                block_number=block_number,
                start=sentence.start,
                end=sentence.end,
                quote=hit.text[sentence.start : sentence.end],
            )
            return FoundPassage(words=excerpt(hit.text, found), anchor=anchor, translation=None)
        case HitText(
            place=Place.TRANSLATION,
            block_number=int(block_number),
            segment_start=int(start),
            segment_end=int(end),
            source=str(source),
        ):
            anchor = Anchor(
                document_id=hit.document_id,
                block_number=block_number,
                start=start,
                end=end,
                quote=source[start:end],
            )
            return FoundPassage(
                words=excerpt(hit.text, found),
                anchor=anchor,
                translation=TranslatedHit(text=hit.text, sentence=sentence),
            )
        case _:
            return None


def hit_texts(transaction: OwnerTransaction, text_ids: list[int]) -> dict[int, HitText]:
    # The texts of items that hold hits, each of a translation with the text of its block.
    texts = indexed_text_table
    source = indexed_text_table.alias(SOURCE)
    rows = transaction.connection.execute(
        sqlalchemy.select(
            texts.c.id,
            texts.c.place,
            texts.c.document_id,
            texts.c.block_number,
            texts.c.segment_start,
            texts.c.segment_end,
            texts.c.text,
            source.c.text.label(SOURCE),
        )
        .outerjoin(
            source,
            sqlalchemy.and_(
                texts.c.place == Place.TRANSLATION,
                source.c.owner == texts.c.owner,
                source.c.holder_id == texts.c.holder_id,
                source.c.place == Place.TEXT,
                source.c.document_id == texts.c.document_id,
                source.c.block_number == texts.c.block_number,
            ),
        )
        .where(texts.c.owner == transaction.owner, texts.c.id.in_(text_ids))
    ).all()
    return {row.id: HitText.model_validate(row, from_attributes=True) for row in rows}


def found_items(
    transaction: OwnerTransaction, ranked: list[RankedHolder], needles: list[Needle]
) -> dict[str, FoundItem]:
    texts = hit_texts(transaction, [holder.text_id for holder in ranked])
    best = {holder.holder_id: texts[holder.text_id] for holder in ranked}
    rows = transaction.connection.execute(
        sqlalchemy.select(item_table.c.body, media_type_table.c.media_type)
        .outerjoin(media_type_table, media_type_table.c.document_id == kept_document_id)
        .where(item_table.c.owner == transaction.owner, item_table.c.id.in_(list(best)))
    ).all()
    found = {}
    for body, media_type in rows:
        item = Item.model_validate_json(body)
        if not isinstance(item.reading, Read):
            raise TypeError(f"item {item.id} holds no document, though the index holds its own")
        found[item.id] = FoundItem(
            id=item.id,
            title=MarkedText(text=item.reading.title, found=found_in(item.reading.title, needles)),
            origin=item.origin,
            added=item.added,
            media_type=media_type,
            passage=found_passage(best[item.id], needles),
        )
    return found


def marked_words(texts: list[str], needles: list[Needle]) -> list[str]:
    # The words of the texts that hit, as they are written there, each once.
    words = (
        text[hit.start : hit.end]
        for text in texts[:MOST_MARKED_TEXTS]
        for hit in found_in(text, needles)
    )
    return list(dict.fromkeys(words))[:MOST_MARKED_WORDS]


def found_notes(
    transaction: OwnerTransaction, ranked: list[RankedHolder], needles: list[Needle]
) -> dict[str, FoundNote]:
    owner = transaction.owner
    hits = {holder.holder_id: holder.hit_texts[:MOST_MARKED_TEXTS] for holder in ranked}
    best = {holder.holder_id: holder.text_id for holder in ranked}
    read = {*best.values(), *(text for held in hits.values() for text in held)}
    texts = {
        text_id: (place, text)
        for text_id, place, text in transaction.connection.execute(
            sqlalchemy.select(
                indexed_text_table.c.id, indexed_text_table.c.place, indexed_text_table.c.text
            ).where(indexed_text_table.c.owner == owner, indexed_text_table.c.id.in_(read))
        )
    }
    cites = (
        sqlalchemy.select(sqlalchemy.func.count(note_passage_table.c.item_id.distinct()))
        .where(
            note_passage_table.c.owner == owner,
            note_passage_table.c.note_id == note_table.c.id,
        )
        .scalar_subquery()
    )
    rows = transaction.connection.execute(
        sqlalchemy.select(note_table.c.id, kept_title, kept_opening, kept_changed, cites).where(
            note_table.c.owner == owner, note_table.c.id.in_(list(best))
        )
    ).all()
    found = {}
    for note_id, title, opening, changed, cited in rows:
        place, best_text = texts[best[note_id]]
        found[note_id] = FoundNote(
            id=note_id,
            title=MarkedText(text=title, found=found_in(title, needles)),
            opening=opening[:OPENING_CHARACTERS],
            sentence=(
                excerpt(best_text, found_in(best_text, needles)) if place == Place.TEXT else None
            ),
            words=marked_words([texts[text][1] for text in hits[note_id]], needles),
            cites=cited,
            changed=TIMESTAMP.validate_python(changed),
        )
    return found
