import json
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Self
from uuid import uuid4

import sqlalchemy
from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)
from sqlalchemy.dialects import sqlite

from infonium.document import LINE_BREAK
from infonium.library import (
    Library,
    NotInLibrary,
    OwnerTransaction,
    document_table,
    field_path,
    item_table,
    kept_time,
    metadata,
    timestamp_text,
)
from infonium.passage import Passage, held_passage
from infonium.standings import MarkedStanding, StandingReader

# How the target of a link in a note's Markdown begins when it leads to one of the note's
# passages; the passage's id follows.
PASSAGE_LINK = "passage:"
PASSAGE_ID_PATTERN = r"^[0-9a-z]{1,32}$"
# Where a note's Markdown names a passage of its own: the passage's id after the beginning of a
# link's target that leads to one.
LINKED_PASSAGE = re.compile(rf"{PASSAGE_LINK}([0-9a-z]{{1,32}})(?![0-9a-z])")
TITLE_CHARACTERS = 200
MARKDOWN_CHARACTERS = 500_000
# How many characters of a note's Markdown a list of notes gives, from its start: enough for a list
# to show the note's first sentence without reading the whole note.
OPENING_CHARACTERS = 240
REPEATED_ID = "each passage of a note has an id of its own"
# What a line of a note's Markdown says, as the editor shows it (web/src/notemarkdown.ts): a
# link's words without where it leads, no marks of a block at its head, of emphasis or of code,
# and the characters that &amp;, &lt; and &gt; stand for. A fence of code, a rule and an empty
# paragraph say nothing. A link is read with words and an address of so many characters at most,
# as the editor reads it, so that a line of brackets that close nothing costs a reading in
# proportion to its length rather than its square; a longer link is read as words, address and
# all.
LINK_WORDS = 500
LINK_ADDRESS = 2000
NOTE_LINK = re.compile(rf"!?\[([^\]]{{0,{LINK_WORDS}}})\]\([^)]{{0,{LINK_ADDRESS}}}\)")
BLOCK_MARKERS = re.compile(r"^\s*(?:#{1,6}\s+|>\s*|[-+*]\s+|\d{1,9}[.)]\s+)*")
INLINE_MARKS = re.compile(r"\\(.)|[`*_~]")
ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">"}
ENTITY = re.compile("|".join(map(re.escape, ENTITIES)))
SAYS_NOTHING = re.compile(r"^(?:```|---|&nbsp;)")
# What the body of a note's passage is called where it is read beside the body of its note.
PASSAGE_BODY = "passage_body"
# Stored with every body, as the library's tables do. Form 1 of a note's row had no edition,
# and is read as the first edition; a note's passages have kept form 1, and its pin has form 1.
NOTE_FORMAT = 2
EARLIER_NOTE_FORMAT = 1
NOTE_PASSAGE_FORMAT = 1
NOTE_PIN_FORMAT = 1
DELETED_CITATION_FORMAT = 1
FIRST_EDITION = 1
STALE_DRAFT = "note {note_id} holds a later writing (edition {kept}) than edition {edition}"

# A note is kept in three tables: its title, its Markdown and its times in one row; each of its
# passages, as it was linked, in a row of its own under its place in the note; and, while it is
# pinned, when it was pinned, in a row beside its own. A passage's row names the item and the
# document it lies in, so that the items of every note are read without reading a document,
# and so that a document a note links into cannot be deleted. A note is always read by one
# statement over its tables: two statements of one transaction may see two states of the
# library, since a transaction begins only at its first write, and a note read by two could
# show the Markdown of one draft with the passages of another.
note_table = sqlalchemy.Table(
    "note",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)
note_passage_table = sqlalchemy.Table(
    "note_passage",
    metadata,
    sqlalchemy.Column(
        "note_id", sqlalchemy.String, sqlalchemy.ForeignKey(note_table.c.id), primary_key=True
    ),
    sqlalchemy.Column("position", sqlalchemy.Integer, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column(
        "item_id", sqlalchemy.String, sqlalchemy.ForeignKey(item_table.c.id), nullable=False
    ),
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id),
        nullable=False,
    ),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)
