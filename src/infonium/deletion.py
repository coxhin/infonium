# Deleting an item for good: every row of the library that holds anything of it, in every table,
# and every file kept for it that nothing else names. The rows an item keeps are these, by the
# item's id or the ids of its documents, every revision's:
#
# - item: the item itself; document: each revision's document; revision: each revision's number;
#   media_type, publication: each document's media type and a page's publication day;
# - seen, reading_mark, trash: when it was seen, its mark, and its time in the trash;
# - item_placement: its folder;
# - digest: each document's digests; translation, translated_block: each document's
#   translations and their blocks; given_name, awaited_names: the names given to a recording's
#   speakers, and the naming awaited;
# - highlight: its highlights; note_passage: the passages of notes that lie in it, which become
#   citations of a deleted item (note.py); item_turn: its conversation; library_turn: the
#   citations of its documents in the conversation about the library, which its statements lose;
# - posting: the postings admitted as it, or naming the address it was read from, which say it
#   was deleted (subscriptions/subscription.py);
# - search_document, search_block and the owner's table of words: its documents in the index,
#   their blocks, their vectors and their words;
# - finding_item, finding_text and the owner's search words: its title, texts, translations and
#   any pending changes to them.
#
# Its files are the snapshots of its sources, a recording's sound among them, which are kept
# under their documents' names for them, the pictures of its documents' figures, and the copy
# of an upload that waits to be read; a snapshot or picture that another document names, of the
# same item's owner or another's, stays. Their names are written down with the deletion of the
# rows, in the same transaction, and crossed out once the files are released, so that files a
# failure or a stop left are released at the next sweep.
import logging
from collections.abc import Callable, Iterator, Sequence
from concurrent import futures
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from threading import Event
from uuid import uuid4

import sqlalchemy
from pydantic import AwareDatetime, BaseModel, TypeAdapter

from infonium.chat import Answering, ConversationBusy
from infonium.document import Document, Figure
from infonium.finding.index import purge_words as purge_finding_words
from infonium.finding.intake import forget_item as forget_findings
from infonium.folder import item_placement_table
from infonium.framedpage import KeptPages
from infonium.highlight import highlight_table
from infonium.intake import Intake
from infonium.item_conversation import ItemConversation, item_turns
from infonium.library import (
    AcrossOwners,
    Item,
    Library,
    LibraryStore,
    Link,
    NotInLibrary,
    OwnerTransaction,
    Subscribed,
    arrival_of,
    digest_table,
    document_table,
    is_busy,
    is_underway,
    item_table,
    media_type_table,
    metadata,
    publication_table,
    revision_table,
    seen_table,
)
from infonium.library_conversation import LibraryConversation, library_turns
from infonium.marks import (
    TRASH_KEPT,
    Marks,
    NotInTrash,
    TrashedAgain,
    TrashedItem,
    every_trashed,
    reading_mark_table,
    trash_table,
)
from infonium.note import Notes
from infonium.search import BlockIndex, indexed_document_table, purge_words, take_out
from infonium.shelf import translated_block_table, translation_table
from infonium.speakers.given import given_name_table
from infonium.speakers.namer import awaited_names_table
from infonium.subscriptions.poller import Poller
from infonium.subscriptions.subscription import Subscriptions
from infonium.translator import Translator

# How often the service looks for items whose time in the trash is over.
SWEEP_INTERVAL = timedelta(hours=1)
# How long the service, as it stops, waits for a sweep to end the deletion it is at.
SWEEP_ENDING = timedelta(seconds=10)
READING_UNDERWAY = "item {item_id} is being read: it is deleted for good once its reading has ended"
# What a question asked, or another deletion begun, while an item is being deleted is told.
ITEM_DELETING = "this item is being deleted for good"
LIBRARY_DELETING = "an item of the library is being deleted for good"
RELEASE_FORMAT = 1
NAMES = TypeAdapter(list[str])

logger = logging.getLogger(__name__)

