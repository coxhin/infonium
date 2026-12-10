import sqlalchemy
from pydantic import BaseModel

from infonium.document import Document
from infonium.finding.changes import Change, ChangeKind, change_table
from infonium.finding.index import (
    Holder,
    IndexedText,
    Place,
    has_words,
    held_by,
    indexable_document_id,
    indexable_title,
    indexed_item_table,
    indexed_note_table,
    indexed_text_table,
    keep_texts,
    make_words,
    take_out,
)
from infonium.library import (
    OwnerTransaction,
    document_table,
    item_table,
    timestamp_text,
)
from infonium.note import note_lines, note_table, note_text
from infonium.shelf import translated_block_table
from infonium.translation import TranslatedBlock

# How the index takes in a change the library's file noted (infonium.finding.changes): the item,
# note or block's translation it names, as it stands when it is taken in.


class HeldDocument(BaseModel):
    # The document an item holds and the title it goes by, as the library keeps them or as the
    # index took them in.
    document_id: str
    title: str


def item_text(
    owner: str, item_id: str, document_id: str, place: Place, text: str, block: int | None
) -> IndexedText:
    return IndexedText(
        owner=owner,
        holder=Holder.ITEM,
        holder_id=item_id,
        place=place,
        text=text,
        document_id=document_id,
        language=None,
        block_number=block,
        segment_start=None,
        segment_end=None,
    )


def translated_texts(
    owner: str, item_id: str, document_id: str, language: str, block: TranslatedBlock
) -> list[IndexedText]:
    return [
        IndexedText(
            owner=owner,
            holder=Holder.ITEM,
            holder_id=item_id,
            place=Place.TRANSLATION,
            text=segment.text,
            document_id=document_id,
            language=language,
            block_number=block.block_number,
            segment_start=segment.start,
            segment_end=segment.end,
        )
        for segment in block.segments
    ]


def take_in_item(transaction: OwnerTransaction, item_id: str, held: HeldDocument) -> None:
    # The item's title, the blocks of its document, and their translations into every language.
    owner = transaction.owner
    connection = transaction.connection
    document_id = held.document_id
    connection.execute(
        sqlalchemy.insert(indexed_item_table).values(
            item_id=item_id, owner=owner, document_id=document_id, title=held.title
        )
    )
    body = connection.execute(
        sqlalchemy.select(document_table.c.body).where(
            document_table.c.owner == owner, document_table.c.id == document_id
        )
    ).scalar_one()
    blocks = Document.model_validate_json(body).blocks
    translations = connection.execute(
        sqlalchemy.select(translated_block_table.c.language, translated_block_table.c.body).where(
            translated_block_table.c.owner == owner,
            translated_block_table.c.document_id == document_id,
        )
    ).all()
    keep_texts(
        transaction,
        [
            item_text(owner, item_id, document_id, Place.TITLE, held.title, None),
            *(
                item_text(owner, item_id, document_id, Place.TEXT, block.text, number)
                for number, block in enumerate(blocks)
            ),
            *(
                text
                for language, translated in translations
                for text in translated_texts(
                    owner,
                    item_id,
                    document_id,
                    language,
                    TranslatedBlock.model_validate_json(translated),
                )
            ),
        ],
    )


def held_document(row: sqlalchemy.Row[str | None, str | None] | None) -> HeldDocument | None:
    if row is None or row[0] is None or row[1] is None:
        return None
    return HeldDocument(document_id=row[0], title=row[1])


def take_item(transaction: OwnerTransaction, item_id: str) -> None:
    # The item as it stands now: taken out where it is gone or holds no document; taken in anew
    # where it holds another document than the one taken in; given its title anew where only
    # that changed.
    owner = transaction.owner
    live = held_document(
        transaction.connection.execute(
            sqlalchemy.select(indexable_document_id, indexable_title).where(
                item_table.c.owner == owner, item_table.c.id == item_id
            )
        ).first()
    )
    taken = held_document(
        transaction.connection.execute(
            sqlalchemy.select(indexed_item_table.c.document_id, indexed_item_table.c.title).where(
                indexed_item_table.c.owner == owner, indexed_item_table.c.item_id == item_id
            )
        ).first()
    )
    if live is not None and taken is not None and live.document_id == taken.document_id:
        if live.title != taken.title:
            take_out(
                transaction,
                *held_by(Holder.ITEM, item_id),
                indexed_text_table.c.place == Place.TITLE,
            )
            transaction.connection.execute(
                sqlalchemy.update(indexed_item_table)
                .where(indexed_item_table.c.item_id == item_id)
                .values(title=live.title)
            )
            keep_texts(
                transaction,
                [item_text(owner, item_id, live.document_id, Place.TITLE, live.title, None)],
            )
    else:
        if taken is not None:
            take_out(transaction, *held_by(Holder.ITEM, item_id))
            transaction.connection.execute(
                sqlalchemy.delete(indexed_item_table).where(indexed_item_table.c.item_id == item_id)
            )
        if live is not None:
            take_in_item(transaction, item_id, live)


