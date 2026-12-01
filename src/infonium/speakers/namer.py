import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from threading import Event, Lock
from uuid import uuid4

import sqlalchemy
from pydantic import BaseModel

from infonium.announcement import Announcement
from infonium.language_model import MODEL_FAILURES, LanguageModel, Message, Replied, Side
from infonium.library import (
    Library,
    LibraryStore,
    OwnerTransaction,
    document_table,
    field_path,
    metadata,
    replacing_insert,
)
from infonium.model_connection import Ending
from infonium.reasons import failure_reason
from infonium.speakers.given import GivenNames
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

# The namings that are awaited, the last of each document. A row goes when its naming has ended,
# whatever came of it; one that the service's stopping cut off begins again when the service
# starts again.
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


class AwaitedNaming(BaseModel):
    # The naming of a document's speakers, with what is told of the recording, which a model names
    # them from. Its id tells it from another of the same document.
    id: str
    document: str
    told: Announcement


naming_id = sqlalchemy.func.json_extract(
    awaited_names_table.c.body, field_path((AwaitedNaming, "id"))
)


class AwaitedNames:
    # The owner's documents whose speakers wait to be named.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner

    def keep(self, awaited: AwaitedNaming) -> None:
        self.connection.execute(
            replacing_insert(
                awaited_names_table,
                {
                    awaited_names_table.c.document_id: awaited.document,
                    awaited_names_table.c.owner: self.owner,
                    awaited_names_table.c.format: AWAITED_NAMES_FORMAT,
                    awaited_names_table.c.body: awaited.model_dump_json(),
                },
            )
        )

    def every(self) -> list[AwaitedNaming]:
        rows = self.connection.execute(
            sqlalchemy.select(awaited_names_table.c.body).where(
                awaited_names_table.c.owner == self.owner
            )
        ).scalars()
        return [AwaitedNaming.model_validate_json(body) for body in rows]

    def holds(self, document_id: str) -> bool:
        waiting = sqlalchemy.exists().where(
            awaited_names_table.c.owner == self.owner,
            awaited_names_table.c.document_id == document_id,
        )
        return bool(self.connection.execute(sqlalchemy.select(waiting)).scalar_one())

    def drop(self, awaited: AwaitedNaming) -> None:
        # Where another naming of the document came to be awaited meanwhile, that one stays.
        self.connection.execute(
            sqlalchemy.delete(awaited_names_table).where(
                awaited_names_table.c.owner == self.owner,
                awaited_names_table.c.document_id == awaited.document,
                naming_id == awaited.id,
            )
        )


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
        self, transaction: OwnerTransaction, item_id: str, document_id: str, told: Announcement
    ) -> list[AwaitedNaming]:
        # A recording was read into a document, in the transaction that keeps it: the names the
        # reader gave its speakers before are theirs again, and where others of them are to be
        # named, that is awaited from now on, and is to begin once the transaction has ended.
        GivenNames(transaction).carry(item_id, document_id)
        if not may_be_named(Library(transaction).owned_document(document_id)):
            return []
        naming = AwaitedNaming(id=uuid4().hex, document=document_id, told=told)
        AwaitedNames(transaction).keep(naming)
        return [naming]

    def begin(self, owner: str, awaited: AwaitedNaming) -> None:
        # Once the service is stopping none begins: one that is awaited does when it starts again.
        with self.turn:
            if self.closing.is_set():
                return
            naming = self.pool.submit(self.name, owner, awaited)
        naming.add_done_callback(partial(self.settle, owner, awaited))

    def name(self, owner: str, awaited: AwaitedNaming) -> None:
        with self.store.library(owner) as library:
            document = library.owned_document(awaited.document)
        if not may_be_named(document):
            return
        utterances = utterances_of(document)
        self.ending = Ending()
        if self.closing.is_set():
            self.ending.end()
        material = naming_material(utterances, awaited.told)
        replies = self.model().replying(
            INSTRUCTIONS,
            [Message(side=Side.ASKER, text=material.model_dump_json())],
            VoiceNames,
            [],
            self.ending,
        )
        voices = next(event.completion.output for event in replies if isinstance(event, Replied))
        names = recognised(utterances, awaited.told, voices)
        # A speaker whom the reader named meanwhile keeps that name. The names are there when they
        # are no longer awaited, and not before.
        with self.store.write_transaction(owner) as transaction:
            library = Library(transaction)
            speakers = recognised_speakers(library.owned_document(document.id), names)
            library.keep_speakers(document.id, speakers)
            AwaitedNames(transaction).drop(awaited)
        logger.info(NAMED, document.id, len(names), len(speakers))

    def settle(self, owner: str, awaited: AwaitedNaming, naming: Future[None]) -> None:
        # A naming that the service's stopping cut off is still awaited.
        if naming.cancelled() or self.closing.is_set():
            return
        failure = naming.exception()
        if failure is not None:
            fault = None if isinstance(failure, MODEL_FAILURES) else failure
            logger.warning(UNNAMED, awaited.document, failure_reason(failure), exc_info=fault)
        with self.store.transaction(owner) as transaction:
            AwaitedNames(transaction).drop(awaited)

    def resume(self) -> None:
        for owner in self.store.owners():
            with self.store.transaction(owner) as transaction:
                awaited = AwaitedNames(transaction).every()
            for naming in awaited:
                self.begin(owner, naming)

    def close(self) -> None:
        with self.turn:
            self.closing.set()
            self.ending.end()
            self.pool.shutdown(wait=False, cancel_futures=True)
