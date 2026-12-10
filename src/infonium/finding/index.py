from enum import StrEnum

import sqlalchemy
from pydantic import BaseModel

from infonium.finding.changes import (
    CHANGE_COLUMNS,
    DROP_TRIGGER,
    NO_BLOCK,
    NO_LANGUAGE,
    ChangeKind,
    change_table,
    change_triggers,
)
from infonium.library import (
    OwnerTransaction,
    item_table,
    kept_document_id,
    kept_title,
    metadata,
)
from infonium.note import kept_changed, note_table
from infonium.search import CREATE_WORDS, MERGE_ALL, NO_OWNER_ID, OWNER_ID, ROW_ID, WORDS_COLUMN
from infonium.terms import has_word, indexed_words

# How the index of the library's items and notes is kept: the form of its words (infonium.terms)
# and of its tables. A library whose index is of another form, or that has none, as one kept
# before there was an index has none, has it built anew from its items and notes, in the
# background, from the time it opens.
FINDING_FORMAT = 1
# Each owner's words are kept in a table of the owner's own, named by this and the owner id, as
# the chat's index keeps its blocks' (infonium.search), so that how rare a word is is weighed in
# the owner's library alone.
FINDING_WORDS = "finding_words"
# The words tables of every owner, as the schema of the library's file names them.
WORDS_TABLES = (
    "SELECT name FROM sqlite_schema WHERE type = 'table' "
    f"AND sql LIKE 'CREATE VIRTUAL TABLE%' AND name GLOB '{FINDING_WORDS}_*'"
)
DROP_TABLE = "DROP TABLE IF EXISTS {table}"
WORDS_TABLE_MADE = "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?"

# SQLite's JSON extraction raises on malformed input. Treat a damaged item as unread until
# its row is repaired so that the rest of the library can still be indexed and searched.
valid_item_body = sqlalchemy.func.json_valid(item_table.c.body)
indexable_document_id = sqlalchemy.case((valid_item_body, kept_document_id))
indexable_title = sqlalchemy.case((valid_item_body, kept_title))


class Holder(StrEnum):
    ITEM = "item"
    NOTE = "note"


class Place(StrEnum):
    # Where a text the index holds stands in its item or note: in its title, in a block of an
    # item's text or a line of a note's, or in a segment of the translation of an item's block.
    TITLE = "title"
    TEXT = "text"
    TRANSLATION = "translation"


