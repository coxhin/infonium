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
from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter

from infonium.citing import numbered_blocks
from infonium.digest import (
    Digest,
    DraftDigest,
    RecipeChoice,
    digest_instructions,
    grounded_sections,
)
from infonium.document import Document, Tagged
from infonium.language_model import (
    MODEL_FAILURES,
    LanguageModel,
    Message,
    Replied,
    Side,
    StructuredCompletion,
)
from infonium.languages import reading_language
from infonium.library import (
    Item,
    Library,
    LibraryStore,
    OwnerTransaction,
    Read,
    ReadingKind,
    Subscribed,
    digest_table,
    field_path,
    item_table,
    kept_document_id,
    metadata,
    reading_kind,
    replacing_insert,
)
from infonium.model_connection import Ending
from infonium.preferences import Defaults, Preferences, PreferenceShelf, applied
from infonium.reasons import failure_reason, kept_reason
from infonium.recipe import DigestStyle

ASKED_FLASH_FORMAT = 1
FLASH_STYLE = RecipeChoice(style=DigestStyle.FLASH)
# How many times a flash is asked of its model before it fails, and how long the queue waits
# before it asks again after a failure that a wait may mend: the model busy, its endpoint failing
# or out of reach. A reply that could not be used is asked again at once; a request the endpoint
# refused is not asked again.
ATTEMPTS = 3
ATTEMPT_PAUSES_SECONDS = (5.0, 15.0)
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


class QueuedFlash(Tagged):
    # A flash waiting its turn, to be written in the reading language its owner read in when it
    # was asked for.
    kind: Literal[FlashKind.QUEUED] = FlashKind.QUEUED
    language: str


class FailedFlash(Tagged):
    # A flash whose writing failed: why, as the reader of its owner is told, and when.
    kind: Literal[FlashKind.FAILED] = FlashKind.FAILED
    cause: FlashCause
    reason: str
    failed: AwareDatetime


AskedFlash = Annotated[QueuedFlash | FailedFlash, Field(discriminator="kind")]
ASKED_FLASH: TypeAdapter[AskedFlash] = TypeAdapter(AskedFlash)

asked_kind = sqlalchemy.func.json_extract(
    asked_flash_table.c.body, field_path((QueuedFlash, "kind"))
)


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

    def fail(self, item_id: str, flash: FailedFlash) -> None:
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
    if not found or not isinstance(found[0].reading, Read):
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


def flash_written(transaction: OwnerTransaction, document: Document) -> None:
    # The flash of a document was written for a reader, in the column beside the reader: where
    # its item holds that document still, the item's flash asked for before, waiting or failed,
    # is written now.
    found = Library(transaction).sought(document.item_id)
    if found and isinstance(found[0].reading, Read) and found[0].reading.document == document.id:
        AskedFlashes(transaction).drop(document.item_id)


