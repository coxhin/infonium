# Deleting an item for good: every row of the library that holds anything of it, in every table,
# and every file kept for it that nothing else names. The rows an item keeps are these, by the
# item's id or the ids of its documents, every revision's:
#
# - item: the item itself; document: each revision's document; revision: each revision's number;
#   media_type: each document's media type;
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
#   their blocks, their vectors and their words.
#
# Its files are the snapshots of its sources, a recording's sound among them, which are kept
# under their documents' names for them, the pictures of its documents' figures, and the copy
# of an upload that waits to be read; a snapshot or picture that another document names, of the
# same item's owner or another's, stays.
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta
from threading import Event

import sqlalchemy
from pydantic import BaseModel

from infonium.chat import Answering, ConversationBusy
from infonium.document import Document, Figure
from infonium.folder import item_placement_table
from infonium.framedpage import KeptPages
from infonium.highlight import highlight_table
from infonium.intake import Intake
from infonium.item_conversation import ITEM_BUSY, ItemConversation, item_turns
from infonium.library import (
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
    revision_table,
    seen_table,
)
from infonium.library_conversation import LIBRARY_BUSY, LibraryConversation, library_turns
from infonium.marks import (
    TRASH_KEPT,
    Marks,
    NotInTrash,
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
READING_UNDERWAY = "item {item_id} is being read: it is deleted for good once its reading has ended"

logger = logging.getLogger(__name__)

# The tables that hold rows of a document by its id, which go with it.
DOCUMENT_TABLES = (
    digest_table,
    media_type_table,
    translated_block_table,
    translation_table,
    given_name_table,
    awaited_names_table,
)
# The tables that hold rows of an item by its id, which go with it, but the item's own.
ITEM_TABLES = (seen_table, reading_mark_table, trash_table, item_placement_table)


class ReadingUnderway(Exception):
    # An item that is being read is not deleted for good until its reading has ended.
    pass


# Why an item is not deleted for good now: it is being read, a question about it or the library
# is being answered, or it is no longer in the trash or the library.
WAITING = (ReadingUnderway, ConversationBusy, NotInTrash, NotInLibrary)


class Forgotten(BaseModel):
    # What deleting an item for good took out of the library's tables: its documents, and the
    # names of the files kept for it, which go unless another document names them.
    documents: list[str]
    snapshots: set[str]
    pictures: set[str]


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
    # document in or out. Those are taken in the order the service takes them in elsewhere.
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

    def delete(self, owner: str, item_id: str) -> None:
        # Only an item in the trash is deleted for good; one that is being read, or about which
        # a question is being answered, is refused until that has ended.
        self.forget(owner, item_id)
        self.purge_words(owner)

    def delete_each(self, owner: str, item_ids: list[str]) -> list[str]:
        # Deletes each of the owner's items given for good, as delete does; one that is refused
        # stays as it is. The items deleted.
        deleted: list[str] = []
        for item_id in item_ids:
            try:
                self.forget(owner, item_id)
            except WAITING as waiting:
                logger.info("item %s is not deleted for good now: %s", item_id, waiting)
            else:
                deleted.append(item_id)
        if deleted:
            self.purge_words(owner)
        return deleted

    def purge_words(self, owner: str) -> None:
        with self.index.turn, self.store.write_transaction(owner) as transaction:
            purge_words(transaction)

    def forget(self, owner: str, item_id: str) -> None:
        with ExitStack() as held:
            held.enter_context(
                self.answering.claimed(ItemConversation(owner=owner, item_id=item_id), ITEM_BUSY)
            )
            held.enter_context(
                self.answering.claimed(LibraryConversation(owner=owner), LIBRARY_BUSY)
            )
            for turn in (self.poller.turn, self.intake.turn, self.translator.turn, self.index.turn):
                held.enter_context(turn)
            with self.store.write_transaction(owner) as transaction:
                Marks(transaction).held_in_trash(item_id)
                item = Library(transaction).item(item_id)
                if is_underway(item.reading):
                    raise ReadingUnderway(READING_UNDERWAY.format(item_id=item_id))
                forgotten = forget_rows(transaction, item)
            self.translator.end_runs(owner, forgotten.documents)
            self.store.release_files(forgotten.snapshots, forgotten.pictures)
            self.store.upload(item_id).unlink(missing_ok=True)
        self.pages.forget(owner, forgotten.documents)
        logger.info("item %s of %s is deleted for good", item_id, owner)


class TrashSweeper:
    # Deletes for good, by itself, the items of every owner that have been in the trash longer
    # than TRASH_KEPT: once as the service starts, and then each interval, in a thread of its
    # own, so that no request waits for it. An item that is being read, or about which a question
    # is being answered, waits for a later round. The deletion is made when it is needed, with
    # the service's workers as they are then.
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

    def start(self) -> None:
        self.pool.submit(self.sweep_until_stopped).add_done_callback(self.record)

    def close(self) -> None:
        self.stopped.set()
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
        # The items whose time in the trash is over by the clock, deleted for good; the ids of
        # those deleted.
        now = self.clock()
        with self.store.every_owner() as every_owner:
            due: dict[str, list[str]] = {}
            for trashed in every_trashed(every_owner):
                if trashed.trashed + TRASH_KEPT <= now:
                    due.setdefault(trashed.owner, []).append(trashed.item_id)
        deleted: list[str] = []
        for owner, item_ids in due.items():
            if self.stopped.is_set():
                break
            deleted.extend(self.deletion().delete_each(owner, item_ids))
        return deleted