# Pinning and unpinning write a note's pin alone, so that they change neither its text, nor its
# edition, nor when it was changed: its writer goes on from the edition it holds. A note with no
# pin is not pinned, as no note of a library kept before notes could be pinned is. The library's
# file refuses a pin of a note it does not hold, and the removal of a note that has its pin.
note_pin_table = sqlalchemy.Table(
    "note_pin",
    metadata,
    sqlalchemy.Column(
        "note_id", sqlalchemy.String, sqlalchemy.ForeignKey(note_table.c.id), primary_key=True
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("pinned", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)

# The passages of a note whose items were deleted for good, by the ids the note's Markdown links
# them by, in place of their rows, so that a note tells a link whose source was deleted from one
# it never had a passage for. A row is written as the item is deleted; it goes with its note, and
# once a writing of the note no longer links to it, or links its id to a passage again.
deleted_citation_table = sqlalchemy.Table(
    "deleted_citation",
    metadata,
    sqlalchemy.Column(
        "note_id", sqlalchemy.String, sqlalchemy.ForeignKey(note_table.c.id), primary_key=True
    ),
    sqlalchemy.Column("passage_id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)

PassageId = Annotated[
    str,
    StringConstraints(pattern=PASSAGE_ID_PATTERN),
    Field(
        description=(
            "What a note's Markdown calls one of the note's passages by: a link whose target"
            f" is '{PASSAGE_LINK}' followed by this id leads to the passage. The writer of the"
            " note chooses it."
        )
    ),
]


class NotePassage(BaseModel):
    # A passage a note links to, under the id its Markdown names it by.
    id: PassageId
    passage: Passage


Edition = Annotated[
    int,
    Field(
        ge=FIRST_EDITION,
        description=(
            "Which writing of a note a draft is, or the note holds. A writer reads a note at"
            " one edition and sends its next drafts at the editions after it; a draft is taken"
            " only of a later edition than the note holds."
        ),
    ),
]


class NoteDraft(BaseModel):
    # A note as it is written: what it is called, its text as Markdown, and the passages that
    # the Markdown links to, at the edition of the note that it is. The passages may lie in
    # any documents of the library.
    edition: Edition
    title: Annotated[str, StringConstraints(max_length=TITLE_CHARACTERS)]
    markdown: Annotated[str, StringConstraints(max_length=MARKDOWN_CHARACTERS)]
    passages: list[NotePassage]

    @model_validator(mode="after")
    def ids_apart(self) -> Self:
        ids = [passage.id for passage in self.passages]
        if len(set(ids)) < len(ids):
            raise ValueError(REPEATED_ID)
        return self


PinTime = Annotated[
    AwareDatetime | None,
    Field(
        description=(
            "When the note was pinned, by which pinned notes can be put the one pinned last"
            " first; none where it is not pinned. Pinning a pinned note again keeps this time,"
            " and unpinning it and pinning it again gives it a new one."
        )
    ),
]


class Pinning(BaseModel):
    # Pins a note, or unpins it.
    pinned: StrictBool


class NoteText(BaseModel):
    # What the row of a note keeps: all of the note but its passages.
    id: str
    edition: Edition
    title: str
    markdown: str
    made: AwareDatetime
    changed: AwareDatetime


class EarlierNoteText(BaseModel):
    # The row of a note as form 1 kept it, before notes had editions.
    id: str
    title: str
    markdown: str
    made: AwareDatetime
    changed: AwareDatetime


def note_text(format_number: int, body: str) -> NoteText:
    if format_number == EARLIER_NOTE_FORMAT:
        earlier = EarlierNoteText.model_validate_json(body)
        return NoteText(
            id=earlier.id,
            edition=FIRST_EDITION,
            title=earlier.title,
            markdown=earlier.markdown,
            made=earlier.made,
            changed=earlier.changed,
        )
    return NoteText.model_validate_json(body)


EDITION_PATH = field_path((NoteText, "edition"))
# The edition a note's row holds, read in a statement; a row of form 1 holds the first.
kept_edition = sqlalchemy.func.coalesce(
    sqlalchemy.func.json_extract(note_table.c.body, EDITION_PATH), FIRST_EDITION
)
# What a list of notes reads of a note's row, in a statement; a row of form 1 holds them under the
# same names.
kept_title = sqlalchemy.func.json_extract(note_table.c.body, field_path((NoteText, "title")))
kept_markdown = sqlalchemy.func.json_extract(note_table.c.body, field_path((NoteText, "markdown")))
# The opening of a note's Markdown, cut in the statement. SQLite's functions on text end it at its
# first NUL character, which a note's Markdown may hold, as its body holds the escape \u0000: the
# Markdown of a body that holds that escape is read whole, to be cut where it is read.
NUL_ESCAPE = "\\u0000"
kept_opening = sqlalchemy.case(
    (sqlalchemy.func.instr(note_table.c.body, NUL_ESCAPE) > 0, kept_markdown),
    else_=sqlalchemy.func.substr(kept_markdown, 1, OPENING_CHARACTERS),
)
kept_made = sqlalchemy.func.json_extract(note_table.c.body, field_path((NoteText, "made")))
kept_changed = sqlalchemy.func.json_extract(note_table.c.body, field_path((NoteText, "changed")))
# The id a note's Markdown names a passage by, read from the passage's row in a statement.
passage_id = sqlalchemy.func.json_extract(
    note_passage_table.c.body, field_path((NotePassage, "id"))
)
# What a list of notes calls the places and items of a note's passages, gathered by note, and what
# they are for a note with no passage.
PLACED = "placed"
EMPTY_ARRAY = "[]"


class StaleDraft(Exception):
    # A draft of a note that holds the same or a later edition already.
    pass


class KeptPassage(BaseModel):
    # A passage of a note as it is kept, with the item it lies in.
    item_id: str
    note_passage: NotePassage


class KeptNote(BaseModel):
    # A note as it is kept: its text, when it was pinned, its passages in the order of the note,
    # and the ids of its passages whose items were deleted for good.
    text: NoteText
    pinned: PinTime
    passages: list[KeptPassage]
    deleted: list[str]

    def holds(self, draft: NoteDraft) -> bool:
        # Whether the note holds the draft's writing, whatever their editions.
        passages = [kept.note_passage for kept in self.passages]
        return (self.text.title, self.text.markdown, passages) == (
            draft.title,
            draft.markdown,
            draft.passages,
        )


class ShownPassage(BaseModel):
    # A passage of a note as a reader is shown it: the item it lies in and what that item is
    # called now, and where it stands in the document the item holds now.
    note_passage: NotePassage
    item_id: str
    title: str
    marked: MarkedStanding


class ShownNote(BaseModel):
    text: NoteText
    pinned: PinTime
    passages: list[ShownPassage]
    deleted: list[str]


class NoteListing(BaseModel):
    # A note as a list of notes gives it: what it is called, how its Markdown begins, its first
    # OPENING_CHARACTERS characters, or all of it where it is shorter, when it was first written and
    # last changed, when it was pinned, and the items its passages lie in, each once, in the order
    # of its passages.
    id: str
    title: str
    opening: str
    made: AwareDatetime
    changed: AwareDatetime
    pinned: PinTime
    items: list[str]


def listed_items(passages: str | None) -> list[str]:
    # The items of a note's passages, each once, in the order of its passages, from the places and
    # items of its passages gathered in any order, none where it has no passage.
    placed: list[tuple[int, str]] = [
        (place, item) for place, item in json.loads(passages or EMPTY_ARRAY)
    ]
    return list(dict.fromkeys(item for _, item in sorted(placed)))


def line_words(line: str) -> str:
    # What a line of a note's Markdown says, without its marks; nothing for a line that says
    # nothing.
    if SAYS_NOTHING.match(line.strip()):
        return ""
    words = BLOCK_MARKERS.sub("", NOTE_LINK.sub(r"\1", line), count=1)
    words = INLINE_MARKS.sub(lambda marked: marked.group(1) or "", words)
    return ENTITY.sub(lambda entity: ENTITIES[entity.group(0)], words).strip()


def note_lines(markdown: str) -> list[str]:
    # The lines of a note's Markdown that say something, as the editor shows them.
    return [words for line in markdown.split(LINE_BREAK) if (words := line_words(line))]


def missing_note(note_id: str) -> NotInLibrary:
    return NotInLibrary(f"note {note_id} is not in the library")


class Notes:
    # The notes of one owner's library, read and written in one transaction.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner
        self.library = Library(transaction)
        self.standing_reader = StandingReader(transaction)

    def linked_items(self, draft: NoteDraft) -> list[str]:
        # The item each passage of the draft lies in. A passage is refused unless its document
        # is one of the owner's and holds it as it is given. A draft is checked against the
        # library itself, not the documents kept for standings, which do not ask whether the
        # owner holds a document; each document of the draft is read once.
        documents = {
            document_id: self.library.owned_document(document_id)
            for document_id in dict.fromkeys(
                linked.passage.document_id for linked in draft.passages
            )
        }
        items = []
        for linked in draft.passages:
            document = documents[linked.passage.document_id]
            held_passage(linked.passage, document)
            items.append(document.item_id)
        return items

    def keep_passages(self, note_id: str, draft: NoteDraft, items: list[str]) -> None:
        # The draft's passages as the note's, each with the item it lies in.
        if draft.passages:
            self.connection.execute(
                sqlalchemy.insert(note_passage_table),
                [
                    {
                        note_passage_table.c.note_id.name: note_id,
                        note_passage_table.c.position.name: position,
                        note_passage_table.c.owner.name: self.owner,
                        note_passage_table.c.item_id.name: item_id,
                        note_passage_table.c.document_id.name: linked.passage.document_id,
                        note_passage_table.c.format.name: NOTE_PASSAGE_FORMAT,
                        note_passage_table.c.body.name: linked.model_dump_json(),
                    }
                    for position, (linked, item_id) in enumerate(
                        zip(draft.passages, items, strict=True)
                    )
                ],
            )

    def remove_passages(self, note_id: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(note_passage_table).where(
                note_passage_table.c.owner == self.owner, note_passage_table.c.note_id == note_id
            )
        )

    def remove_pin(self, note_id: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(note_pin_table).where(
                note_pin_table.c.owner == self.owner, note_pin_table.c.note_id == note_id
            )
        )

    def remove(self, note_id: str) -> None:
        # Its passages, its pin and its citations of deleted sources first, which name it.
        self.remove_passages(note_id)
        self.remove_pin(note_id)
        self.connection.execute(
            sqlalchemy.delete(deleted_citation_table).where(
                deleted_citation_table.c.owner == self.owner,
                deleted_citation_table.c.note_id == note_id,
            )
        )
        removed = self.connection.execute(
            sqlalchemy.delete(note_table).where(
                note_table.c.owner == self.owner, note_table.c.id == note_id
            )
        )
        if removed.rowcount == 0:
            raise missing_note(note_id)

    def write(self, draft: NoteDraft, made: datetime) -> ShownNote:
        items = self.linked_items(draft)
        text = NoteText(
            id=uuid4().hex,
            edition=draft.edition,
            title=draft.title,
            markdown=draft.markdown,
            made=made,
            changed=made,
        )
        self.connection.execute(
            sqlalchemy.insert(note_table).values(
                {
                    note_table.c.id: text.id,
                    note_table.c.owner: self.owner,
                    note_table.c.format: NOTE_FORMAT,
                    note_table.c.body: text.model_dump_json(),
                }
            )
        )
        self.keep_passages(text.id, draft, items)
        return self.shown(text.id)

    def stale(self, note_id: str, draft: NoteDraft) -> StaleDraft:
        # Why a draft is refused, once the note is seen to hold its edition or a later one. A
        # note that is not there is not found instead.
        kept = self.kept_note(note_id)
        return StaleDraft(
            STALE_DRAFT.format(note_id=note_id, kept=kept.text.edition, edition=draft.edition)
        )

    def rewrite(self, note_id: str, draft: NoteDraft, changed: datetime) -> ShownNote:
        # A draft is taken only of a later edition than the note holds, and is refused as stale
        # before its passages are looked at. The edition is claimed by one statement that
        # changes the row only when the draft is later, since two statements of a transaction
        # are not one snapshot of the library: of drafts of one edition that arrive at once,
        # exactly one is taken. The time it was changed moves only when the draft's writing
        # differs from what was kept. The note's row is written in place, so that its pin, which
        # names it, stays.
        earlier = self.kept_note(note_id)
        if earlier.text.edition >= draft.edition:
            raise self.stale(note_id, draft)
        draft = self.without_deleted(draft, earlier.deleted)
        items = self.linked_items(draft)
        claimed = self.connection.execute(
            sqlalchemy.update(note_table)
            .where(
                note_table.c.owner == self.owner,
                note_table.c.id == note_id,
                kept_edition < draft.edition,
            )
            .values(
                format=NOTE_FORMAT,
                body=sqlalchemy.func.json_set(note_table.c.body, EDITION_PATH, draft.edition),
            )
        )
        if claimed.rowcount == 0:
            raise self.stale(note_id, draft)
        kept = self.kept_note(note_id)
        if not kept.holds(draft):
            text = kept.text.model_copy(
                update={"title": draft.title, "markdown": draft.markdown, "changed": changed}
            )
            self.remove_passages(note_id)
            self.connection.execute(
                sqlalchemy.update(note_table)
                .where(note_table.c.owner == self.owner, note_table.c.id == note_id)
                .values(format=NOTE_FORMAT, body=text.model_dump_json())
            )
            self.keep_passages(note_id, draft, items)
        self.keep_deleted_linked(note_id, draft)
        return self.shown(note_id)

    def without_deleted(self, draft: NoteDraft, deleted: list[str]) -> NoteDraft:
        # A draft written before an item it cites was deleted for good may still hold passages
        # that lay in that item: they stay deleted, and the rest of the draft is taken.
        kept = [
            linked
            for linked in draft.passages
            if linked.id not in deleted or self.is_held(linked.passage.document_id)
        ]
        return draft.model_copy(update={"passages": kept})

    def is_held(self, document_id: str) -> bool:
        try:
            self.library.owned_document(document_id)
        except NotInLibrary:
            return False
        return True

    def keep_deleted_linked(self, note_id: str, draft: NoteDraft) -> None:
        # A citation of a deleted item is kept while the note's Markdown links to it and no
        # passage of the note has its id again.
        linked = set(LINKED_PASSAGE.findall(draft.markdown)) - {
            passage.id for passage in draft.passages
        }
        self.connection.execute(
            sqlalchemy.delete(deleted_citation_table).where(
                deleted_citation_table.c.owner == self.owner,
                deleted_citation_table.c.note_id == note_id,
                deleted_citation_table.c.passage_id.not_in(linked),
            )
        )

    def forget_item(self, item_id: str) -> None:
        # The passages that lie in an item deleted for good go; each note that linked to one
        # keeps its text, and knows the link as a citation of a deleted item.
        cited = self.connection.execute(
            sqlalchemy.select(note_passage_table.c.note_id, passage_id).where(
                note_passage_table.c.owner == self.owner,
                note_passage_table.c.item_id == item_id,
            )
        ).all()
        if cited:
            self.connection.execute(
                sqlite.insert(deleted_citation_table).on_conflict_do_nothing(),
                [
                    {
                        deleted_citation_table.c.note_id.name: note_id,
                        deleted_citation_table.c.passage_id.name: linked,
                        deleted_citation_table.c.owner.name: self.owner,
                        deleted_citation_table.c.format.name: DELETED_CITATION_FORMAT,
                    }
                    for note_id, linked in cited
                ],
            )
        self.connection.execute(
            sqlalchemy.delete(note_passage_table).where(
                note_passage_table.c.owner == self.owner,
                note_passage_table.c.item_id == item_id,
            )
        )

    def citing(self, item_id: str) -> list[NoteListing]:
        # The notes whose passages lie in the item, the one changed last first.
        noting = set(
            self.connection.execute(
                sqlalchemy.select(note_passage_table.c.note_id).where(
                    note_passage_table.c.owner == self.owner,
                    note_passage_table.c.item_id == item_id,
                )
            ).scalars()
        )
        return [listing for listing in self.listed() if listing.id in noting]

    def pin(self, note_id: str, at: datetime) -> NoteListing:
        # The note is pinned at the time given, unless it is pinned already, which keeps the time
        # it was. A note that is not the owner's is refused before anything is written.
        self.listing(note_id)
        self.connection.execute(
            sqlite.insert(note_pin_table)
            .values(
                {
                    note_pin_table.c.note_id: note_id,
                    note_pin_table.c.owner: self.owner,
                    note_pin_table.c.pinned: timestamp_text(at),
                    note_pin_table.c.format: NOTE_PIN_FORMAT,
                }
            )
            .on_conflict_do_nothing(index_elements=[note_pin_table.c.note_id])
        )
        return self.listing(note_id)

    def unpin(self, note_id: str) -> NoteListing:
        # A note that is not pinned stays so.
        self.remove_pin(note_id)
        return self.listing(note_id)

    def kept_note(self, note_id: str) -> KeptNote:
        # The owner's note, with when it was pinned and its passages, read by one statement: a
        # row for each of its passages, in their order, or one where it has none.
        passage_body = note_passage_table.c.body.label(PASSAGE_BODY)
        deleted = (
            sqlalchemy.select(sqlalchemy.func.json_group_array(deleted_citation_table.c.passage_id))
            .where(
                deleted_citation_table.c.owner == self.owner,
                deleted_citation_table.c.note_id == note_table.c.id,
            )
            .scalar_subquery()
        )
        rows = self.connection.execute(
            sqlalchemy.select(
                note_table.c.format,
                note_table.c.body,
                note_pin_table.c.pinned,
                deleted,
                note_passage_table.c.item_id,
                passage_body,
            )
            .select_from(
                note_table.outerjoin(
                    note_pin_table,
                    sqlalchemy.and_(
                        note_pin_table.c.note_id == note_table.c.id,
                        note_pin_table.c.owner == self.owner,
                    ),
                ).outerjoin(
                    note_passage_table,
                    sqlalchemy.and_(
                        note_passage_table.c.note_id == note_table.c.id,
                        note_passage_table.c.owner == self.owner,
                    ),
                )
            )
            .where(note_table.c.owner == self.owner, note_table.c.id == note_id)
            .order_by(note_passage_table.c.position)
        ).all()
        if not rows:
            raise missing_note(note_id)
        note_format, note_body, pinned, deleted_ids, _, _ = rows[0]
        return KeptNote(
            text=note_text(note_format, note_body),
            pinned=kept_time(pinned),
            passages=[
                KeptPassage(item_id=item_id, note_passage=NotePassage.model_validate_json(body))
                for _, _, _, _, item_id, body in rows
                if body is not None
            ],
            deleted=sorted(json.loads(deleted_ids)),
        )

    def shown(self, note_id: str) -> ShownNote:
        kept = self.kept_note(note_id)
        return ShownNote(
            text=kept.text,
            pinned=kept.pinned,
            passages=[
                ShownPassage(
                    note_passage=linked.note_passage,
                    item_id=linked.item_id,
                    title=self.standing_reader.holding(linked.item_id).title,
                    marked=self.standing_reader.marked_standing(
                        linked.item_id, linked.note_passage.passage
                    ),
                )
                for linked in kept.passages
            ],
            deleted=kept.deleted,
        )

    def listing_rows(
        self, note_id: str | None = None
    ) -> Sequence[sqlalchemy.Row[str, str, str, str, str, str | None, str | None]]:
        # The owner's notes as the list of notes reads them, or the one of the id given, by one
        # statement, one row for each note: its id, title and opening, when it was made, changed
        # and pinned, and the places and items of its passages. Its Markdown is cut to its opening
        # in the statement wherever SQLite can cut it (kept_opening), and the places and items of
        # the passages are gathered by note apart from the notes' rows, so that what is read of a
        # note does not grow with its Markdown, nor its body be read once for each of its passages.
        noted = [note_table.c.owner == self.owner]
        cited = [note_passage_table.c.owner == self.owner]
        if note_id is not None:
            noted.append(note_table.c.id == note_id)
            cited.append(note_passage_table.c.note_id == note_id)
        placed = (
            sqlalchemy.select(
                note_passage_table.c.note_id,
                sqlalchemy.func.json_group_array(
                    sqlalchemy.func.json_array(
                        note_passage_table.c.position, note_passage_table.c.item_id
                    )
                ).label(PLACED),
            )
            .where(*cited)
            .group_by(note_passage_table.c.note_id)
            .subquery()
        )
        return self.connection.execute(
            sqlalchemy.select(
                note_table.c.id,
                kept_title,
                kept_opening,
                kept_made,
                kept_changed,
                note_pin_table.c.pinned,
                placed.c[PLACED],
            )
            .select_from(
                note_table.outerjoin(
                    note_pin_table,
                    sqlalchemy.and_(
                        note_pin_table.c.note_id == note_table.c.id,
                        note_pin_table.c.owner == self.owner,
                    ),
                ).outerjoin(placed, placed.c.note_id == note_table.c.id)
            )
            .where(*noted)
        ).all()

    def listings(self, note_id: str | None = None) -> list[NoteListing]:
        # The owner's notes as a list gives them, or the one of the id given, each opening cut
        # where it was read whole.
        rows = self.listing_rows(note_id)
        return [
            NoteListing(
                id=listed_id,
                title=title,
                opening=opening[:OPENING_CHARACTERS],
                made=made,
                changed=changed,
                pinned=kept_time(pinned),
                items=listed_items(passages),
            )
            for listed_id, title, opening, made, changed, pinned, passages in rows
        ]

    def listing(self, note_id: str) -> NoteListing:
        found = self.listings(note_id)
        if not found:
            raise missing_note(note_id)
        return found[0]

    def listed(self) -> list[NoteListing]:
        # The one changed last first.
        return sorted(
            self.listings(), key=lambda listing: (listing.changed, listing.id), reverse=True
        )
