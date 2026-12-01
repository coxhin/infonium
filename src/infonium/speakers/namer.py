import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from threading import Event, Lock

import sqlalchemy

from infonium.announcement import Announcement
from infonium.document import Naming
from infonium.language_model import MODEL_FAILURES, LanguageModel, Message, Replied, Side
from infonium.library import (
    Item,
    Library,
    LibraryStore,
    OwnerTransaction,
    document_table,
    metadata,
    replacing_insert,
)
from infonium.model_connection import Ending
from infonium.reasons import failure_reason
from infonium.speakers.carrying import carried_speakers
from infonium.speakers.names import (
    INSTRUCTIONS,
    VoiceNames,
    may_be_named,
    naming_material,
    recognised,
    recognised_speakers,
)
from infonium.speakers.spoken import utterances_of

AWAITED_NAMES_FORMAT = 1
NAMED = "document %s: %d names are recognised of its %d speakers"
UNNAMED = "the speakers of document %s are left without names: %s"

# The documents whose speakers wait to be named, each with what is told of its recording, which a
# model names them from. A row goes when the naming has ended, whatever came of it; one that the
# service's stopping cut off begins again when the service starts again.
awaited_names_table = sqlalchemy.Table(
    "awaited_names",
    metadata,
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id),
        primary_key=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)

logger = logging.getLogger(__name__)


class AwaitedNames:
    # The owner's documents whose speakers wait to be named.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner

    def keep(self, document_id: str, announcement: Announcement) -> None:
        self.connection.execute(
            replacing_insert(
                awaited_names_table,
                {
                    awaited_names_table.c.document_id: document_id,
                    awaited_names_table.c.owner: self.owner,
                    awaited_names_table.c.format: AWAITED_NAMES_FORMAT,
                    awaited_names_table.c.body: announcement.model_dump_json(),
                },
            )
        )

    def announcements(self) -> dict[str, Announcement]:
        rows = self.connection.execute(
            sqlalchemy.select(awaited_names_table.c.document_id, awaited_names_table.c.body).where(
                awaited_names_table.c.owner == self.owner
            )
        )
        return {document_id: Announcement.model_validate_json(body) for document_id, body in rows}

    def holds(self, document_id: str) -> bool:
        waiting = sqlalchemy.exists().where(
            awaited_names_table.c.owner == self.owner,
            awaited_names_table.c.document_id == document_id,
        )
        return bool(self.connection.execute(sqlalchemy.select(waiting)).scalar_one())

    def drop(self, document_id: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(awaited_names_table).where(
                awaited_names_table.c.owner == self.owner,
                awaited_names_table.c.document_id == document_id,
            )
        )


def carry_names(library: Library, item: Item, document_id: str) -> None:
    # The names the reader gave the speakers of the item's recording when it was read before, as
    # far back as they last gave any, go to the same speakers of the document it is read into now.
    for earlier in library.earlier_speakers(item, document_id):
        if any(speaker.naming is Naming.GIVEN for speaker in earlier.speakers.values()):
            document = library.owned_document(document_id)
            before = library.owned_document(earlier.document)
            library.keep_speakers(document_id, carried_speakers(before, document))
            return


class Namer:
    # Names the speakers of recordings once their documents are kept, one recording after another
    # and off the thread that read it: a recording is read and shown whatever becomes of the
    # names. A failure is told to the log, and leaves the speakers numbered until the recording
    # is read again. The model is made when a recording is named.
    def __init__(self, store: LibraryStore, model: Callable[[], LanguageModel]) -> None:
        self.store = store
        self.model = model
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="namer")
        # Set when the service stops, which ends the reply under way. Beginning a naming and
        # stopping are done by one thread at a time.
        self.closing = Event()
        self.ending = Ending()
        self.turn = Lock()

    def awaited(
        self, transaction: OwnerTransaction, item: Item, document_id: str, told: Announcement
    ) -> list[Announcement]:
        # A recording was read into a document, in the transaction that keeps it: the names the
        # reader gave its speakers before are theirs again, and where others of them are to be
        # named, that is awaited from now on, and is to begin once the transaction has ended.
        library = Library(transaction)
        carry_names(library, item, document_id)
        if not may_be_named(library.owned_document(document_id)):
            return []
        AwaitedNames(transaction).keep(document_id, told)
        return [told]

    def begin(self, owner: str, document_id: str, told: Announcement) -> None:
        # Once the service is stopping none begins: one that is awaited does when it starts again.
        with self.turn:
            if self.closing.is_set():
                return
            naming = self.pool.submit(self.name, owner, document_id, told)
        naming.add_done_callback(partial(self.settle, owner, document_id))

    def name(self, owner: str, document_id: str, told: Announcement) -> None:
        with self.store.library(owner) as library:
            document = library.owned_document(document_id)
        if not may_be_named(document):
            return
        utterances = utterances_of(document)
        self.ending = Ending()
        if self.closing.is_set():
            self.ending.end()
        replies = self.model().replying(
            INSTRUCTIONS,
            [Message(side=Side.ASKER, text=naming_material(utterances, told).model_dump_json())],
            VoiceNames,
            [],
            self.ending,
        )
        voices = next(event.completion.output for event in replies if isinstance(event, Replied))
        names = recognised(utterances, told, voices)
        # A speaker whom the reader named meanwhile keeps that name. The names are there when they
        # are no longer awaited, and not before.
        with self.store.write_transaction(owner) as transaction:
            library = Library(transaction)
            speakers = recognised_speakers(library.owned_document(document_id), names)
            library.keep_speakers(document_id, speakers)
            AwaitedNames(transaction).drop(document_id)
        logger.info(NAMED, document_id, len(names), len(speakers))

    def settle(self, owner: str, document_id: str, naming: Future[None]) -> None:
        # A naming that the service's stopping cut off is still awaited.
        if naming.cancelled() or self.closing.is_set():
            return
        failure = naming.exception()
        if failure is not None:
            fault = None if isinstance(failure, MODEL_FAILURES) else failure
            logger.warning(UNNAMED, document_id, failure_reason(failure), exc_info=fault)
        with self.store.transaction(owner) as transaction:
            AwaitedNames(transaction).drop(document_id)

    def resume(self) -> None:
        for owner in self.store.owners():
            with self.store.transaction(owner) as transaction:
                awaited = AwaitedNames(transaction).announcements()
            for document_id, told in awaited.items():
                self.begin(owner, document_id, told)

    def close(self) -> None:
        with self.turn:
            self.closing.set()
            self.ending.end()
            self.pool.shutdown(wait=False, cancel_futures=True)
