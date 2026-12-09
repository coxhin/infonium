from enum import StrEnum

import sqlalchemy
from pydantic import BaseModel

from infonium.library import item_table, metadata
from infonium.note import note_table
from infonium.shelf import translated_block_table

# What a change notes in place of a language and a block, of a row that has neither, so that a
# change of the row is noted once until it is taken in.
NO_LANGUAGE = ""
NO_BLOCK = -1
# The library's file notes a change of a row of the tables the index is built from as the row is
# inserted, its body changed or the row deleted, in the transaction that writes it: no change
# goes unnoted, whichever part of infonium writes it. A change of a row whose change waits
# already is not noted again; it is found waiting by asking, not by a conflict, since a trigger's
# statement takes what the statement that fired it says of conflicts, as an upsert does.
CHANGE_TRIGGER = (
    "CREATE TRIGGER IF NOT EXISTS {trigger} AFTER {event} ON {table}{when} BEGIN "
    "INSERT INTO {changes} ({columns}) SELECT {values} "
    "WHERE NOT EXISTS (SELECT 1 FROM {changes} WHERE {waiting}); END"
)
DROP_TRIGGER = "DROP TRIGGER IF EXISTS {trigger}"
TRIGGER_NAME = "finding_noted_{table}_{event}"
INSERTED = "INSERT"
DELETED = "DELETE"
UPDATED = "UPDATE OF {body}"
NEW_ROW = "NEW"
OLD_ROW = "OLD"
BODY_CHANGED = " WHEN OLD.{body} IS NOT NEW.{body}"
LISTED = ", "
BOTH = " AND "


class ChangeKind(StrEnum):
    ITEM = "item"
    NOTE = "note"
    TRANSLATION = "translation"


# The changes that wait to be taken into the index, in the order they were noted: of an item, a
# note, or a block's translation into a language, the document's. Each is noted once until it is
# taken in, which reads the row as it stands then.
change_table = sqlalchemy.Table(
    "finding_change",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.Integer, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("kind", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("subject", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("language", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("block_number", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Index("finding_change_subject", "kind", "subject", "language", "block_number"),
    sqlalchemy.Index("finding_change_owner", "owner", "id"),
    sqlite_autoincrement=True,
)
CHANGE_COLUMNS = [
    change_table.c.owner,
    change_table.c.kind,
    change_table.c.subject,
    change_table.c.language,
    change_table.c.block_number,
]


class Change(BaseModel):
    id: int
    owner: str
    kind: ChangeKind
    subject: str
    language: str
    block_number: int


def noted_values(table: sqlalchemy.Table, kind: ChangeKind, row: str) -> list[str]:
    # What a trigger notes of a row of the table, the row named as the trigger names it, in the
    # order of CHANGE_COLUMNS.
    match kind:
        case ChangeKind.TRANSLATION:
            subject, language, block = (
                f"{row}.{column.name}"
                for column in (table.c.document_id, table.c.language, table.c.block_number)
            )
        case _:
            subject, language, block = f"{row}.{table.c.id.name}", f"'{NO_LANGUAGE}'", str(NO_BLOCK)
    return [f"{row}.{table.c.owner.name}", f"'{kind}'", subject, language, block]


def change_triggers() -> dict[str, str]:
    # The statement of each trigger that notes changes, by the trigger's name.
    watched = [
        (item_table, ChangeKind.ITEM),
        (note_table, ChangeKind.NOTE),
        (translated_block_table, ChangeKind.TRANSLATION),
    ]
    triggers = {}
    for table, kind in watched:
        body = table.c.body.name
        events = [
            (INSERTED, "inserted", NEW_ROW, ""),
            (UPDATED.format(body=body), "updated", NEW_ROW, BODY_CHANGED.format(body=body)),
            (DELETED, "deleted", OLD_ROW, ""),
        ]
        for event, named, row, when in events:
            trigger = TRIGGER_NAME.format(table=table.name, event=named)
            values = noted_values(table, kind, row)
            waiting = [
                f"{column.name} = {value}"
                for column, value in zip(CHANGE_COLUMNS, values, strict=True)
                if column is not change_table.c.owner
            ]
            triggers[trigger] = CHANGE_TRIGGER.format(
                trigger=trigger,
                event=event,
                table=table.name,
                when=when,
                changes=change_table.name,
                columns=LISTED.join(column.name for column in CHANGE_COLUMNS),
                values=LISTED.join(values),
                waiting=BOTH.join(waiting),
            )
    return triggers