class FlashQueue:
    # Writes the flashes asked for, in the background. Each model has its own writer, which
    # writes one flash at a time; the owners whose flashes wait for it take turns, one flash
    # each, and an owner's own wait in the order they were asked for. A flash asked of a model of
    # GLM's endpoint takes the turns of the endpoint's pace that no reader's request waits for
    # (models made by the provider given). A flash whose model fails is asked again as far as
    # its attempts go, then kept as failed, and the queue goes on. Stopping the service ends the
    # flash being written, which waits in the queue again, and is written once the service starts
    # again; so does every flash that waited.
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

    def preferences(self, transaction: OwnerTransaction) -> Preferences:
        return applied(PreferenceShelf(transaction).chosen(), self.defaults())

    def ask(self, transaction: OwnerTransaction, item_ids: Sequence[str]) -> bool:
        # The flash of each item named that holds a document without one, and that is neither
        # waiting nor being written, waits in the queue from now on: to be written by the model
        # the owner's digests are written by, in the owner's reading language. One that failed is
        # asked for again. Whether any came to wait.
        preferences = self.preferences(transaction)
        asked = AskedFlashes(transaction)
        with self.turn:
            writing = {item for owner, item in self.writing if owner == transaction.owner}
        place = asked.last_place()
        queued = False
        for item_id in dict.fromkeys(item_ids):
            if item_id in writing or isinstance(asked.asked(item_id), QueuedFlash):
                continue
            if held_flash(transaction, item_id) is None:
                continue
            place += 1
            asked.keep(
                item_id,
                preferences.answering_model,
                place,
                QueuedFlash(language=preferences.reading_language),
            )
            queued = True
        return queued

    def read_in(self, transaction: OwnerTransaction, item: Item) -> bool:
        # An item was read in, in the transaction that keeps it: where a subscription brought it
        # and its owner has 自动写快讯 on, its flash waits in the queue from now on, to be written
        # once the transaction has ended. Whether it came to wait.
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
            _, _, digest, asked = row
            flash: FlashState
            if digest is not None:
                flash = FlashWritten(statements=statements_of(Digest.model_validate_json(digest)))
            elif item_id in writing:
                flash = FlashWriting()
            elif asked is not None:
                match ASKED_FLASH.validate_json(asked):
                    case QueuedFlash():
                        flash = FlashQueued()
                    case FailedFlash(cause=cause, reason=reason):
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
        # Each model that flashes wait for has a writer, which looks for one to write.
        with self.turn:
            if self.closing.is_set():
                return
            with self.store.every_owner() as across:
                models = across.rows(
                    sqlalchemy.select(asked_flash_table.c.model)
                    .where(asked_kind == FlashKind.QUEUED)
                    .distinct()
                )
            for (model,) in models:
                if model not in self.writers:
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

    def next_job(self, model: str, after: str | None) -> FlashJob | None:
        # The flash a writer of the model writes next: of the owner after the one it wrote for
        # last, in the order of their ids, among those whose flashes wait for it, the one asked
        # for first. A flash being written for a reader waits till that writing ends.
        with self.store.every_owner() as across:
            rows = across.rows(
                sqlalchemy.select(
                    asked_flash_table.c.owner,
                    asked_flash_table.c.item_id,
                    asked_flash_table.c.body,
                )
                .where(asked_flash_table.c.model == model, asked_kind == FlashKind.QUEUED)
                .order_by(asked_flash_table.c.place)
            )
        firsts: dict[str, tuple[str, str]] = {}
        for owner, item_id, body in rows:
            if owner not in firsts and (owner, item_id) not in self.writing:
                firsts[owner] = (item_id, body)
        if not firsts:
            return None
        owners = sorted(firsts)
        owner = next((each for each in owners if after is not None and each > after), owners[0])
        item_id, body = firsts[owner]
        language = QueuedFlash.model_validate_json(body).language
        return FlashJob(owner=owner, item=item_id, model=model, language=language)

    def taken(self, model: str, served: str | None) -> tuple[FlashJob, Ending] | None:
        # The next flash for a writer of the model to write, once one waits, with what ends its
        # writing; none once the service stops.
        with self.turn:
            while not self.closing.is_set():
                job = self.next_job(model, served)
                if job is not None:
                    self.writing.add((job.owner, job.item))
                    ending = Ending()
                    self.endings[model] = ending
                    return job, ending
                self.turn.wait()
        return None

    def serve(self, model: str) -> None:
        # The writer of a model: writes the flashes that wait for it until the service stops.
        served: str | None = None
        while (taken := self.taken(model, served)) is not None:
            job, ending = taken
            served = job.owner
            try:
                self.write(job, ending)
            finally:
                with self.turn:
                    self.writing.discard((job.owner, job.item))

    def write(self, job: FlashJob, ending: Ending) -> None:
        # A flash of an item that holds no document any more, or a flash already, is let go
        # unasked. A failure is kept, but one that the service's stopping caused, which leaves
        # the flash waiting.
        with self.store.read_transaction(job.owner) as transaction:
            reading = held_flash(transaction, job.item)
            document = (
                None if reading is None else Library(transaction).owned_document(reading.document)
            )
        if reading is None or document is None:
            logger.info(LET_GO, job.item)
            with self.store.transaction(job.owner) as transaction:
                AskedFlashes(transaction).drop(job.item)
            return
        try:
            digest = self.written(job, reading.title, document, ending)
        except UnmadeModel as unmade:
            self.failed(job, unmade.failure, FlashCause.UNREACHABLE)
            return
        except Exception as failure:
            if not self.closing.is_set():
                self.failed(job, failure, cause_of(failure))
            return
        with self.store.write_transaction(job.owner) as transaction:
            Library(transaction).keep_digest(digest)
            AskedFlashes(transaction).drop(job.item)
        logger.info(WRITTEN, job.item, job.model)

    def written(self, job: FlashJob, title: str, document: Document, ending: Ending) -> Digest:
        try:
            model = self.models(job.model)
        except Exception as failure:
            raise UnmadeModel(failure) from failure
        completion = self.replied(
            model,
            job,
            digest_instructions(reading_language(job.language), FLASH_STYLE),
            numbered_blocks(title, document),
            ending,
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
        # attempt, whose failure is raised; and at once once the service stops.
        attempt = 1
        while True:
            try:
                replies = model.replying(
                    instructions, [Message(side=Side.ASKER, text=prompt)], DraftDigest, [], ending
                )
                return next(event.completion for event in replies if isinstance(event, Replied))
            except MODEL_FAILURES as failure:
                if attempt == ATTEMPTS or not is_worth_asking_again(failure) or ending.ended:
                    raise
                logger.warning(ASKED_AGAIN, job.item, job.model, attempt, failure_reason(failure))
                pause = ATTEMPT_PAUSES_SECONDS[attempt - 1]
                if pauses_before_asking_again(failure) and self.closing.wait(pause):
                    raise
            attempt += 1

    def failed(self, job: FlashJob, failure: BaseException, cause: FlashCause) -> None:
        fault = None if isinstance(failure, MODEL_FAILURES) else failure
        logger.warning(NOT_WRITTEN, job.item, job.model, failure_reason(failure), exc_info=fault)
        flash = FailedFlash(
            cause=cause, reason=kept_reason(failure, job.owner), failed=datetime.now(UTC)
        )
        with self.store.transaction(job.owner) as transaction:
            AskedFlashes(transaction).fail(job.item, flash)
