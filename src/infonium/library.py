import shutil
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from enum import StrEnum
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Any, BinaryIO, Literal, overload

import sqlalchemy
import sqlite_vec
from filelock import FileLock
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, TypeAdapter
from sqlalchemy.dialects import sqlite

from infonium.digest import Digest, EarlierDigest, RecipeChoice, Section, SectionForm
from infonium.document import (
    HTML_MEDIA_TYPE,
    RECORDING_MEDIA_TYPES,
    Document,
    Figure,
    KeptPicture,
    MediaType,
    Paragraph,
    Speaker,
    SpeakerId,
    Tagged,
)
from infonium.recipe import DigestStyle

# The one user of a self-hosted library. Item ids hash the owner, so a deployment that adds
# accounts keeps this id for that first user.
LOCAL_OWNER = "local"
LIBRARY_FILE = "library.sqlite"
LOCK_FILE = "library.lock"
SNAPSHOT_DIRECTORY = "snapshots"
PICTURE_DIRECTORY = "pictures"
UPLOAD_DIRECTORY = "uploads"
WORK_DIRECTORY = "work"
CONTENT_HASH = "sha256"
# Stored with every body, so that a later change to the models can tell which form a row has.
# Form 1 held web pages only: its documents name no media type, and its items name a url and
# a title. Form 2 gave documents a media type. Form 3 gave items an origin and a reading.
BODY_FORMAT = 3
EARLIER_DOCUMENT_FORMAT = 1
# The form of a revision's row: its number and when it was read, beside its document and item.
REVISION_FORMAT = 1
# A digest's row took the form of the library's bodies up to form 3, one digest a document.
# Form 4 keeps one of each style, and gives a digest its style and each of its sections a form.
DIGEST_FORMAT = 4
# Where the digests kept before they had styles wait, while the library opens, to be written
# into the table that took their table's name.
EARLIER_DIGEST_TABLE = "earlier_digest"
# The form of a row that says when an item was first seen.
SEEN_FORMAT = 1
# The form of a row that notes a document's media type beside it.
MEDIA_TYPE_FORMAT = 1
FIRST_REVISION = 1
# A reading that the service's stopping cut off this many times is given up.
READING_STARTS = 3
CUT_OFF = "the reading was cut off {starts} times by the service stopping"
NOT_UNDERWAY = "no reading of the item is under way"
ALREADY_UNDERWAY = "a reading of the item is under way already"
NO_FIRST_READING = "no first reading of the item is under way"
CONNECT = "connect"
# What begins a transaction whose reads all see the library as it stood at the first of them,
# and one that holds the library's file for writing from its start.
BEGIN_READING = "BEGIN"
BEGIN_WRITING = "BEGIN IMMEDIATE"
ENFORCE_FOREIGN_KEYS = "PRAGMA foreign_keys = ON"
# Several threads write to the library's file: the readings, and the work other modules do in
# the background on tables of their own. With a write-ahead log one writes while the others
# read, which the file remembers once it is set; and a writer that finds another at work waits
# for it this long before it fails.
WRITE_AHEAD = "PRAGMA journal_mode = WAL"
WRITER_PATIENCE_MILLISECONDS = 30_000
AWAIT_WRITER_FOR = "PRAGMA busy_timeout = {milliseconds}"
AWAIT_WRITER = AWAIT_WRITER_FOR.format(milliseconds=WRITER_PATIENCE_MILLISECONDS)
# The part of SQLite's code for a failure that says the file was busy; the rest of the code
# says how.
PRIMARY_CODE = 0xFF
TIMESTAMP = TypeAdapter(AwareDatetime)
SPEAKERS = TypeAdapter(dict[SpeakerId, Speaker])

