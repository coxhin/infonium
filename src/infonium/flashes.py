# The flashes of items: each item's digest in the 快讯 style, kept as every digest is, which the
# reading space's lists show under the items' titles. A flash that a reader asks for in a list,
# and one that 自动写快讯 asks for as a subscription's item is read in, waits in a queue kept in
# the library, and is written in the background, one at a time for each model, at the model's
# pace and after the requests that readers wait for. The queue goes on after the service starts
# again; one owner's flashes are never another's to see or ask for, and owners waiting for the
# same model take turns.
import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from http import HTTPStatus
from threading import Condition, Event, Thread
from typing import Annotated, Literal

import openai
import sqlalchemy
from pydantic import BaseModel, Field, TypeAdapter

from infonium.digest import (
    Digest,
    DraftDigest,
    RecipeChoice,
    digest_instructions,
    grounded_sections,
)
from infonium.digest_windows import digest_for_blocks
from infonium.document import Document, Tagged
from infonium.language_model import (
    MODEL_FAILURES,
    LanguageModel,
    Message,
    Replied,
    Side,
    StructuredCompletion,
    UnreachableModel,
    UnstructuredCompletion,
)
from infonium.languages import reading_language
from infonium.library import (
    Item,
    Library,
    LibraryStore,
    NotInLibrary,
    OwnerTransaction,
    Read,
    ReadingKind,
    Subscribed,
    digest_table,
    field_path,
    is_busy,
    item_table,
    kept_document_id,
    metadata,
    reading_kind,
    replacing_insert,
)
from infonium.marks import Marks, trash_table
from infonium.model_connection import Ending
from infonium.preferences import Defaults, Preferences, PreferenceShelf, applied
from infonium.reasons import failure_reason, kept_reason
from infonium.recipe import DigestStyle

ASKED_FLASH_FORMAT = 1
FLASH_STYLE = RecipeChoice(style=DigestStyle.FLASH)
# How long the queue waits after a failed attempt of a flash's model before it asks again,
# where a wait may mend the failure: the model busy, its endpoint failing or out of reach. A
# flash is asked of its model once more than there are pauses, three times in all, and then
# fails. A reply that could not be used is asked again at once; a request the endpoint refused
# is not asked again.
ATTEMPT_PAUSES_SECONDS = (5.0, 15.0)
# How long a writer waits before it tries the library again: where the library's file was busy
# past the wait, as the poller and the indexer wait a round; and where a fault of infonium's own
# left a flash waiting, so that a fault that lasts is met once a minute, never without end.
FILE_BUSY_PAUSE_SECONDS = 5.0
FAULT_PAUSE_SECONDS = 60.0
# What an endpoint answers while it is too busy to take a request: asked too often, out of
# capacity for a while, or overloaded, as some endpoints say by a status of their own.
OVERLOADED = 529
BUSY_STATUSES = frozenset(
    {HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.SERVICE_UNAVAILABLE, OVERLOADED}
)
WRITER_NAME = "flash-writer-{model}"
ASKED_AGAIN = "the flash of item %s is asked of %s again after attempt %d: %s"
WRITTEN = "the flash of item %s is written by %s"
NOT_WRITTEN = "the flash of item %s was not written by %s: %s"
LET_GO = "the flash of item %s is not written: the item holds no document, or a flash already"
GONE = "the flash of item %s is not kept: the document is gone or the item is in the trash"
NO_STATEMENTS = "the model wrote a flash of no statements"
FAULT = "the flash of item %s was not written by %s, for a fault of infonium's own"
UNFAILED = "the flash of item %s could not be kept as failed: it waits till infonium starts again"
FILE_BUSY = "the library's file is busy, so the flashes of %s wait: %s"
QUEUE_UNREAD = "the flashes that wait for %s could not be read"
UNWOKEN = "the models that flashes wait for could not be read"

logger = logging.getLogger(__name__)