def take_translated_block(transaction: OwnerTransaction, change: Change) -> None:
    # The block's translation as it stands now, where its document is one the index holds as an
    # item's; a document taken in later is taken in with its translations.
    owner = transaction.owner
    item_id = transaction.connection.execute(
        sqlalchemy.select(indexed_item_table.c.item_id).where(
            indexed_item_table.c.owner == owner,
            indexed_item_table.c.document_id == change.subject,
        )
    ).scalar_one_or_none()
    if item_id is not None:
        take_out(
            transaction,
            *held_by(Holder.ITEM, item_id),
            indexed_text_table.c.place == Place.TRANSLATION,
            indexed_text_table.c.document_id == change.subject,
            indexed_text_table.c.language == change.language,
            indexed_text_table.c.block_number == change.block_number,
        )
        body = transaction.connection.execute(
            sqlalchemy.select(translated_block_table.c.body).where(
                translated_block_table.c.owner == owner,
                translated_block_table.c.document_id == change.subject,
                translated_block_table.c.language == change.language,
                translated_block_table.c.block_number == change.block_number,
            )
        ).scalar_one_or_none()
        if body is not None:
            block = TranslatedBlock.model_validate_json(body)
            keep_texts(
                transaction,
                translated_texts(owner, item_id, change.subject, change.language, block),
            )


def note_texts(owner: str, note_id: str, title: str, markdown: str) -> list[IndexedText]:
    return [
        IndexedText(
            owner=owner,
            holder=Holder.NOTE,
            holder_id=note_id,
            place=place,
            text=text,
            document_id=None,
            language=None,
            block_number=number,
            segment_start=None,
            segment_end=None,
        )
        for place, number, text in [
            (Place.TITLE, None, title),
            *((Place.TEXT, number, line) for number, line in enumerate(note_lines(markdown))),
        ]
    ]


def take_note(transaction: OwnerTransaction, note_id: str) -> None:
    # The note as it stands now, taken in anew where it was changed since it was taken in, and
    # taken out where it is gone.
    owner = transaction.owner
    live = transaction.connection.execute(
        sqlalchemy.select(note_table.c.format, note_table.c.body).where(
            note_table.c.owner == owner, note_table.c.id == note_id
        )
    ).first()
    held = transaction.connection.execute(
        sqlalchemy.select(indexed_note_table.c.changed).where(
            indexed_note_table.c.owner == owner, indexed_note_table.c.note_id == note_id
        )
    ).scalar_one_or_none()
    text = None if live is None else note_text(*live)
    changed = None if text is None else timestamp_text(text.changed)
    if held != changed:
        if held is not None:
            take_out(transaction, *held_by(Holder.NOTE, note_id))
            transaction.connection.execute(
                sqlalchemy.delete(indexed_note_table).where(indexed_note_table.c.note_id == note_id)
            )
        if text is not None and changed is not None:
            transaction.connection.execute(
                sqlalchemy.insert(indexed_note_table).values(
                    note_id=note_id, owner=owner, changed=changed
                )
            )
            keep_texts(transaction, note_texts(owner, note_id, text.title, text.markdown))


def take_change(transaction: OwnerTransaction, change: Change) -> None:
    # The change taken into the index, unless another thread took it first. Its row goes in the
    # transaction that takes it in, which holds the library's file for writing from its start:
    # no change of the same row can be noted in between, and lost with it.
    taken = transaction.connection.execute(
        sqlalchemy.delete(change_table).where(
            change_table.c.owner == transaction.owner, change_table.c.id == change.id
        )
    )
    if taken.rowcount:
        make_words(transaction)
        match change.kind:
            case ChangeKind.ITEM:
                take_item(transaction, change.subject)
            case ChangeKind.NOTE:
                take_note(transaction, change.subject)
            case ChangeKind.TRANSLATION:
                take_translated_block(transaction, change)


def set_aside(transaction: OwnerTransaction, change: Change) -> None:
    # A change that cannot be taken in goes from those that wait without being taken in: the index
    # keeps what it took in of the row before, until the row is written again and so noted again.
    transaction.connection.execute(
        sqlalchemy.delete(change_table).where(
            change_table.c.owner == transaction.owner, change_table.c.id == change.id
        )
    )


def forget_item(transaction: OwnerTransaction, item_id: str, document_ids: list[str]) -> None:
    # A permanent deletion clears the index and its pending changes in its own transaction.
    # The triggers for the item's row and translations have already fired.
    owner = transaction.owner
    if has_words(transaction):
        take_out(transaction, *held_by(Holder.ITEM, item_id))
    transaction.connection.execute(
        sqlalchemy.delete(indexed_item_table).where(
            indexed_item_table.c.owner == owner, indexed_item_table.c.item_id == item_id
        )
    )
    transaction.connection.execute(
        sqlalchemy.delete(change_table).where(
            change_table.c.owner == owner,
            sqlalchemy.or_(
                (change_table.c.kind == ChangeKind.ITEM) & (change_table.c.subject == item_id),
                (change_table.c.kind == ChangeKind.TRANSLATION)
                & change_table.c.subject.in_(document_ids),
            ),
        )
    )