# Each text the index holds, under an id that is never given again, which is also its row among
# the owner's words. An item's texts are those of the document it held as it was taken in; a
# block's translation is held a segment to a row, with the stretch of the block's text the
# segment stands for, and a note's text a line to a row, numbered as a block is.
indexed_text_table = sqlalchemy.Table(
    "finding_text",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.Integer, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("holder", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("holder_id", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("place", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("document_id", sqlalchemy.String),
    sqlalchemy.Column("language", sqlalchemy.String),
    sqlalchemy.Column("block_number", sqlalchemy.Integer),
    sqlalchemy.Column("segment_start", sqlalchemy.Integer),
    sqlalchemy.Column("segment_end", sqlalchemy.Integer),
    sqlalchemy.Column("text", sqlalchemy.String, nullable=False),
    sqlalchemy.Index("finding_text_holder", "holder", "holder_id"),
    sqlalchemy.Index("finding_text_block", "document_id", "block_number"),
    sqlalchemy.CheckConstraint(f"(place = '{Place.TRANSLATION}') = (language IS NOT NULL)"),
    sqlite_autoincrement=True,
)
# The items the index holds, each with the document and the title it was taken in with.
indexed_item_table = sqlalchemy.Table(
    "finding_item",
    metadata,
    sqlalchemy.Column("item_id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("document_id", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("title", sqlalchemy.String, nullable=False),
)
# The notes the index holds, each with when it was changed as it was taken in.
indexed_note_table = sqlalchemy.Table(
    "finding_note",
    metadata,
    sqlalchemy.Column("note_id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("changed", sqlalchemy.String, nullable=False),
)
# The form of the index the library holds, in its one row.
format_table = sqlalchemy.Table(
    "finding_format",
    metadata,
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)


class IndexedText(BaseModel):
    # A text as the index takes it in, under the names of its columns: of an item, with the
    # document it is of; of a block's text, with the block; of a segment of a block's
    # translation, with the language and the stretch of the block's text it stands for.
    owner: str
    holder: Holder
    holder_id: str
    place: Place
    text: str
    document_id: str | None
    language: str | None
    block_number: int | None
    segment_start: int | None
    segment_end: int | None


def finding_words(owner: str) -> sqlalchemy.TableClause:
    if not OWNER_ID.fullmatch(owner):
        raise ValueError(NO_OWNER_ID.format(owner=owner))
    return sqlalchemy.table(
        f"{FINDING_WORDS}_{owner}",
        sqlalchemy.column(ROW_ID, sqlalchemy.Integer),
        sqlalchemy.column(WORDS_COLUMN, sqlalchemy.String),
    )


def make_words(transaction: OwnerTransaction) -> None:
    transaction.connection.exec_driver_sql(
        CREATE_WORDS.format(table=finding_words(transaction.owner).name)
    )


def has_words(transaction: OwnerTransaction) -> bool:
    # Whether the owner's table of words is made: it is once anything of the owner's is taken in.
    made = transaction.connection.exec_driver_sql(
        WORDS_TABLE_MADE, (finding_words(transaction.owner).name,)
    )
    return made.first() is not None


def purge_words(transaction: OwnerTransaction) -> None:
    if has_words(transaction):
        table = finding_words(transaction.owner).name
        transaction.connection.exec_driver_sql(MERGE_ALL.format(table=table))


def build_anew(connection: sqlalchemy.Connection) -> None:
    # Everything the index holds goes, and every note and every item that is read waits to be
    # taken in: the notes first, which are few and quickly taken in, then the items; of each, the
    # one changed or added last first.
    for trigger in change_triggers():
        connection.exec_driver_sql(DROP_TRIGGER.format(trigger=trigger))
    for table in connection.exec_driver_sql(WORDS_TABLES).scalars().all():
        connection.exec_driver_sql(DROP_TABLE.format(table=table))
    for kept in (indexed_text_table, indexed_item_table, indexed_note_table, change_table):
        connection.execute(sqlalchemy.delete(kept))
    read_items = (
        sqlalchemy.select(
            item_table.c.owner,
            sqlalchemy.literal(ChangeKind.ITEM),
            item_table.c.id,
            sqlalchemy.literal(NO_LANGUAGE),
            sqlalchemy.literal(NO_BLOCK),
        )
        .where(indexable_document_id.is_not(None))
        .order_by(item_table.c.added.desc())
    )
    notes = sqlalchemy.select(
        note_table.c.owner,
        sqlalchemy.literal(ChangeKind.NOTE),
        note_table.c.id,
        sqlalchemy.literal(NO_LANGUAGE),
        sqlalchemy.literal(NO_BLOCK),
    ).order_by(kept_changed.desc())
    for changed in (notes, read_items):
        connection.execute(sqlalchemy.insert(change_table).from_select(CHANGE_COLUMNS, changed))
    connection.execute(sqlalchemy.delete(format_table))
    connection.execute(sqlalchemy.insert(format_table).values(format=FINDING_FORMAT))


def prepare_index(
    target: sqlalchemy.MetaData, connection: sqlalchemy.Connection, **kw: object
) -> None:
    # As the library opens, an index of another form is built anew, and the library's file is
    # set to note every change from then on.
    kept = connection.execute(sqlalchemy.select(format_table.c.format)).scalars().all()
    if kept != [FINDING_FORMAT]:
        build_anew(connection)
    for statement in change_triggers().values():
        connection.exec_driver_sql(statement)


sqlalchemy.event.listen(metadata, "after_create", prepare_index)


def keep_texts(transaction: OwnerTransaction, texts: list[IndexedText]) -> None:
    # Each text that holds a word, with its words in the owner's table under the id it is given.
    worded = [text for text in texts if has_word(text.text)]
    if worded:
        ids = (
            transaction.connection.execute(
                sqlalchemy.insert(indexed_text_table).returning(
                    indexed_text_table.c.id, sort_by_parameter_order=True
                ),
                [text.model_dump(mode="json") for text in worded],
            )
            .scalars()
            .all()
        )
        transaction.connection.execute(
            sqlalchemy.insert(finding_words(transaction.owner)),
            [
                {ROW_ID: text_id, WORDS_COLUMN: indexed_words(text.text)}
                for text_id, text in zip(ids, worded, strict=True)
            ],
        )


def take_out(transaction: OwnerTransaction, *conditions: sqlalchemy.ColumnElement[bool]) -> None:
    # The owner's texts that meet the conditions, with their words.
    owned = [indexed_text_table.c.owner == transaction.owner, *conditions]
    words = finding_words(transaction.owner)
    transaction.connection.execute(
        sqlalchemy.delete(words).where(
            words.c[ROW_ID].in_(sqlalchemy.select(indexed_text_table.c.id).where(*owned))
        )
    )
    transaction.connection.execute(sqlalchemy.delete(indexed_text_table).where(*owned))


def held_by(holder: Holder, holder_id: str) -> list[sqlalchemy.ColumnElement[bool]]:
    return [indexed_text_table.c.holder == holder, indexed_text_table.c.holder_id == holder_id]
