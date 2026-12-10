from enum import StrEnum

import sqlalchemy
from pydantic import AwareDatetime, BaseModel

from infonium.finding.hits import SoughtPart
from infonium.finding.index import (
    Holder,
    Place,
    finding_words,
    indexable_document_id,
    indexed_item_table,
    indexed_text_table,
)
from infonium.library import TIMESTAMP, OwnerTransaction, item_table
from infonium.marks import outside_trash
from infonium.note import kept_changed, note_table
from infonium.search import MATERIALIZED, RANK_LABEL, ROW_ID

# Which of an owner's items and notes hold every part of a query, and in what order they are
# given.

# A title's match counts this many times a text's, by which an item or a note whose title holds
# words of the query comes before one whose text holds them alike.
TITLE_WEIGHT = 2.0
# Scores that round alike to this many places after the point are taken as equal, and the item
# added last or the note changed last comes first.
SCORE_DIGITS = 1
# What the steps of a search call what they hand on.
MATCHED = "matched_{part}"
HITS = "hits"
FOUND = "found"
PER_TEXT = "per_text"
PER_PART = "per_part"
HOLDERS = "holders"
BEST = "best"
TEXT_ID = "text_id"
PART = "part"
HELD = "held"
SCORE = "score"
ORDER = "place_in_order"
TITLED = "titled"
HIT_TEXTS = "hit_texts"
RECENCY = "recency"
LISTED_IDS = ","
HIT_LISTS = "hit_lists"
NUMBER = "number_in_holder"
# How many of a note's texts that hold words of the query are read for the words to mark in it,
# at most: those it was given first, so that a note of many such lines costs a search no more
# than a note of a few.
MOST_MARKED_TEXTS = 20

# Which of the owner's items a search finds: every one that holds the document it was taken into
# the index with. Items that a search must not find, as those in a trash, are left out here.
SEARCHABLE_ITEM = outside_trash(item_table.c.id, item_table.c.owner)


class Sought(StrEnum):
    # What a search finds: items and notes, items alone, or notes alone.
    ALL = "all"
    ITEMS = "items"
    NOTES = "notes"


SOUGHT_HOLDERS = {
    Sought.ALL: {Holder.ITEM, Holder.NOTE},
    Sought.ITEMS: {Holder.ITEM},
    Sought.NOTES: {Holder.NOTE},
}


class RankedHolder(BaseModel):
    # An item or a note that holds every word of the query, as it is ranked: its score, lower
    # being better, whether its title holds every word, its text that holds the words best, the
    # texts of a note that hold any, and when it was added or changed.
    holder: Holder
    holder_id: str
    score: float
    titled: bool
    text_id: int
    hit_texts: list[int]
    recency: AwareDatetime


def rank_order(ranked: RankedHolder) -> tuple[bool, float, float]:
    # Whatever holds every word in its title first; then the better score, by how many of the
    # query's words its texts hold, how rare they are and how short the texts that hold them,
    # titles above text (bm25); then the one added or changed last.
    return (not ranked.titled, round(ranked.score, SCORE_DIGITS), -ranked.recency.timestamp())


def matched_texts(transaction: OwnerTransaction, parts: list[SoughtPart]) -> sqlalchemy.CTE:
    # Each of the owner's texts that a part of the query matches, once for each part, with how
    # well it matches. Each part is matched by itself first: joined to the texts in one query,
    # SQLite would match it again for every text.
    words = finding_words(transaction.owner)
    table = sqlalchemy.literal_column(words.name, sqlalchemy.String)
    matched = [
        sqlalchemy.select(
            words.c[ROW_ID].label(TEXT_ID),
            sqlalchemy.literal(number).label(PART),
            sqlalchemy.func.bm25(table).label(RANK_LABEL),
        )
        .where(table.op("MATCH")(part.expression))
        .cte(MATCHED.format(part=number))
        .prefix_with(MATERIALIZED)
        for number, part in enumerate(parts)
    ]
    return sqlalchemy.union_all(*(sqlalchemy.select(each) for each in matched)).cte(HITS)


def ranked_holders(
    transaction: OwnerTransaction, parts: list[SoughtPart], language: str
) -> list[RankedHolder]:
    # The owner's items and notes whose texts hold every part of the query between them, the
    # translations in the reading language alone among them.
    texts = indexed_text_table
    hits = matched_texts(transaction, parts)
    weighted = sqlalchemy.case(
        (texts.c.place == Place.TITLE, hits.c[RANK_LABEL] * TITLE_WEIGHT),
        else_=hits.c[RANK_LABEL],
    )
    found = (
        sqlalchemy.select(
            texts.c.holder,
            texts.c.holder_id,
            texts.c.id,
            texts.c.place,
            hits.c[PART],
            weighted.label(RANK_LABEL),
        )
        .select_from(hits)
        .join(texts, texts.c.id == hits.c[TEXT_ID])
        .where(
            texts.c.owner == transaction.owner,
            sqlalchemy.or_(texts.c.language.is_(None), texts.c.language == language),
        )
        .cte(FOUND)
    )
    per_text = (
        sqlalchemy.select(
            found.c.holder,
            found.c.holder_id,
            found.c.id,
            found.c.place,
            sqlalchemy.func.count().label(HELD),
            sqlalchemy.func.sum(found.c[RANK_LABEL]).label(RANK_LABEL),
        )
        .group_by(found.c.id)
        .cte(PER_TEXT)
    )
    per_part = (
        sqlalchemy.select(
            found.c.holder,
            found.c.holder_id,
            sqlalchemy.func.min(found.c[RANK_LABEL]).label(RANK_LABEL),
        )
        .group_by(found.c.holder, found.c.holder_id, found.c[PART])
        .cte(PER_PART)
    )
    holders = (
        sqlalchemy.select(
            per_part.c.holder,
            per_part.c.holder_id,
            sqlalchemy.func.sum(per_part.c[RANK_LABEL]).label(SCORE),
        )
        .group_by(per_part.c.holder, per_part.c.holder_id)
        .having(sqlalchemy.func.count() == len(parts))
        .cte(HOLDERS)
    )
    return held_ranks(
        transaction, holders, best_texts(per_text, len(parts)), marked_texts(per_text)
    )