# The tables that hold rows of a document by its id, which go with it.
DOCUMENT_TABLES = (
    digest_table,
    media_type_table,
    publication_table,
    translated_block_table,
    translation_table,
    given_name_table,
    awaited_names_table,
)
# The tables that hold rows of an item by its id, which go with it, but the item's own.
ITEM_TABLES = (seen_table, reading_mark_table, trash_table, item_placement_table)
# Files still to be released, written with the deletion of an item or the verified capture
# of a source and taken out once released. An upload waits under the item's id.
release_table = sqlalchemy.Table(
    "file_release",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("item_id", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("snapshots", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("pictures", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)


class ReadingUnderway(Exception):
    # An item that is being read is not deleted for good until its reading has ended.
    pass


# Why an item is not deleted for good now: it is being read, a question about it or the library
# is being answered or another item is being deleted, it is no longer in the trash or the
# library, or it was moved to the trash again since the reader or the sweep saw it.
WAITING = (ReadingUnderway, ConversationBusy, NotInTrash, NotInLibrary, TrashedAgain)


class Forgotten(BaseModel):
    # What deleting an item for good took out of the library's tables: its documents, and the
    # names of the files kept for it, which go unless another document names them.
    documents: list[str]
    snapshots: set[str]
    pictures: set[str]


class Release(BaseModel):
    # The files of an item written down to be released.
    id: str
    owner: str
    item_id: str
    snapshots: set[str]
    pictures: set[str]


class Doomed(BaseModel):
    # When the item was moved to the trash, as the question or the sweep saw it. Only earlier
    # clients name an item without saying when it was moved there.
    item_id: str
    trashed: AwareDatetime | None


def source_release(owner: str, document: Document) -> Release:
    # A retry of the same original resumes one job. Re-adding the same text with different
    # bytes must leave the previous job intact.
    return Release(
        id=f"source-{document.id}-{document.snapshot}",
        owner=owner,
        item_id=document.item_id,
        snapshots={document.snapshot},
        pictures=set(),
    )


def release_pending(transaction: OwnerTransaction, release: Release) -> bool:
    return transaction.connection.execute(
        sqlalchemy.select(
            sqlalchemy.exists().where(
                release_table.c.owner == transaction.owner, release_table.c.id == release.id
            )
        )
    ).scalar_one()


def write_release(transaction: OwnerTransaction, release: Release) -> None:
    transaction.connection.execute(
        sqlalchemy.insert(release_table).values(
            {
                release_table.c.id: release.id,
                release_table.c.owner: release.owner,
                release_table.c.item_id: release.item_id,
                release_table.c.snapshots: NAMES.dump_json(sorted(release.snapshots)).decode(),
                release_table.c.pictures: NAMES.dump_json(sorted(release.pictures)).decode(),
                release_table.c.format: RELEASE_FORMAT,
            }
        )
    )


def releases_left(every_owner: AcrossOwners) -> Sequence[sqlalchemy.Row[str, str, str, str, str]]:
    # As they are kept: the names are read one release at a time, as each is released.
    return every_owner.rows(
        sqlalchemy.select(
            release_table.c.id,
            release_table.c.owner,
            release_table.c.item_id,
            release_table.c.snapshots,
            release_table.c.pictures,
        )
    )


def release_of(release_id: str, owner: str, item_id: str, snapshots: str, pictures: str) -> Release:
    return Release(
        id=release_id,
        owner=owner,
        item_id=item_id,
        snapshots=set(NAMES.validate_json(snapshots)),
        pictures=set(NAMES.validate_json(pictures)),
    )


def addresses_of(item: Item) -> list[str]:
    # The address an item was read from, which postings may name; an upload has none.
    match item.origin:
        case Link(url=url) | Subscribed(url=url):
            return [url]
        case _:
            return []


def forget_rows(transaction: OwnerTransaction, item: Item) -> Forgotten:
    # Every row of the owner's library that holds anything of the item goes, the rows that name
    # another before the one they name, as the library's file refuses otherwise.
    connection = transaction.connection
    owner = transaction.owner
    kept = connection.execute(
        sqlalchemy.select(document_table.c.id, document_table.c.body).where(
            document_table.c.owner == owner, document_table.c.item_id == item.id
        )
    ).all()
    documents = [Document.model_validate_json(body) for _, body in kept]
    document_ids = [document.id for document in documents]
    Notes(transaction).forget_item(item.id)
    connection.execute(
        sqlalchemy.delete(highlight_table).where(
            highlight_table.c.owner == owner, highlight_table.c.item_id == item.id
        )
    )
    connection.execute(
        sqlalchemy.delete(revision_table).where(
            revision_table.c.owner == owner, revision_table.c.item_id == item.id
        )
    )
    for table in DOCUMENT_TABLES:
        connection.execute(
            sqlalchemy.delete(table).where(
                table.c.owner == owner, table.c.document_id.in_(document_ids)
            )
        )
    # The index may hold a document of the item that the item no longer holds, until its worker
    # takes it out.
    indexed = connection.execute(
        sqlalchemy.select(indexed_document_table.c.document_id).where(
            indexed_document_table.c.owner == owner, indexed_document_table.c.item_id == item.id
        )
    ).scalars()
    for document_id in {*document_ids, *indexed}:
        take_out(transaction, document_id)
    item_turns(transaction, item.id).forget()
    library_turns(transaction).forget_sources(set(document_ids))
    for table in ITEM_TABLES:
        connection.execute(
            sqlalchemy.delete(table).where(table.c.owner == owner, table.c.item_id == item.id)
        )
    Subscriptions(transaction).forget_item(item.id, addresses_of(item))
    connection.execute(
        sqlalchemy.delete(document_table).where(
            document_table.c.owner == owner, document_table.c.item_id == item.id
        )
    )
    connection.execute(
        sqlalchemy.delete(item_table).where(item_table.c.owner == owner, item_table.c.id == item.id)
    )
    forget_findings(transaction, item.id, document_ids)
    return Forgotten(
        documents=document_ids,
        snapshots={document.snapshot for document in documents}
        | {arrival.snapshot for arrival in arrival_of(item.reading)},
        pictures={
            block.picture.name
            for document in documents
            for block in document.blocks
            if isinstance(block, Figure) and block.picture is not None
        },
    )


class Deletion:
    # Deletes items for good. While it deletes one, nothing else changes what the library keeps
    # of it: no question about the item or the library is answered, no posting is admitted, no
    # reading keeps a document or a file, no translation keeps a block and the index takes no
    # document in or out.
    def __init__(
        self,
        store: LibraryStore,
        intake: Intake,
        poller: Poller,
        translator: Translator,
        index: BlockIndex,
        answering: Answering,
        pages: KeptPages,
    ) -> None:
        self.store = store
        self.intake = intake
        self.poller = poller
        self.translator = translator
        self.index = index
        self.answering = answering
        self.pages = pages

    @contextmanager
    def quiesced(self) -> Iterator[None]:
        # The workers that change what the library keeps of an item, each held still, in the
        # order the service takes them in elsewhere: a worker taken later never waits for one
        # taken before it. Flash writers keep no files and recheck the item in a library
        # write transaction. That transaction orders their writes with deletion, and the
        # pending row is removed by the item's foreign key cascade.
        with ExitStack() as held:
            for worker in (self.poller, self.intake, self.translator, self.index):
                held.enter_context(worker.quiesced())
            yield

    def delete(self, owner: str, item_id: str, trashed: datetime | None = None) -> None:
        # Only an item in the trash is deleted for good; one that is being read, or about which
        # a question is being answered, is refused until that has ended.
        self.forget(owner, Doomed(item_id=item_id, trashed=trashed))
        self.purge_words(owner)

    def delete_each(self, owner: str, item_ids: list[str] | dict[str, datetime]) -> list[str]:
        # Deletes each of the owner's items given for good, as delete does; one that is refused,
        # or whose deletion fails, stays as it is. The items deleted.
        named = dict.fromkeys(item_ids) if isinstance(item_ids, list) else item_ids
        return self.forget_each(
            owner, [Doomed(item_id=item, trashed=at) for item, at in named.items()], Event()
        )

    def delete_due(self, owner: str, due: list[TrashedItem], stopped: Event) -> list[str]:
        # Deletes each of the owner's items whose time in the trash was found over, as delete_each
        # does, but one moved to the trash again since, until stopped. The items deleted.
        return self.forget_each(
            owner,
            [Doomed(item_id=trashed.item_id, trashed=trashed.trashed) for trashed in due],
            stopped,
        )

    def forget_each(self, owner: str, doomed: list[Doomed], stopped: Event) -> list[str]:
        # A failure of one item's deletion is the item's alone: the item is left for a later
        # round, and the others are deleted.
        deleted: list[str] = []
        for each in doomed:
            if stopped.is_set():
                break
            try:
                self.forget(owner, each)
            except WAITING as waiting:
                logger.info("item %s is not deleted for good now: %s", each.item_id, waiting)
            except Exception:
                logger.exception(
                    "item %s of %s is not deleted for good, and is left for a later round",
                    each.item_id,
                    owner,
                )
            else:
                deleted.append(each.item_id)
        if deleted:
            try:
                self.purge_words(owner)
            except Exception:
                logger.exception(
                    "the words of items of %s deleted for good are left in its index until a"
                    " later deletion",
                    owner,
                )
        return deleted

    def purge_words(self, owner: str) -> None:
        with self.index.quiesced(), self.store.write_transaction(owner) as transaction:
            purge_words(transaction)
            purge_finding_words(transaction)

    def forget(self, owner: str, doomed: Doomed) -> None:
        item_id = doomed.item_id
        with ExitStack() as held:
            held.enter_context(
                self.answering.claimed(
                    ItemConversation(owner=owner, item_id=item_id), ITEM_DELETING
                )
            )
            held.enter_context(
                self.answering.claimed(LibraryConversation(owner=owner), LIBRARY_DELETING)
            )
            held.enter_context(self.quiesced())
            with self.store.write_transaction(owner) as transaction:
                Marks(transaction).held_in_trash(item_id, doomed.trashed)
                item = Library(transaction).item(item_id)
                if is_underway(item.reading):
                    raise ReadingUnderway(READING_UNDERWAY.format(item_id=item_id))
                forgotten = forget_rows(transaction, item)
                release = Release(
                    id=uuid4().hex,
                    owner=owner,
                    item_id=item_id,
                    snapshots=forgotten.snapshots,
                    pictures=forgotten.pictures,
                )
                write_release(transaction, release)
            self.translator.end_runs(owner, forgotten.documents)
            # The item is deleted: files left by a failure here are released at the next sweep.
            try:
                self.release(release)
            except Exception:
                logger.exception(
                    "the files of item %s of %s, deleted for good, are released at the next sweep",
                    item_id,
                    owner,
                )
        self.pages.forget(owner, forgotten.documents)
        logger.info("item %s of %s is deleted for good", item_id, owner)

    def release(self, release: Release) -> None:
        # Called with the workers held still. A copy of an upload is taken away only while no
        # item of the same id is in the library again, whose reading it would be.
        self.store.release_files(release.snapshots, release.pictures)
        with self.store.write_transaction(release.owner) as transaction:
            if not Library(transaction).sought(release.item_id):
                self.store.upload(release.item_id).unlink(missing_ok=True)
            transaction.connection.execute(
                sqlalchemy.delete(release_table).where(release_table.c.id == release.id)
            )

    def release_left(self) -> None:
        # A failure or a stop left these files behind. One that fails again waits another round.
        with self.store.every_owner() as every_owner:
            left = releases_left(every_owner)
        for release_id, owner, item_id, snapshots, pictures in left:
            try:
                release = release_of(release_id, owner, item_id, snapshots, pictures)
                with self.quiesced():
                    self.release(release)
            except Exception:
                logger.exception(
                    "the files of item %s of %s are left for the next sweep",
                    item_id,
                    owner,
                )


class TrashSweeper:
    # Deletes for good, by itself, the items of every owner that have been in the trash longer
    # than TRASH_KEPT: once as the service starts, and then each interval, in a thread of its
    # own, so that no request waits for it. An item that is being read, or about which a question
    # is being answered, waits for a later round. Each round first releases the files that
    # deletions before it left. The deletion is made when it is needed, with the service's
    # workers as they are then.
    def __init__(
        self,
        store: LibraryStore,
        deletion: Callable[[], Deletion],
        clock: Callable[[], datetime],
        interval: timedelta,
    ) -> None:
        self.store = store
        self.deletion = deletion
        self.clock = clock
        self.interval = interval
        self.stopped = Event()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trash")
        # The rounds under way, none until they start.
        self.sweeping: Future[None] = Future()
        self.sweeping.set_result(None)

    def start(self) -> None:
        self.sweeping = self.pool.submit(self.sweep_until_stopped)
        self.sweeping.add_done_callback(self.record)

    def close(self) -> None:
        # The deletion under way ends; the next is not begun.
        self.stopped.set()
        futures.wait([self.sweeping], timeout=SWEEP_ENDING.total_seconds())
        self.pool.shutdown(wait=False, cancel_futures=True)

    def record(self, finished: Future[None]) -> None:
        error = None if finished.cancelled() else finished.exception()
        if error is not None:
            logger.error(
                "the trash is no longer emptied of what has been in it %s; infonium must be"
                " started again",
                TRASH_KEPT,
                exc_info=error,
            )

    def sweep_until_stopped(self) -> None:
        # A library file that another writer holds past the wait leaves the round's work for the
        # next.
        while not self.stopped.is_set():
            try:
                self.sweep()
            except sqlalchemy.exc.OperationalError as error:
                if not is_busy(error):
                    raise
                logger.warning("the library's file is busy, so the trash waits a round: %s", error)
            self.stopped.wait(self.interval.total_seconds())

    def sweep(self) -> list[str]:
        # The items whose time in the trash is over by the clock, deleted for good, each only if
        # it is in the trash still as it was moved there then; the ids of those deleted.
        deletion = self.deletion()
        deletion.release_left()
        now = self.clock()
        with self.store.every_owner() as every_owner:
            due: dict[str, list[TrashedItem]] = {}
            for trashed in every_trashed(every_owner):
                if trashed.trashed + TRASH_KEPT <= now:
                    due.setdefault(trashed.owner, []).append(trashed)
        deleted: list[str] = []
        for owner, items in due.items():
            deleted.extend(deletion.delete_due(owner, items, self.stopped))
        return deleted