metadata = sqlalchemy.MetaData()
item_table = sqlalchemy.Table(
    "item",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("added", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)
document_table = sqlalchemy.Table(
    "document",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column(
        "item_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(item_table.c.id),
        nullable=False,
        index=True,
    ),
    sqlalchemy.Column("kept", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)
# The revisions of the items: each document an item was read into, under the number it was
# given when it was first read, and the time it was. A row is written with its document and
# never changed, so a number is not given twice. It is kept here, beside the documents, for
# keeping a document and numbering it are one step.
revision_table = sqlalchemy.Table(
    "revision",
    metadata,
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id),
        primary_key=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column(
        "item_id", sqlalchemy.String, sqlalchemy.ForeignKey(item_table.c.id), nullable=False
    ),
    sqlalchemy.Column("number", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("read", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.UniqueConstraint("item_id", "number"),
)
digest_table = sqlalchemy.Table(
    "digest",
    metadata,
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id),
        primary_key=True,
    ),
    sqlalchemy.Column("style", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)
# When each item was first seen: when its reader first had its document on show. An item with
# no row was never seen, as no item of a library kept before items were seen was.
seen_table = sqlalchemy.Table(
    "seen",
    metadata,
    sqlalchemy.Column(
        "item_id", sqlalchemy.String, sqlalchemy.ForeignKey(item_table.c.id), primary_key=True
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("seen", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)
# The media type of each document, as its body names it, noted beside it when it is kept, so
# that a list of items tells what each is read as without reading the documents' bodies,
# which takes 0.3 seconds for 2,000 documents of 300 blocks. The documents of a library kept
# before the notes are noted once, when it opens.
media_type_table = sqlalchemy.Table(
    "media_type",
    metadata,
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id),
        primary_key=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("media_type", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)
# A page checked for a publication day has a row even if it gave none. Like its
# media type this is read in lists without fetching the whole document.
publication_table = sqlalchemy.Table(
    "publication",
    metadata,
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id, ondelete="CASCADE"),
        primary_key=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("day", sqlalchemy.Date),
)
# The digest table as a library kept it before digests had styles, under the name it is given
# while it waits. It is no table of a library made now.
earlier_digest_table = sqlalchemy.Table(
    EARLIER_DIGEST_TABLE,
    sqlalchemy.MetaData(),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)


class NotInLibrary(LookupError):
    pass


def missing_item(item_id: str) -> NotInLibrary:
    return NotInLibrary(f"item {item_id} is not in the library")


class OriginKind(StrEnum):
    LINK = "link"
    UPLOAD = "upload"
    SUBSCRIBED = "subscribed"


class Link(Tagged):
    kind: Literal[OriginKind.LINK] = OriginKind.LINK
    url: str


class Upload(Tagged):
    kind: Literal[OriginKind.UPLOAD] = OriginKind.UPLOAD
    name: Annotated[str, StringConstraints(min_length=1)]


class Subscribed(Tagged):
    # An address that a posting of a subscription named, fetched and read as a link is. The item
    # goes by what the posting is called, which is what the reader saw listed. The subscription
    # is the one that listed the posting, by its id; it may have been removed since.
    kind: Literal[OriginKind.SUBSCRIBED] = OriginKind.SUBSCRIBED
    url: str
    called: Annotated[str, StringConstraints(min_length=1)]
    subscription: str


Origin = Annotated[Link | Upload | Subscribed, Field(discriminator="kind")]


class AttemptKind(StrEnum):
    UNDERWAY = "underway"
    FAILED = "failed"
    SETTLED = "settled"


class KeptSource(BaseModel):
    snapshot: str
    media_type: MediaType


class Underway(Tagged):
    # The attempt waits its turn or runs; starts counts the times it began to run.
    kind: Literal[AttemptKind.UNDERWAY] = AttemptKind.UNDERWAY
    starts: Annotated[int, Field(ge=0)]


class FirstUnderway(Tagged):
    # An attempt at reading an item that holds no document yet, under way as one of an item
    # that holds one is. Once its source has arrived as a kind a reader can be shown as it is,
    # the file of the source is kept as it arrived until the attempt ends.
    kind: Literal[AttemptKind.UNDERWAY] = AttemptKind.UNDERWAY
    starts: Annotated[int, Field(ge=0)]
    arrival: KeptSource | None = None


class Failed(Tagged):
    kind: Literal[AttemptKind.FAILED] = AttemptKind.FAILED
    reason: str


class Settled(Tagged):
    kind: Literal[AttemptKind.SETTLED] = AttemptKind.SETTLED


class ReadingKind(StrEnum):
    UNREAD = "unread"
    READ = "read"


class Unread(Tagged):
    # Nothing has been read from the item's source yet.
    kind: Literal[ReadingKind.UNREAD] = ReadingKind.UNREAD
    attempt: Annotated[FirstUnderway | Failed, Field(discriminator="kind")]


class Read(Tagged):
    # The library keeps a document read from the item's source. The attempt is the latest
    # one, which may be a later one than the one that gave the document.
    kind: Literal[ReadingKind.READ] = ReadingKind.READ
    title: str
    document: str
    attempt: Annotated[Underway | Failed | Settled, Field(discriminator="kind")]


# What has come of reading an item's source into a document, and how the latest attempt at it
# stands. The five functions that follow are every change a reading goes through, and each
# refuses a reading it does not apply to.
Reading = Annotated[Unread | Read, Field(discriminator="kind")]

FIRST_READING = Unread(attempt=FirstUnderway(starts=0))


def is_underway(reading: Reading) -> bool:
    return isinstance(reading.attempt, Underway | FirstUnderway)


def reading_started(reading: Reading) -> Reading:
    # A new attempt joins the readings that wait their turn.
    match reading:
        case _ if is_underway(reading):
            raise ValueError(ALREADY_UNDERWAY)
        case Read(title=title, document=document):
            return Read(title=title, document=document, attempt=Underway(starts=0))
        case _:
            return FIRST_READING


def reading_begun(reading: Reading) -> Reading:
    # The attempt begins to run, or begins again after the service's stopping cut it off; one
    # that has begun as often as a reading may is given up instead.
    match reading:
        case Read(title=title, document=document, attempt=Underway(starts=starts)) if (
            starts < READING_STARTS
        ):
            return Read(title=title, document=document, attempt=Underway(starts=starts + 1))
        case Unread(attempt=FirstUnderway(starts=starts, arrival=arrival)) if (
            starts < READING_STARTS
        ):
            return Unread(attempt=FirstUnderway(starts=starts + 1, arrival=arrival))
        case _:
            return reading_failed(reading, CUT_OFF.format(starts=READING_STARTS))


def reading_arrived(reading: Reading, arrival: KeptSource) -> Reading:
    # The source of an item that holds no document yet has arrived, and is kept as it arrived
    # while it is read.
    match reading:
        case Unread(attempt=FirstUnderway(starts=starts)):
            return Unread(attempt=FirstUnderway(starts=starts, arrival=arrival))
        case _:
            raise ValueError(NO_FIRST_READING)


def reading_failed(reading: Reading, reason: str) -> Reading:
    failed = Failed(reason=reason)
    match reading:
        case _ if not is_underway(reading):
            raise ValueError(NOT_UNDERWAY)
        case Read(title=title, document=document):
            return Read(title=title, document=document, attempt=failed)
        case _:
            return Unread(attempt=failed)


def reading_settled(reading: Reading, title: str, document: str) -> Reading:
    if not is_underway(reading):
        raise ValueError(NOT_UNDERWAY)
    return Read(title=title, document=document, attempt=Settled())


def arrival_of(reading: Reading) -> list[KeptSource]:
    # The file kept of the source as it arrived for the attempt under way, if one is.
    match reading:
        case Unread(attempt=FirstUnderway(arrival=KeptSource() as arrival)):
            return [arrival]
        case _:
            return []


class Item(BaseModel):
    id: str
    origin: Origin
    added: AwareDatetime
    reading: Reading


def item_with(item: Item, reading: Reading) -> Item:
    return Item(id=item.id, origin=item.origin, added=item.added, reading=reading)


def holds_document(item: Item, document_id: str) -> bool:
    match item.reading:
        case Read(document=held):
            return held == document_id
        case _:
            return False


class SeenItem(BaseModel):
    # An item, and when its reader first had its document on show; none, if never. The media
    # type is that of the file kept of its source: beside the document it holds, or, while it
    # holds none, as its reading keeps it as it arrived; none while no file of it is kept.
    item: Item
    seen: AwareDatetime | None
    media_type: MediaType | None


class EarlierItem(BaseModel):
    # An item as forms 1 and 2 stored it: a web page, read when it was kept.
    id: str
    url: str
    title: str
    added: AwareDatetime


class Holding(BaseModel):
    # The document the library keeps for an item, and what the item is called by it.
    title: str
    document: Document


class StagedSnapshot(BaseModel):
    # A source's file, staged in the work directory to be kept under its name.
    name: str
    file: Path


class StagedPicture(BaseModel):
    # A picture's file, staged in the work directory to be kept under its name.
    name: str
    file: Path


class UnderwayItem(BaseModel):
    owner: str
    item_id: str


def field_path(*steps: tuple[type[BaseModel], str]) -> str:
    # The path of a field inside a stored body, for a query to read. Each step names a model
    # and a field of it, so a field that is renamed stops the service where the path is
    # built, not where a query quietly finds nothing.
    for model, field in steps:
        if field not in model.model_fields:
            raise LookupError(f"{model.__name__} has no field {field}")
    return ".".join(["$", *(field for _, field in steps)])


attempt_kind = sqlalchemy.func.json_extract(
    item_table.c.body, field_path((Item, "reading"), (Read, "attempt"), (Underway, "kind"))
)
reading_kind = sqlalchemy.func.json_extract(
    item_table.c.body, field_path((Item, "reading"), (Read, "kind"))
)
origin_kind = sqlalchemy.func.json_extract(
    item_table.c.body, field_path((Item, "origin"), (Link, "kind"))
)
# The subscription an item's origin names, of an item that a subscription brought.
origin_subscription = sqlalchemy.func.json_extract(
    item_table.c.body, field_path((Item, "origin"), (Subscribed, "subscription"))
)
kept_document_id = sqlalchemy.func.json_extract(
    item_table.c.body, field_path((Item, "reading"), (Read, "document"))
)
kept_title = sqlalchemy.func.json_extract(
    item_table.c.body, field_path((Item, "reading"), (Read, "title"))
)
SNAPSHOT_PATH = field_path((Document, "snapshot"))
MEDIA_TYPE_PATH = field_path((Document, "media_type"))
SPEAKERS_PATH = field_path((Document, "speakers"))
BLOCKS_PATH = field_path((Document, "blocks"))
SPEAKER_PATH = field_path((Paragraph, "speaker"))
PICTURE_NAME_PATH = field_path((Figure, "picture"), (KeptPicture, "name"))
document_snapshot = sqlalchemy.func.json_extract(document_table.c.body, SNAPSHOT_PATH)
document_archive = sqlalchemy.func.json_extract(document_table.c.body, "$.archive_url")
verified_snapshot = sqlalchemy.func.json_extract(
    document_table.c.body, field_path((Document, "verified_snapshot"))
)
# An older capture could have been checked against a different file. Keep any remaining
# copy until the capture is verified against this snapshot, even when a sharer lets it go.
document_keeps_file = document_archive.is_(None) | verified_snapshot.is_distinct_from(
    document_snapshot
)
document_media_type = sqlalchemy.func.json_extract(document_table.c.body, MEDIA_TYPE_PATH)
document_speakers = sqlalchemy.func.json_extract(document_table.c.body, SPEAKERS_PATH)
arrival_snapshot = sqlalchemy.func.json_extract(
    item_table.c.body,
    field_path(
        (Item, "reading"), (Unread, "attempt"), (FirstUnderway, "arrival"), (KeptSource, "snapshot")
    ),
)


def is_admin(owner: str | None) -> bool:
    # The admin is the one user of a self-hosted library, with accounts off, and the first
    # account made, which takes that user's id, with accounts on; no other owner is. None is the
    # owner of a request that carries no session.
    return owner == LOCAL_OWNER


def item_identity(owner: str, distinction: str) -> str:
    # What tells one of an owner's items from another: a link's url, or the hash of an
    # upload's bytes.
    return sha256(f"{owner}\n{distinction}".encode()).hexdigest()


def timestamp_text(instant: datetime) -> str:
    return str(TIMESTAMP.dump_python(instant, mode="json"))


@overload
def kept_time(kept: str) -> datetime: ...
@overload
def kept_time(kept: str | None) -> datetime | None: ...
def kept_time(kept: str | None) -> datetime | None:
    # A time as the library keeps it where there may be none: when an item was seen, where it
    # was, or when a note was pinned, where it is.
    return None if kept is None else TIMESTAMP.validate_python(kept)


def kept_media_type(reading: Reading, noted: str | None) -> str | None:
    # The media type of the file kept of an item's source, by its reading and the media type
    # noted of the document it holds: that one, or, while it holds none, that of the file its
    # reading keeps as it arrived; none while no file is kept.
    match reading:
        case Read(document=document_id):
            if noted is None:
                raise NotInLibrary(f"no media type is noted of document {document_id}")
            return noted
        case _:
            arrival = arrival_of(reading)
            return arrival[0].media_type if arrival else None


def seen_item(body: str, seen: str | None, noted: str | None) -> SeenItem:
    # An item as it is kept, with the time it was seen and the media type noted of the
    # document it holds, each as it is kept.
    item = Item.model_validate_json(body)
    return SeenItem(
        item=item, seen=kept_time(seen), media_type=kept_media_type(item.reading, noted)
    )


def replacing_insert(
    table: sqlalchemy.Table, row: Mapping[sqlalchemy.Column[Any], str | int | None]
) -> sqlite.Insert:
    insert = sqlite.insert(table).values(row)
    return insert.on_conflict_do_update(
        index_elements=list(table.primary_key.columns),
        set_={column: insert.excluded[column.name] for column in row if not column.primary_key},
    )


def digest_row(digest: Digest, owner: str) -> dict[sqlalchemy.Column[Any], str | int]:
    return {
        digest_table.c.document_id: digest.document_id,
        digest_table.c.style: digest.chosen.style,
        digest_table.c.owner: owner,
        digest_table.c.format: DIGEST_FORMAT,
        digest_table.c.body: digest.model_dump_json(),
    }


def is_busy(error: sqlalchemy.exc.OperationalError) -> bool:
    # Whether a failure on the library's file is another writer's holding it past the wait.
    return (
        isinstance(error.orig, sqlite3.Error)
        and error.orig.sqlite_errorcode & PRIMARY_CODE == sqlite3.SQLITE_BUSY
    )


def set_up_connection(connection: sqlite3.Connection, record: object) -> None:
    # What every connection to the library's file is given before it is used: the settings,
    # and sqlite-vec's functions over vectors, for the index of blocks. No other extension can
    # be loaded through the connection afterwards.
    for setting in (ENFORCE_FOREIGN_KEYS, WRITE_AHEAD, AWAIT_WRITER):
        connection.execute(setting)
    connection.enable_load_extension(True)
    sqlite_vec.load(connection)
    connection.enable_load_extension(False)


def bring_up_to_date(connection: sqlalchemy.Connection) -> None:
    # Rows of an earlier form are rewritten in the current one, once.
    latest_document = (
        sqlalchemy.select(document_table.c.id)
        .where(document_table.c.item_id == item_table.c.id)
        .order_by(document_table.c.kept.desc())
        .limit(1)
        .scalar_subquery()
    )
    earlier_items = connection.execute(
        sqlalchemy.select(item_table.c.body, latest_document).where(
            item_table.c.format < BODY_FORMAT
        )
    ).all()
    for body, document_id in earlier_items:
        earlier = EarlierItem.model_validate_json(body)
        item = Item(
            id=earlier.id,
            origin=Link(url=earlier.url),
            added=earlier.added,
            reading=Read(title=earlier.title, document=document_id, attempt=Settled()),
        )
        connection.execute(
            sqlalchemy.update(item_table)
            .where(item_table.c.id == item.id)
            .values(format=BODY_FORMAT, body=item.model_dump_json())
        )
    connection.execute(
        sqlalchemy.update(document_table)
        .where(document_table.c.format == EARLIER_DOCUMENT_FORMAT)
        .values(
            body=sqlalchemy.func.json_set(document_table.c.body, MEDIA_TYPE_PATH, HTML_MEDIA_TYPE)
        )
    )
    connection.execute(
        sqlalchemy.update(document_table)
        .where(document_table.c.format < BODY_FORMAT)
        .values(format=BODY_FORMAT)
    )
    number_unnumbered_documents(connection)
    give_digests_styles(connection)
    note_media_types(connection)


def note_media_types(connection: sqlalchemy.Connection) -> None:
    # A document kept before media types were noted beside documents, or by a service that
    # did not note them, has its media type noted from its body.
    connection.execute(
        sqlite.insert(media_type_table).from_select(
            [
                media_type_table.c.document_id,
                media_type_table.c.owner,
                media_type_table.c.media_type,
                media_type_table.c.format,
            ],
            sqlalchemy.select(
                document_table.c.id,
                document_table.c.owner,
                document_media_type,
                sqlalchemy.literal(MEDIA_TYPE_FORMAT),
            )
            .outerjoin(media_type_table, media_type_table.c.document_id == document_table.c.id)
            .where(media_type_table.c.document_id.is_(None)),
        )
    )


def give_digests_styles(connection: sqlalchemy.Connection) -> None:
    # A library kept before digests had styles keeps one digest a document, in a table keyed
    # by document alone. That table steps aside for one keyed by document and style, and each
    # of its digests is written into the new one as the overview it was written as, every
    # section a list, before it goes. A step is taken only where the steps before it were, so
    # that an opening cut off on the way is taken up by the next where it stopped.
    columns = sqlalchemy.inspect(connection).get_columns(digest_table.name)
    if digest_table.c.style.name not in {column["name"] for column in columns}:
        connection.execute(
            sqlalchemy.text(f'ALTER TABLE "{digest_table.name}" RENAME TO "{EARLIER_DIGEST_TABLE}"')
        )
        digest_table.create(connection)
    if sqlalchemy.inspect(connection).has_table(EARLIER_DIGEST_TABLE):
        kept = connection.execute(
            sqlalchemy.select(earlier_digest_table.c.owner, earlier_digest_table.c.body)
        ).all()
        rows: list[dict[str, str | int]] = []
        for owner, body in kept:
            earlier = EarlierDigest.model_validate_json(body)
            digest = Digest(
                document_id=earlier.document_id,
                chosen=RecipeChoice(style=DigestStyle.OVERVIEW),
                model=earlier.model,
                written=earlier.written,
                input_tokens=earlier.input_tokens,
                output_tokens=earlier.output_tokens,
                sections=[
                    Section(
                        title=section.title, form=SectionForm.LIST, statements=section.statements
                    )
                    for section in earlier.sections
                ],
            )
            rows.append({column.name: value for column, value in digest_row(digest, owner).items()})
        if rows:
            connection.execute(sqlite.insert(digest_table).on_conflict_do_nothing(), rows)
        earlier_digest_table.drop(connection)


def number_unnumbered_documents(connection: sqlalchemy.Connection) -> None:
    # A library kept before revisions were numbered holds documents without a number: each
    # item's are numbered after the numbers it has, in the order they were kept, and read when
    # they were kept. What a document holds is left as it is.
    unnumbered = connection.execute(
        sqlalchemy.select(
            document_table.c.id,
            document_table.c.owner,
            document_table.c.item_id,
            document_table.c.kept,
        )
        .outerjoin(revision_table, revision_table.c.document_id == document_table.c.id)
        .where(revision_table.c.document_id.is_(None))
        .order_by(document_table.c.item_id, document_table.c.kept, document_table.c.id)
    ).all()
    numbered = connection.execute(
        sqlalchemy.select(
            revision_table.c.item_id, sqlalchemy.func.max(revision_table.c.number)
        ).group_by(revision_table.c.item_id)
    )
    highest: dict[str, int] = {item_id: number for item_id, number in numbered}
    rows: list[dict[str, str | int]] = []
    for document_id, owner, item_id, kept in unnumbered:
        highest[item_id] = highest.get(item_id, FIRST_REVISION - 1) + 1
        rows.append(
            {
                revision_table.c.document_id.name: document_id,
                revision_table.c.owner.name: owner,
                revision_table.c.item_id.name: item_id,
                revision_table.c.number.name: highest[item_id],
                revision_table.c.read.name: kept,
                revision_table.c.format.name: REVISION_FORMAT,
            }
        )
    if rows:
        connection.execute(sqlalchemy.insert(revision_table), rows)


class OwnerTransaction:
    # One transaction on the library's database, and the owner on whose behalf it reads and
    # writes. Every store of rows is built on one, the library's own and those that other
    # modules keep in tables of theirs, and holds each of its queries to that owner.
    def __init__(self, connection: sqlalchemy.Connection, owner: str) -> None:
        self.connection = connection
        self.owner = owner


class AcrossOwners:
    # Reads the rows of every owner in one transaction: its one method runs the select it is
    # given, and only a select, and answers its rows. Each row names its owner, and any work on
    # the row is done in a transaction held to that owner.
    def __init__(self, connection: sqlalchemy.Connection) -> None:
        self.connection = connection

    def rows[*Columns](
        self, query: sqlalchemy.Select[*Columns]
    ) -> Sequence[sqlalchemy.Row[*Columns]]:
        return self.connection.execute(query).all()


class Library:
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner

    def start_item(self, item_id: str, origin: Origin) -> Item:
        earlier = self.sought(item_id)
        item = Item(
            id=item_id,
            origin=origin,
            added=earlier[0].added if earlier else datetime.now(UTC),
            reading=reading_started(earlier[0].reading) if earlier else FIRST_READING,
        )
        self.keep_item(item)
        return item

    def keep_item(self, item: Item) -> None:
        self.connection.execute(
            replacing_insert(
                item_table,
                {
                    item_table.c.id: item.id,
                    item_table.c.owner: self.owner,
                    item_table.c.added: timestamp_text(item.added),
                    item_table.c.format: BODY_FORMAT,
                    item_table.c.body: item.model_dump_json(),
                },
            )
        )

    def keep_document(self, document: Document, read: datetime) -> bool:
        # A document read from an item's source is a revision of the item: a new one, numbered
        # one above the item's highest, unless the item was read into this document before.
        # Then the document stays as it was first kept, with the file kept beside it then, and
        # so does its revision: what a document is never changes under its id, and only a
        # figure without a picture may be given one later (give_pictures). Whether the
        # document is new to the library.
        kept = self.connection.execute(
            sqlite.insert(document_table)
            .values(
                {
                    document_table.c.id: document.id,
                    document_table.c.owner: self.owner,
                    document_table.c.item_id: document.item_id,
                    document_table.c.kept: timestamp_text(read),
                    document_table.c.format: BODY_FORMAT,
                    document_table.c.body: document.model_dump_json(),
                }
            )
            .on_conflict_do_nothing(index_elements=[document_table.c.id])
        )
        self.connection.execute(
            sqlite.insert(media_type_table)
            .values(
                {
                    media_type_table.c.document_id: document.id,
                    media_type_table.c.owner: self.owner,
                    media_type_table.c.media_type: document.media_type,
                    media_type_table.c.format: MEDIA_TYPE_FORMAT,
                }
            )
            .on_conflict_do_nothing(index_elements=[media_type_table.c.document_id])
        )
        next_number = sqlalchemy.select(
            sqlalchemy.literal(document.id),
            sqlalchemy.literal(self.owner),
            sqlalchemy.literal(document.item_id),
            sqlalchemy.func.coalesce(
                sqlalchemy.func.max(revision_table.c.number), FIRST_REVISION - 1
            )
            + 1,
            sqlalchemy.literal(timestamp_text(read)),
            sqlalchemy.literal(REVISION_FORMAT),
        ).where(revision_table.c.item_id == document.item_id)
        self.connection.execute(
            sqlite.insert(revision_table)
            .from_select(
                [
                    revision_table.c.document_id,
                    revision_table.c.owner,
                    revision_table.c.item_id,
                    revision_table.c.number,
                    revision_table.c.read,
                    revision_table.c.format,
                ],
                next_number,
            )
            .on_conflict_do_nothing(index_elements=[revision_table.c.document_id])
        )
        return bool(kept.rowcount)

    def note_publication(self, document_id: str, day: date | None) -> None:
        # The same text can arrive again with publication metadata it lacked.
        # Keep the first date found, even if a later copy omits or changes it.
        self.connection.execute(
            sqlite.insert(publication_table)
            .values(document_id=document_id, owner=self.owner, day=day)
            .on_conflict_do_update(
                index_elements=[publication_table.c.document_id],
                set_={"day": day},
                where=(publication_table.c.owner == self.owner) & publication_table.c.day.is_(None),
            )
        )

    def give_pictures(self, document: Document) -> set[str]:
        # A reading that gives a document kept already gives each figure of the kept one that
        # has no picture the picture this reading found for it, as a page kept before pictures
        # were kept, or one whose picture failed to arrive, may be read again. A figure that
        # has a picture keeps it, and nothing else of the document changes: a picture is no
        # part of what the document is. The names of the pictures given.
        kept = self.owned_document(document.id)
        blocks = list(kept.blocks)
        given: set[str] = set()
        for number, (held, read) in enumerate(zip(kept.blocks, document.blocks, strict=True)):
            if (
                isinstance(held, Figure)
                and held.picture is None
                and isinstance(read, Figure)
                and read.picture is not None
            ):
                blocks[number] = held.model_copy(update={"picture": read.picture})
                given.add(read.picture.name)
        if given:
            self.connection.execute(
                sqlalchemy.update(document_table)
                .where(document_table.c.owner == self.owner, document_table.c.id == document.id)
                .values(body=kept.model_copy(update={"blocks": blocks}).model_dump_json())
            )
        return given

    def keep_digest(self, digest: Digest) -> None:
        # In place of the digest of the same document and style, if one is kept.
        self.connection.execute(replacing_insert(digest_table, digest_row(digest, self.owner)))

    def items(self, *where: sqlalchemy.ColumnElement[bool]) -> list[Item]:
        bodies = self.connection.execute(
            sqlalchemy.select(item_table.c.body)
            .where(item_table.c.owner == self.owner, *where)
            .order_by(item_table.c.added.desc())
        ).scalars()
        return [Item.model_validate_json(body) for body in bodies]

    def seen_items(self) -> list[SeenItem]:
        # Every item with when it was seen and the media type of its source, the one added
        # last first.
        rows = self.connection.execute(
            sqlalchemy.select(item_table.c.body, seen_table.c.seen, media_type_table.c.media_type)
            .outerjoin(seen_table, seen_table.c.item_id == item_table.c.id)
            .outerjoin(
                media_type_table,
                (media_type_table.c.owner == self.owner)
                & (media_type_table.c.document_id == kept_document_id),
            )
            .where(item_table.c.owner == self.owner)
            .order_by(item_table.c.added.desc())
        ).all()
        return [seen_item(body, seen, noted) for body, seen, noted in rows]

    def seen_as(self, item: Item) -> SeenItem:
        # An item as an operation on it left it, with when it was seen and the media type of
        # its source.
        seen = self.connection.execute(
            sqlalchemy.select(seen_table.c.seen).where(
                seen_table.c.owner == self.owner, seen_table.c.item_id == item.id
            )
        ).scalar_one_or_none()
        held = [item.reading.document] if isinstance(item.reading, Read) else []
        noted = self.connection.execute(
            sqlalchemy.select(media_type_table.c.media_type).where(
                media_type_table.c.owner == self.owner, media_type_table.c.document_id.in_(held)
            )
        ).scalar_one_or_none()
        return SeenItem(
            item=item, seen=kept_time(seen), media_type=kept_media_type(item.reading, noted)
        )

    def see(self, item_id: str, at: datetime) -> SeenItem:
        # The item is seen at the time given, unless it was seen before, which stays the time.
        item = self.item(item_id)
        self.connection.execute(
            sqlite.insert(seen_table)
            .values(
                {
                    seen_table.c.item_id: item_id,
                    seen_table.c.owner: self.owner,
                    seen_table.c.seen: timestamp_text(at),
                    seen_table.c.format: SEEN_FORMAT,
                }
            )
            .on_conflict_do_nothing(index_elements=[seen_table.c.item_id])
        )
        return self.seen_as(item)

    def keep_seen(self, item_id: str, seen: datetime | None) -> None:
        # The item was seen at the time given, or never, as an operation that a reader takes
        # back, or the trash's restoring, puts it back.
        self.connection.execute(
            sqlalchemy.delete(seen_table).where(
                seen_table.c.owner == self.owner, seen_table.c.item_id == item_id
            )
        )
        if seen is not None:
            self.see(item_id, seen)

    def sought(self, item_id: str) -> list[Item]:
        # The item of this id when the library holds it, and nothing when it does not.
        bodies = self.connection.execute(
            sqlalchemy.select(item_table.c.body).where(
                item_table.c.owner == self.owner, item_table.c.id == item_id
            )
        ).scalars()
        return [Item.model_validate_json(body) for body in bodies]

    def item(self, item_id: str) -> Item:
        found = self.sought(item_id)
        if not found:
            raise missing_item(item_id)
        return found[0]

    def holding(self, item_id: str) -> Holding:
        kept = self.connection.execute(
            sqlalchemy.select(kept_title, document_table.c.body)
            .select_from(item_table)
            .join(document_table, document_table.c.id == kept_document_id)
            .where(item_table.c.owner == self.owner, item_table.c.id == item_id)
        ).one_or_none()
        if kept is None:
            raise NotInLibrary(f"item {item_id} has no document in the library")
        return Holding(title=kept[0], document=Document.model_validate_json(kept[1]))

    def owned_document(self, document_id: str) -> Document:
        # A document of the owner's by its id: one that an item of theirs holds, or held when
        # a reader began to ask of it. Another owner's document is not found.
        body = self.connection.execute(
            sqlalchemy.select(document_table.c.body).where(
                document_table.c.owner == self.owner, document_table.c.id == document_id
            )
        ).scalar_one_or_none()
        if body is None:
            raise NotInLibrary(f"document {document_id} is not in the library")
        return Document.model_validate_json(body)

    def item_document(self, item_id: str, document_id: str) -> Document:
        document = self.owned_document(document_id)
        if document.item_id != item_id:
            raise NotInLibrary(f"document {document_id} is no revision of item {item_id}")
        return document

    def keep_speakers(self, document_id: str, speakers: dict[SpeakerId, Speaker]) -> None:
        # In place of the speakers of the document, which are the same by other names.
        kept = sqlalchemy.func.json(SPEAKERS.dump_json(speakers).decode())
        self.connection.execute(
            sqlalchemy.update(document_table)
            .where(document_table.c.owner == self.owner, document_table.c.id == document_id)
            .values(body=sqlalchemy.func.json_set(document_table.c.body, SPEAKERS_PATH, kept))
        )

    def spoken_blocks(self, places: list[tuple[str, int]]) -> dict[tuple[str, int], str | None]:
        # Of the blocks given by their documents and numbers, those of recordings, each with the
        # name of the speaker who speaks it, if one does.
        block = sqlalchemy.func.json_each(document_table.c.body, BLOCKS_PATH).table_valued(
            "key", "value", joins_implicitly=True
        )
        rows = self.connection.execute(
            sqlalchemy.select(
                document_table.c.id,
                block.c.key,
                sqlalchemy.func.json_extract(block.c.value, SPEAKER_PATH),
                document_speakers,
            )
            .join(media_type_table, media_type_table.c.document_id == document_table.c.id)
            .where(
                document_table.c.owner == self.owner,
                sqlalchemy.or_(
                    *(
                        media_type_table.c.media_type.startswith(kind)
                        for kind in RECORDING_MEDIA_TYPES
                    )
                ),
                sqlalchemy.tuple_(document_table.c.id, block.c.key).in_(places),
            )
        ).all()
        return {
            (document, number): SPEAKERS.validate_json(speakers)[speaker].name if speaker else None
            for document, number, speaker, speakers in rows
        }

    def kept_picture(self, document_id: str, name: str) -> KeptPicture:
        # A picture that a figure of the owner's document carries, by its name. A picture that
        # the document does not name is not found, though the library may keep it for another.
        pictures = [
            block.picture
            for block in self.owned_document(document_id).blocks
            if isinstance(block, Figure) and block.picture is not None
        ]
        named = [picture for picture in pictures if picture.name == name]
        if not named:
            raise NotInLibrary(f"document {document_id} holds no picture {name}")
        return named[0]

    def record_release(
        self, document: Document, archive_url: str | None, *, verified_snapshot: str | None = None
    ) -> None:
        recorded = document.model_copy(
            update={"archive_url": archive_url, "verified_snapshot": verified_snapshot}
        )
        self.connection.execute(
            sqlalchemy.update(document_table)
            .where(document_table.c.owner == self.owner, document_table.c.id == document.id)
            .values(body=recorded.model_dump_json())
        )

    def keeps_snapshot(self, snapshot: str) -> bool:
        # Count a file once in this library. Whether another account holds the same
        # bytes must not change what a reader learns when releasing an original.
        return self.connection.execute(
            sqlalchemy.select(
                sqlalchemy.exists().where(
                    document_table.c.owner == self.owner,
                    document_snapshot == snapshot,
                    document_keeps_file,
                )
                | sqlalchemy.exists().where(
                    item_table.c.owner == self.owner, arrival_snapshot == snapshot
                )
            )
        ).scalar_one()

    def kept_source(self, item_id: str) -> KeptSource:
        # The file of the item's source beside the document it holds, or, while it holds none,
        # the one its reading keeps as it arrived.
        reading = self.item(item_id).reading
        match reading:
            case Read(document=document_id):
                snapshot, media_type, archive = self.connection.execute(
                    sqlalchemy.select(
                        document_snapshot, document_media_type, document_archive
                    ).where(
                        document_table.c.owner == self.owner, document_table.c.id == document_id
                    )
                ).one()
                if archive:
                    raise NotInLibrary(f"item {item_id} released its source")
                return KeptSource(snapshot=snapshot, media_type=media_type)
            case _:
                arrival = arrival_of(reading)
                if not arrival:
                    raise NotInLibrary(f"item {item_id} keeps no file of its source")
                return arrival[0]

    def kept_digest(self, document_id: str, style: DigestStyle) -> Digest | None:
        body = self.connection.execute(
            sqlalchemy.select(digest_table.c.body).where(
                digest_table.c.owner == self.owner,
                digest_table.c.document_id == document_id,
                digest_table.c.style == style,
            )
        ).scalar_one_or_none()
        return None if body is None else Digest.model_validate_json(body)

    def kept_digests(self, document_id: str) -> list[Digest]:
        # One of each style kept, in the order the styles are offered.
        bodies = self.connection.execute(
            sqlalchemy.select(digest_table.c.body).where(
                digest_table.c.owner == self.owner, digest_table.c.document_id == document_id
            )
        ).scalars()
        styles = list(DigestStyle)
        return sorted(
            (Digest.model_validate_json(body) for body in bodies),
            key=lambda digest: styles.index(digest.chosen.style),
        )


class LibraryStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.snapshots = directory / SNAPSHOT_DIRECTORY
        self.pictures = directory / PICTURE_DIRECTORY
        self.uploads = directory / UPLOAD_DIRECTORY
        self.work = directory / WORK_DIRECTORY
        for kept in (self.snapshots, self.pictures, self.uploads, self.work):
            kept.mkdir(parents=True, exist_ok=True)
        # One service at a time works on a library; a second one stops here.
        self.lock = FileLock(directory / LOCK_FILE)
        self.lock.acquire(timeout=0)
        self.engine = sqlalchemy.create_engine(f"sqlite:///{directory / LIBRARY_FILE}")
        sqlalchemy.event.listen(self.engine, CONNECT, set_up_connection)
        metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            bring_up_to_date(connection)

    @contextmanager
    def transaction(self, owner: str) -> Iterator[OwnerTransaction]:
        # Python's sqlite3 begins the transaction at its first write: each read before that
        # reads the library as it stands then, and another writer may change it in between.
        with self.engine.begin() as connection:
            yield OwnerTransaction(connection=connection, owner=owner)

    @contextmanager
    def read_transaction(self, owner: str) -> Iterator[OwnerTransaction]:
        # A transaction that only reads, whose reads all see the library as it stood at the
        # first of them, for an answer read in several queries. It waits for no writer.
        with self.engine.begin() as connection:
            connection.exec_driver_sql(BEGIN_READING)
            yield OwnerTransaction(connection=connection, owner=owner)

    @contextmanager
    def write_transaction(
        self, owner: str, patience_milliseconds: int = WRITER_PATIENCE_MILLISECONDS
    ) -> Iterator[OwnerTransaction]:
        # A transaction that holds the library's file for writing from its start, for an
        # operation that reads, decides and writes: what it reads stays as it read it until it
        # ends, for any other writer waits for it, as it waits for one at work. One that would
        # rather do without than wait long waits for the file as long as it is given.
        hurried = patience_milliseconds != WRITER_PATIENCE_MILLISECONDS
        with self.engine.begin() as connection:
            if hurried:
                connection.exec_driver_sql(
                    AWAIT_WRITER_FOR.format(milliseconds=patience_milliseconds)
                )
            try:
                connection.exec_driver_sql(BEGIN_WRITING)
                yield OwnerTransaction(connection=connection, owner=owner)
            finally:
                if hurried:
                    connection.exec_driver_sql(AWAIT_WRITER)

    @contextmanager
    def library(self, owner: str) -> Iterator[Library]:
        with self.transaction(owner) as transaction:
            yield Library(transaction)

    @contextmanager
    def every_owner(self) -> Iterator[AcrossOwners]:
        # A reading of every owner's rows in one transaction, for the schedule of subscriptions
        # and trash, the queue of flashes, and the worker keeping the index of items and notes.
        # owners() would not do, for it names only those who hold an item, and a reader may
        # subscribe, or write a note, before anything is read.
        with self.engine.begin() as connection:
            yield AcrossOwners(connection)

    def close(self) -> None:
        # The connections to the library's file that wait to be used again are closed. A thread
        # still at work opens one anew, and the lock is held until the process ends.
        self.engine.dispose()

    def owners(self) -> list[str]:
        # Everyone who has an item in the library.
        with self.engine.begin() as connection:
            return list(
                connection.execute(sqlalchemy.select(item_table.c.owner).distinct()).scalars()
            )

    def underway(self) -> list[UnderwayItem]:
        with self.engine.begin() as connection:
            rows = connection.execute(
                sqlalchemy.select(item_table.c.owner, item_table.c.id).where(
                    attempt_kind == AttemptKind.UNDERWAY
                )
            )
            return [UnderwayItem(owner=owner, item_id=item_id) for owner, item_id in rows]

    def clear_work(self) -> None:
        # What a reading leaves in the work directory when the service stops under it.
        shutil.rmtree(self.work)
        self.work.mkdir()

    def clear_uploads(self, awaited: set[str]) -> None:
        # A waiting copy that no reading under way is going to read, left when the service
        # stopped between the end of a reading and the removal of its copy.
        for waiting in self.uploads.iterdir():
            if waiting.name not in awaited:
                waiting.unlink()

    def staged(self, content: BinaryIO) -> Path:
        # Bytes arrive in the work directory and are moved to their place whole. A copy that
        # fails partway, as on a full disk, while it writes or as it is closed, is removed.
        partway: Path | None = None
        try:
            with NamedTemporaryFile(dir=self.work, delete=False) as arrived:
                partway = Path(arrived.name)
                shutil.copyfileobj(content, arrived)
        except BaseException:
            if partway is not None:
                partway.unlink(missing_ok=True)
            raise
        return Path(arrived.name)

    def staged_named(self, file: Path) -> tuple[str, Path]:
        # A copy of a file's bytes in the work directory, and the name those bytes hash to.
        with file.open("rb") as content:
            name = file_digest(content, CONTENT_HASH).hexdigest()
            content.seek(0)
            return name, self.staged(content)

    def snapshot(self, name: str) -> Path:
        return self.snapshots / name[:2] / name

    def staged_snapshot(self, file: Path) -> StagedSnapshot:
        name, staged = self.staged_named(file)
        return StagedSnapshot(name=name, file=staged)

    def keep_snapshot(self, staged: StagedSnapshot) -> None:
        kept = self.snapshot(staged.name)
        kept.parent.mkdir(parents=True, exist_ok=True)
        staged.file.replace(kept)

    def picture(self, name: str) -> Path:
        return self.pictures / name[:2] / name

    def staged_picture(self, file: Path) -> StagedPicture:
        name, staged = self.staged_named(file)
        return StagedPicture(name=name, file=staged)

    def keep_picture(self, staged: StagedPicture) -> None:
        # A picture is kept once, however many figures, documents and owners name it: the
        # bytes kept under its name already are the same bytes.
        kept = self.picture(staged.name)
        kept.parent.mkdir(parents=True, exist_ok=True)
        staged.file.replace(kept)

    def release_arrival(self, arrival: KeptSource) -> None:
        # A file a reading kept of its source as it arrived goes once no one keeps it.
        # Its caller holds other changes to files and to what names them until it goes.
        held = sqlalchemy.select(
            sqlalchemy.exists().where(document_snapshot == arrival.snapshot, document_keeps_file)
            | sqlalchemy.exists().where(arrival_snapshot == arrival.snapshot)
        )
        with self.engine.begin() as connection:
            if not connection.execute(held).scalar_one():
                self.snapshot(arrival.snapshot).unlink()

    def release_files(self, snapshots: set[str], pictures: set[str]) -> None:
        # Of the files given, those a document of anyone's or a reading under way names stay.
        # The documents are read once for all the names: a figure's picture is named by it alone.
        # Its caller keeps every other change to the files and to what names them waiting
        # meanwhile.
        block = sqlalchemy.func.json_each(document_table.c.body, BLOCKS_PATH).table_valued(
            "value", joins_implicitly=True
        )
        picture_name = sqlalchemy.func.json_extract(block.c.value, PICTURE_NAME_PATH)
        with self.engine.begin() as connection:
            held_snapshots = set(
                connection.execute(
                    sqlalchemy.union(
                        sqlalchemy.select(document_snapshot).where(
                            document_snapshot.in_(snapshots), document_keeps_file
                        ),
                        sqlalchemy.select(arrival_snapshot).where(arrival_snapshot.in_(snapshots)),
                    )
                ).scalars()
            )
            held_pictures = set(
                connection.execute(
                    sqlalchemy.select(picture_name)
                    .distinct()
                    .select_from(document_table)
                    .where(picture_name.in_(pictures))
                ).scalars()
            )
        for name in snapshots - held_snapshots:
            self.snapshot(name).unlink(missing_ok=True)
        for name in pictures - held_pictures:
            self.picture(name).unlink(missing_ok=True)

    def upload(self, item_id: str) -> Path:
        # Where an upload waits, under the id of its item, while its reading is under way.
        return self.uploads / item_id

    def upload_identity(self, owner: str, arrived: Path) -> str:
        with arrived.open("rb") as content:
            return item_identity(owner, file_digest(content, CONTENT_HASH).hexdigest())