def best_texts(per_text: sqlalchemy.CTE, parts: int) -> sqlalchemy.CTE:
    # Each holder's texts in the order they show the hit: those that hold more parts of the query
    # first, a title last, then the better match. With each, whether the holder's title holds
    # every part.
    holder = (per_text.c.holder, per_text.c.holder_id)
    title = per_text.c.place == Place.TITLE
    return sqlalchemy.select(
        per_text.c.holder,
        per_text.c.holder_id,
        per_text.c.id,
        sqlalchemy.func.row_number()
        .over(
            partition_by=holder,
            order_by=(per_text.c[HELD].desc(), title, per_text.c[RANK_LABEL]),
        )
        .label(ORDER),
        sqlalchemy.func.max(title & (per_text.c[HELD] == parts))
        .over(partition_by=holder)
        .label(TITLED),
    ).cte(BEST)


def marked_texts(per_text: sqlalchemy.CTE) -> sqlalchemy.CTE:
    # The first texts of each note that hold any part of the query, by their ids, listed once for
    # the note: a list on each of its texts would cost a search the square of their number.
    numbered = (
        sqlalchemy.select(
            per_text.c.holder,
            per_text.c.holder_id,
            per_text.c.id,
            sqlalchemy.func.row_number()
            .over(partition_by=(per_text.c.holder, per_text.c.holder_id), order_by=per_text.c.id)
            .label(NUMBER),
        )
        .where(per_text.c.holder == Holder.NOTE)
        .subquery()
    )
    return (
        sqlalchemy.select(
            numbered.c.holder,
            numbered.c.holder_id,
            sqlalchemy.func.group_concat(numbered.c.id).label(HIT_TEXTS),
        )
        .where(numbered.c[NUMBER] <= MOST_MARKED_TEXTS)
        .group_by(numbered.c.holder, numbered.c.holder_id)
        .cte(HIT_LISTS)
    )


def held_ranks(
    transaction: OwnerTransaction,
    holders: sqlalchemy.CTE,
    best: sqlalchemy.CTE,
    listed: sqlalchemy.CTE,
) -> list[RankedHolder]:
    # The holders that the owner's library holds as they were taken in: an item that holds the
    # same document still, and a search may find, and a note.
    owner = transaction.owner
    rows = transaction.connection.execute(
        sqlalchemy.select(
            holders.c.holder,
            holders.c.holder_id,
            holders.c[SCORE],
            best.c[TITLED],
            best.c.id,
            listed.c[HIT_TEXTS],
            sqlalchemy.func.coalesce(item_table.c.added, kept_changed).label(RECENCY),
        )
        .select_from(holders)
        .join(
            best,
            sqlalchemy.and_(
                best.c.holder == holders.c.holder,
                best.c.holder_id == holders.c.holder_id,
                best.c[ORDER] == 1,
            ),
        )
        .outerjoin(
            listed,
            sqlalchemy.and_(
                listed.c.holder == holders.c.holder, listed.c.holder_id == holders.c.holder_id
            ),
        )
        .outerjoin(
            indexed_item_table,
            sqlalchemy.and_(
                holders.c.holder == Holder.ITEM,
                indexed_item_table.c.item_id == holders.c.holder_id,
            ),
        )
        .outerjoin(
            item_table,
            sqlalchemy.and_(
                item_table.c.id == indexed_item_table.c.item_id,
                item_table.c.owner == owner,
                indexable_document_id == indexed_item_table.c.document_id,
                SEARCHABLE_ITEM,
            ),
        )
        .outerjoin(
            note_table,
            sqlalchemy.and_(
                holders.c.holder == Holder.NOTE,
                note_table.c.id == holders.c.holder_id,
                note_table.c.owner == owner,
            ),
        )
        .where(sqlalchemy.or_(item_table.c.id.is_not(None), note_table.c.id.is_not(None)))
    ).all()
    return [
        RankedHolder(
            holder=holder,
            holder_id=holder_id,
            score=score,
            titled=bool(titled),
            text_id=text_id,
            hit_texts=[int(text) for text in hit_texts.split(LISTED_IDS)] if hit_texts else [],
            recency=TIMESTAMP.validate_python(recency),
        )
        for holder, holder_id, score, titled, text_id, hit_texts, recency in rows
    ]


def page_of(
    ranked: list[RankedHolder], sought: Sought, offset: int, limit: int
) -> list[RankedHolder]:
    chosen = [holder for holder in ranked if holder.holder in SOUGHT_HOLDERS[sought]]
    return chosen[offset : offset + limit]