# The flashes that were asked for and are not written: those that wait in the queue, and those
# whose writing failed, with why, until they are asked for again. Each item has one at most. A
# row is gone once the item's flash is written, here or in the column beside the reader, and
# goes with its item.
asked_flash_table = sqlalchemy.Table(
    "asked_flash",
    metadata,
    sqlalchemy.Column(
        "item_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(item_table.c.id, ondelete="CASCADE"),
        primary_key=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    # The model the flash is asked of, by which the queue it waits in is told.
    sqlalchemy.Column("model", sqlalchemy.String, nullable=False),
    # Its place among its owner's: they are written in the order they were asked for, those
    # asked for at once in the order named.
    sqlalchemy.Column("place", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)


class FlashKind(StrEnum):
    UNWRITTEN = "unwritten"
    QUEUED = "queued"
    WRITING = "writing"
    WRITTEN = "written"
    FAILED = "failed"


class FlashCause(StrEnum):
    # Why a flash was not written, for a reader to say in its own words: the model was busy at
    # every attempt; its endpoint could not be reached; the endpoint refused the request; the
    # model's replies could not be used; or something else failed, which the reason says.
    BUSY = "busy"
    UNREACHABLE = "unreachable"
    REFUSED = "refused"
    UNUSABLE = "unusable"
    FAILED = "failed"


# A flash asked for, as the library keeps it until it is written: waiting its turn, to be
# written in the reading language its owner read in when it was asked for; or failed, with why,
# as the reader of its owner is told.
class QueuedAsk(Tagged):
    kind: Literal[FlashKind.QUEUED] = FlashKind.QUEUED
    language: str


class FailedAsk(Tagged):
    kind: Literal[FlashKind.FAILED] = FlashKind.FAILED
    cause: FlashCause
    reason: str


AskedFlash = Annotated[QueuedAsk | FailedAsk, Field(discriminator="kind")]
ASKED_FLASH: TypeAdapter[AskedFlash] = TypeAdapter(AskedFlash)

asked_kind = sqlalchemy.func.json_extract(asked_flash_table.c.body, field_path((QueuedAsk, "kind")))


# How an item's flash stands, as a list shows it: not written; waiting in the queue; being
# written; written, with its statements in order; or failed, with why.
class FlashUnwritten(Tagged):
    kind: Literal[FlashKind.UNWRITTEN] = FlashKind.UNWRITTEN


class FlashQueued(Tagged):
    kind: Literal[FlashKind.QUEUED] = FlashKind.QUEUED


class FlashWriting(Tagged):
    kind: Literal[FlashKind.WRITING] = FlashKind.WRITING


class FlashWritten(Tagged):
    # The flash's statements as it was written, the marks of the words a reader skimming it
    # most needs among them; their citations are the digest's, in the column beside the reader.
    kind: Literal[FlashKind.WRITTEN] = FlashKind.WRITTEN
    statements: list[str]


class FlashFailed(Tagged):
    kind: Literal[FlashKind.FAILED] = FlashKind.FAILED
    cause: FlashCause
    reason: str


FlashState = Annotated[
    FlashUnwritten | FlashQueued | FlashWriting | FlashWritten | FlashFailed,
    Field(discriminator="kind"),
]


class ItemFlash(BaseModel):
    # An item read in, by its id, and how its flash stands.
    item: str
    flash: FlashState


# What making a model raises where infonium lacks what it needs to reach the model's endpoint:
# GLM's key, for one of GLM's models; for any other, the key that a client of the openai package
# looks for.
UNREACHABLE_MODEL = (UnreachableModel, openai.OpenAIError)


class UnmadeModel(Exception):
    # The model a flash is asked of could not be made, as infonium lacks what it needs to reach
    # its endpoint, for the reason given.
    def __init__(self, failure: Exception) -> None:
        super().__init__(str(failure))
        self.failure = failure


class FlashJob(BaseModel):
    # A flash taken from the queue to be written: whose, of which item, by which model, and in
    # which reading language.
    owner: str
    item: str
    model: str
    language: str


def statements_of(digest: Digest) -> list[str]:
    return [statement.text for section in digest.sections for statement in section.statements]


def cause_of(failure: BaseException) -> FlashCause:
    match failure:
        case openai.APIStatusError(status_code=status) if status in BUSY_STATUSES:
            return FlashCause.BUSY
        case openai.APIStatusError(status_code=status) if status < HTTPStatus.INTERNAL_SERVER_ERROR:
            return FlashCause.REFUSED
        case openai.APIStatusError():
            return FlashCause.FAILED
        case openai.APIConnectionError():
            return FlashCause.UNREACHABLE
        case _ if isinstance(failure, MODEL_FAILURES):
            return FlashCause.UNUSABLE
        case _:
            return FlashCause.FAILED


def is_worth_asking_again(failure: BaseException) -> bool:
    # A request the endpoint refused is refused again.
    return cause_of(failure) is not FlashCause.REFUSED


def pauses_before_asking_again(failure: BaseException) -> bool:
    # The model's busyness and an endpoint that fails or cannot be reached may pass in a while;
    # a reply that could not be used is asked again at once.
    return cause_of(failure) in {FlashCause.BUSY, FlashCause.FAILED, FlashCause.UNREACHABLE}


class AskedFlashes:
    # The owner's flashes asked for and not written, read and written in one transaction.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner

    def keep(self, item_id: str, model: str, place: int, flash: AskedFlash) -> None:
        self.connection.execute(
            replacing_insert(
                asked_flash_table,
                {
                    asked_flash_table.c.item_id: item_id,
                    asked_flash_table.c.owner: self.owner,
                    asked_flash_table.c.model: model,
                    asked_flash_table.c.place: place,
                    asked_flash_table.c.format: ASKED_FLASH_FORMAT,
                    asked_flash_table.c.body: flash.model_dump_json(),
                },
            )
        )

    def last_place(self) -> int:
        # The place of the flash asked for last; 0 where none is kept.
        last = self.connection.execute(
            sqlalchemy.select(sqlalchemy.func.max(asked_flash_table.c.place)).where(
                asked_flash_table.c.owner == self.owner
            )
        ).scalar_one_or_none()
        return last or 0

    def asked(self, item_id: str) -> AskedFlash | None:
        body = self.connection.execute(
            sqlalchemy.select(asked_flash_table.c.body).where(
                asked_flash_table.c.owner == self.owner, asked_flash_table.c.item_id == item_id
            )
        ).scalar_one_or_none()
        return None if body is None else ASKED_FLASH.validate_json(body)

    def drop(self, item_id: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(asked_flash_table).where(
                asked_flash_table.c.owner == self.owner, asked_flash_table.c.item_id == item_id
            )
        )

    def fail(self, item_id: str, flash: FailedAsk) -> None:
        # A flash failed while it waited in the queue; one asked for anew or written meanwhile
        # stays as it is.
        self.connection.execute(
            sqlalchemy.update(asked_flash_table)
            .where(
                asked_flash_table.c.owner == self.owner,
                asked_flash_table.c.item_id == item_id,
                asked_kind == FlashKind.QUEUED,
            )
            .values(body=flash.model_dump_json())
        )


def held_flash(transaction: OwnerTransaction, item_id: str) -> Read | None:
    # The reading of an item of the owner's that holds a document without a flash; none of any
    # other item.
    library = Library(transaction)
    found = library.sought(item_id)
    if (
        not found
        or not isinstance(found[0].reading, Read)
        or Marks(transaction).is_trashed(item_id)
    ):
        return None
    reading = found[0].reading
    written = transaction.connection.execute(
        sqlalchemy.select(
            sqlalchemy.exists().where(
                digest_table.c.owner == transaction.owner,
                digest_table.c.document_id == reading.document,
                digest_table.c.style == DigestStyle.FLASH,
            )
        )
    ).scalar_one()
    return None if written else reading


def held_document(transaction: OwnerTransaction, item_id: str) -> tuple[Read, Document] | None:
    # The reading of an item of the owner's that holds a document without a flash, with that
    # document; none of any other item, or of one whose document is gone.
    reading = held_flash(transaction, item_id)
    if reading is None:
        return None
    try:
        return reading, Library(transaction).owned_document(reading.document)
    except NotInLibrary:
        return None


def holds(transaction: OwnerTransaction, item_id: str) -> str | None:
    # The document an item of the owner's holds; none where it holds none, or is gone.
    found = Library(transaction).sought(item_id)
    if found and isinstance(found[0].reading, Read) and not Marks(transaction).is_trashed(item_id):
        return found[0].reading.document
    return None


def kept_flash(transaction: OwnerTransaction, item_id: str, digest: Digest) -> bool:
    # A flash written of an item's document is kept for that document, while the library holds
    # it; whether it was. The flash asked for is let go where the item holds that document
    # still, or none: an item read again meanwhile waits on in the queue, in the place it was
    # asked for in, for the flash of the document it holds now.
    if Marks(transaction).is_trashed(item_id):
        return False
    library = Library(transaction)
    try:
        library.owned_document(digest.document_id)
    except NotInLibrary:
        kept = False
    else:
        library.keep_digest(digest)
        kept = True
    if holds(transaction, item_id) in {None, digest.document_id}:
        AskedFlashes(transaction).drop(item_id)
    return kept


def flash_written(transaction: OwnerTransaction, document: Document) -> None:
    # The flash of a document was written for a reader, in the column beside the reader: where
    # its item holds that document still, the item's flash asked for before, waiting or failed,
    # is written now.
    if holds(transaction, document.item_id) == document.id:
        AskedFlashes(transaction).drop(document.item_id)


def drafted_statements(draft: DraftDigest) -> bool:
    # Whether a model's draft says anything: a flash of no statement is no flash.
    return any(
        statement.text.strip() for section in draft.sections for statement in section.statements
    )


class FlashQueue:
    # Writes the flashes asked for, in the background. Each model has its own writer, which
    # writes one flash at a time; the owners whose flashes wait for it take turns, one flash
    # each, and an owner's own wait in the order they were asked for. A flash asked of a model of
    # GLM's endpoint takes the turns of the endpoint's pace that no reader's request waits for
    # (models made by the provider given). A flash whose model fails is asked again as far as
    # its attempts go, then kept as failed, and the queue goes on. Stopping the service ends the
    # flash being written, which waits in the queue again, and is written once the service starts
    # again; so does every flash that waited.
    #
    # A writer goes on whatever it meets. While the library's file is busy past the wait, the
    # flash it writes waits on, its model's answer or failure kept once the file is free, and the
    # writer looks again after a pause. A fault of infonium's own fails the flash it met, which
    # the log tells of; a flash that cannot be kept as failed either waits untouched till the
    # service starts again, or till it is asked for anew once it no longer waits, so that its
    # model is not asked of it without end. A writer that ended is replaced the next time flashes
    # come to wait.
    def __init__(
        self,
        store: LibraryStore,
        models: Callable[[str], LanguageModel],
        defaults: Callable[[], Defaults],
    ) -> None:
        self.store = store
        self.models = models
        self.defaults = defaults
        # Held while the writers, the flashes being written and the queue's end are read or
        # changed; a writer waits on it for a flash to write.
        self.turn = Condition()
        self.closing = Event()
        self.writers: dict[str, Thread] = {}
        # The endings of the flashes being written, by model.
        self.endings: dict[str, Ending] = {}
        # The flashes being written now, by their owners and items: by a writer of the queue,
        # or for a reader who asked for the item's 快讯 in the column beside the reader.
        self.writing: set[tuple[str, str]] = set()
        # The flashes that could be neither written nor kept as failed, by their owners and
        # items, which no writer takes again till the service starts again, or till ask asks for
        # the item's flash anew.
        self.stalled: set[tuple[str, str]] = set()

    def preferences(self, transaction: OwnerTransaction) -> Preferences:
        return applied(PreferenceShelf(transaction).chosen(), self.defaults())

    def ask(self, transaction: OwnerTransaction, item_ids: Sequence[str]) -> bool:
        # The flash of each item named that holds a document without one, and that is neither
        # waiting nor being written, waits in the queue from now on: to be written by the model
        # the owner's digests are written by, in the owner's reading language. One that failed is
        # asked for again. Whether any came to wait, in which case the caller wakes the queue
        # once the transaction has ended, as ask_for does.
        preferences = self.preferences(transaction)
        asked = AskedFlashes(transaction)
        with self.turn:
            writing = {item for owner, item in self.writing if owner == transaction.owner}
        place = asked.last_place()
        queued = False
        for item_id in dict.fromkeys(item_ids):
            if item_id in writing or isinstance(asked.asked(item_id), QueuedAsk):
                continue
            if held_flash(transaction, item_id) is None:
                continue
            place += 1
            asked.keep(
                item_id,
                preferences.answering_model,
                place,
                QueuedAsk(language=preferences.reading_language),
            )
            # A flash that stalled before, and has since been written or let go, is written
            # again once it is asked for anew.
            with self.turn:
                self.stalled.discard((transaction.owner, item_id))
            queued = True
        return queued

    def ask_for(self, owner: str, item_ids: Sequence[str]) -> list[ItemFlash]:
        # The flashes of the owner's items named asked for, as ask does, in a transaction of
        # their own, and written from then on; how each stands then.
        with self.store.write_transaction(owner) as transaction:
            queued = self.ask(transaction, item_ids)
            states = self.states(transaction, item_ids)
        if queued:
            self.wake()
        return states

    def read_in(self, transaction: OwnerTransaction, item: Item) -> bool:
        # An item was read in, in the transaction that keeps it: where a subscription brought it
        # and its owner has 自动写快讯 on, its flash waits in the queue from now on, to be written
        # once the transaction has ended and the caller wakes the queue. Whether it came to wait.
        if not isinstance(item.origin, Subscribed):
            return False
        if not self.preferences(transaction).auto_flash:
            return False
        return self.ask(transaction, [item.id])

    def states(self, transaction: OwnerTransaction, item_ids: Sequence[str]) -> list[ItemFlash]:
        # How the flash of each item named stands, in the order named, of those of the owner's
        # items that are read in. A flash written stands so whatever is asked of it meanwhile.
        rows = transaction.connection.execute(
            sqlalchemy.select(
                item_table.c.id,
                reading_kind,
                digest_table.c.body,
                asked_flash_table.c.body,
                trash_table.c.item_id,
            )
            .select_from(item_table)
            .outerjoin(
                digest_table,
                (digest_table.c.owner == transaction.owner)
                & (digest_table.c.document_id == kept_document_id)
                & (digest_table.c.style == DigestStyle.FLASH),
            )
            .outerjoin(
                asked_flash_table,
                (asked_flash_table.c.owner == transaction.owner)
                & (asked_flash_table.c.item_id == item_table.c.id),
            )
            .outerjoin(
                trash_table,
                (trash_table.c.owner == transaction.owner)
                & (trash_table.c.item_id == item_table.c.id),
            )
            .where(item_table.c.owner == transaction.owner, item_table.c.id.in_(item_ids))
        ).all()
        with self.turn:
            writing = {item for owner, item in self.writing if owner == transaction.owner}
        found = {row[0]: row for row in rows}
        states: list[ItemFlash] = []
        for item_id in dict.fromkeys(item_ids):
            row = found.get(item_id)
            if row is None or row[1] != ReadingKind.READ:
                continue
            _, _, digest, asked, trashed = row
            flash: FlashState
            if digest is not None:
                flash = FlashWritten(statements=statements_of(Digest.model_validate_json(digest)))
            elif trashed is not None:
                continue
            elif item_id in writing:
                flash = FlashWriting()
            elif asked is not None:
                match ASKED_FLASH.validate_json(asked):
                    case QueuedAsk():
                        flash = FlashQueued()
                    case FailedAsk(cause=cause, reason=reason):
                        flash = FlashFailed(cause=cause, reason=reason)
            else:
                flash = FlashUnwritten()
            states.append(ItemFlash(item=item_id, flash=flash))
        return states

    @contextmanager
    def written_for_reader(self, owner: str, item_id: str) -> Iterator[None]:
        # A reader asked for the item's 快讯 in the column beside the reader: while it is
        # written, the lists say so, and no writer of the queue takes the item's flash.
        with self.turn:
            self.writing.add((owner, item_id))
        try:
            yield
        finally:
            with self.turn:
                self.writing.discard((owner, item_id))
                self.turn.notify_all()

    def wake(self) -> None:
        # Each model that flashes wait for has a writer, which looks for one to write: a writer
        # that ended is replaced. Where the models cannot be read, the writers that there are
        # look again, and a model that has none gets one the next time.
        try:
            with self.store.every_owner() as across:
                models = across.rows(
                    sqlalchemy.select(asked_flash_table.c.model)
                    .where(asked_kind == FlashKind.QUEUED)
                    .distinct()
                )
        except Exception as fault:
            if file_busy(fault):
                logger.warning(FILE_BUSY, "every model", fault)
            else:
                logger.error(UNWOKEN, exc_info=fault)
            models = []
        with self.turn:
            if self.closing.is_set():
                return
            for (model,) in models:
                writer = self.writers.get(model)
                if writer is None or not writer.is_alive():
                    writer = Thread(
                        target=self.serve,
                        args=(model,),
                        name=WRITER_NAME.format(model=model),
                        daemon=True,
                    )
                    self.writers[model] = writer
                    writer.start()
            self.turn.notify_all()

    def resume(self) -> None:
        # What waited in the queue when the service last stopped is written now.
        self.wake()

    def close(self) -> None:
        with self.turn:
            self.closing.set()
            for ending in self.endings.values():
                ending.end()
            self.turn.notify_all()

    def waited_for_file(self, fault: Exception, model: str) -> bool:
        # Where the fault a writer met is the library's file busy past the wait, the writer waits
        # a while, as the flash it met waits on, and says it did; for any other fault it says at
        # once that it did not.
        if not file_busy(fault):
            return False
        logger.warning(FILE_BUSY, model, fault)
        self.closing.wait(FILE_BUSY_PAUSE_SECONDS)
        return True

    def next_job(self, model: str, after: str | None) -> FlashJob | None:
        # The flash a writer of the model writes next: of the owner after the one it wrote for
        # last, in the order of their ids, among those whose flashes wait for it, the one asked
        # for first. A flash being written for a reader waits till that writing ends; one that
        # stalled waits till the service starts again.
        with self.store.every_owner() as across:
            rows = across.rows(
                sqlalchemy.select(
                    asked_flash_table.c.owner,
                    asked_flash_table.c.item_id,
                    asked_flash_table.c.body,
                )
                .where(
                    asked_flash_table.c.model == model,
                    asked_kind == FlashKind.QUEUED,
                    ~sqlalchemy.exists().where(
                        trash_table.c.owner == asked_flash_table.c.owner,
                        trash_table.c.item_id == asked_flash_table.c.item_id,
                    ),
                )
                .order_by(asked_flash_table.c.place)
            )
        firsts: dict[str, tuple[str, str]] = {}
        for owner, item_id, body in rows:
            held = (owner, item_id)
            if owner not in firsts and held not in self.writing and held not in self.stalled:
                firsts[owner] = (item_id, body)
        if not firsts:
            return None
        owners = sorted(firsts)
        owner = next((each for each in owners if after is not None and each > after), owners[0])
        item_id, body = firsts[owner]
        language = QueuedAsk.model_validate_json(body).language
        return FlashJob(owner=owner, item=item_id, model=model, language=language)

    def taken(self, model: str, served: str | None) -> tuple[FlashJob, Ending] | None:
        # The next flash for a writer of the model to write, once one waits, with what ends its
        # writing; none once the service stops. Where the queue cannot be read, the writer
        # looks again after a pause.
        while not self.closing.is_set():
            try:
                with self.turn:
                    while not self.closing.is_set():
                        job = self.next_job(model, served)
                        if job is not None:
                            self.writing.add((job.owner, job.item))
                            ending = Ending()
                            self.endings[model] = ending
                            return job, ending
                        self.turn.wait()
            except Exception as fault:
                if not self.waited_for_file(fault, model):
                    logger.error(QUEUE_UNREAD, model, exc_info=fault)
                    self.closing.wait(FAULT_PAUSE_SECONDS)
        return None

    def serve(self, model: str) -> None:
        # The writer of a model: writes the flashes that wait for it until the service stops.
        # A fault of infonium's own fails the flash it met, but one the service's stopping
        # caused, which leaves the flash waiting.
        served: str | None = None
        while (taken := self.taken(model, served)) is not None:
            job, ending = taken
            served = job.owner
            try:
                self.write(job, ending)
            except Exception as fault:
                if not self.closing.is_set() and not self.waited_for_file(fault, model):
                    logger.error(FAULT, job.item, job.model, exc_info=fault)
                    self.failed(job, fault, FlashCause.FAILED)
            finally:
                with self.turn:
                    self.writing.discard((job.owner, job.item))

    def write(self, job: FlashJob, ending: Ending) -> None:
        # A flash of an item that holds no document any more, or a flash already, is let go
        # unasked; so is one whose document is gone by the time its model answers. A failure of
        # the model is kept, but one that the service's stopping caused, which leaves the flash
        # waiting.
        with self.store.read_transaction(job.owner) as transaction:
            held = held_document(transaction, job.item)
        if held is None:
            logger.info(LET_GO, job.item)
            with self.store.write_transaction(job.owner) as transaction:
                # Moving to the trash pauses the job. It can also have been restored between
                # the two reads, so drop it only if the current item still needs no flash.
                if (
                    not Marks(transaction).is_trashed(job.item)
                    and held_flash(transaction, job.item) is None
                ):
                    AskedFlashes(transaction).drop(job.item)
            return
        reading, document = held
        try:
            digest = self.written(job, reading.title, document, ending)
        except UnmadeModel as unmade:
            self.failed(job, unmade.failure, FlashCause.UNREACHABLE)
            return
        except MODEL_FAILURES as failure:
            if not self.closing.is_set():
                self.failed(job, failure, cause_of(failure))
            return
        if self.kept(job, digest):
            logger.info(WRITTEN, job.item, job.model)
        else:
            logger.info(GONE, job.item)

    def kept(self, job: FlashJob, digest: Digest) -> bool:
        # The flash written is kept, as kept_flash keeps it, once the library's file is free:
        # the model is not asked of it again while the file is busy. Whether it was kept.
        while True:
            try:
                with self.store.write_transaction(job.owner) as transaction:
                    return kept_flash(transaction, job.item, digest)
            except Exception as fault:
                if not self.waited_for_file(fault, job.model) or self.closing.is_set():
                    raise

    def written(self, job: FlashJob, title: str, document: Document, ending: Ending) -> Digest:
        try:
            model = self.models(job.model)
        except UNREACHABLE_MODEL as failure:
            raise UnmadeModel(failure) from failure
        completion = digest_for_blocks(
            title,
            document,
            digest_instructions(reading_language(job.language), FLASH_STYLE),
            lambda instructions, prompt: self.replied(model, job, instructions, prompt, ending),
        )
        return Digest(
            document_id=document.id,
            chosen=FLASH_STYLE,
            model=model.name,
            written=datetime.now(UTC),
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
            sections=grounded_sections(document, completion.output),
        )

    def replied(
        self, model: LanguageModel, job: FlashJob, instructions: str, prompt: str, ending: Ending
    ) -> StructuredCompletion[DraftDigest]:
        # The model's reply, asked for again after a failure that is worth it, until the last
        # attempt, whose failure is raised; and at once once the service stops. A reply of no
        # statements is one that could not be used.
        attempt = 1
        while True:
            try:
                replies = model.replying(
                    instructions, [Message(side=Side.ASKER, text=prompt)], DraftDigest, [], ending
                )
                completion = next(
                    event.completion for event in replies if isinstance(event, Replied)
                )
                if not drafted_statements(completion.output):
                    raise UnstructuredCompletion(NO_STATEMENTS)
                return completion
            except MODEL_FAILURES as failure:
                last = attempt > len(ATTEMPT_PAUSES_SECONDS)
                if last or not is_worth_asking_again(failure) or ending.ended:
                    raise
                logger.warning(ASKED_AGAIN, job.item, job.model, attempt, failure_reason(failure))
                pause = ATTEMPT_PAUSES_SECONDS[attempt - 1]
                if pauses_before_asking_again(failure) and self.closing.wait(pause):
                    raise
            attempt += 1

    def failed(self, job: FlashJob, failure: BaseException, cause: FlashCause) -> None:
        # The flash is kept as failed, with why, once the library's file is free: the model is
        # not asked of it again while the file is busy. Where the service stops meanwhile, the
        # flash waits on, to be written once it starts again; where it cannot be kept as failed
        # for another fault, it stalls.
        fault = None if isinstance(failure, MODEL_FAILURES) else failure
        logger.warning(NOT_WRITTEN, job.item, job.model, failure_reason(failure), exc_info=fault)
        flash = FailedAsk(cause=cause, reason=kept_reason(failure, job.owner))
        while not self.closing.is_set():
            try:
                with self.store.write_transaction(job.owner) as transaction:
                    if not Marks(transaction).is_trashed(job.item):
                        AskedFlashes(transaction).fail(job.item, flash)
                return
            except Exception as unkept:
                if not self.waited_for_file(unkept, job.model):
                    logger.error(UNFAILED, job.item, exc_info=unkept)
                    with self.turn:
                        self.stalled.add((job.owner, job.item))
                    self.closing.wait(FAULT_PAUSE_SECONDS)
                    return


def file_busy(fault: Exception) -> bool:
    # Whether a fault is the library's file held by another writer past the wait.
    return isinstance(fault, sqlalchemy.exc.OperationalError) and is_busy(fault)
