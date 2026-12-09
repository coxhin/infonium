import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from functools import partial
from threading import Event, Lock

from pydantic import BaseModel

from infonium.asking import Work, document_first_uses, requests_of, translate_blocks
from infonium.document import BlockNumber, Document
from infonium.language_model import LanguageModel, StructuredCompletion
from infonium.languages import LANGUAGES_BY_NAME, ReadingLanguage
from infonium.library import Library, LibraryStore, NotInLibrary, holds_document
from infonium.reasons import failure_reason, kept_reason, shown_reason
from infonium.shelf import (
    Course,
    Halted,
    Overruled,
    Running,
    Surveyed,
    TranslationRecord,
    TranslationShelf,
    Unsurveyed,
    with_tokens,
)
from infonium.survey import DocumentSurvey, surveyed
from infonium.translation import (
    Progress,
    Stopped,
    Translated,
    TranslatedBlock,
    Translating,
    Unasked,
    Unneeded,
    is_translated,
    translated_numbers,
)

# The worker that translates the documents of a library in the background. How many
# requests of one translation run at once, and how many translations run at once. Eight
# requests at once took 288 seconds over 608 blocks where four took 540, and the endpoint
# refused none.
REQUESTS_AT_ONCE = 8
TRANSLATIONS_AT_ONCE = 2
# How long a run that waits for its requests waits before it looks whether it has ended.
ENDED_CHECK_SECONDS = 1.0
NOT_TRANSLATED = "block {block_number} of item {item_id} is not translated"
NOT_ASKED = "no translation of item {item_id} is asked for, so none of its blocks is translated"
# Why a translation stopped with blocks missing, for a reader.
READ_AGAIN = "the item was read again into another document, which is translated apart"

logger = logging.getLogger(__name__)


class TranslationNotAsked(Exception):
    # A block is translated again only where a translation was asked for and is needed.
    pass


class TranslationStanding(BaseModel):
    # A translation as far as it has come, the blocks it has kept, in their order, and the
    # numbers of the document's blocks that are to be translated.
    document: str
    language: ReadingLanguage
    progress: Progress
    input_tokens: int
    output_tokens: int
    blocks: list[TranslatedBlock]
    blocks_to_translate: list[BlockNumber]


class Run(BaseModel):
    # One run of the translation of an owner's item, of the document it holds, into a
    # language, by its number among the translation's runs. A run keeps its language to its
    # end, whatever language the owner reads in meanwhile.
    owner: str
    item_id: str
    document_id: str
    language: ReadingLanguage
    number: int

    def end_key(self) -> tuple[str, str, str]:
        return (self.owner, self.document_id, self.language.name)


def run_of(owner: str, record: TranslationRecord, language: ReadingLanguage) -> Run:
    # The run a record goes on in.
    return Run(
        owner=owner,
        item_id=record.item_id,
        document_id=record.document_id,
        language=language,
        number=record.run,
    )


def progress_of(record: TranslationRecord, document: Document, kept: int) -> Progress:
    # A stopped translation whose every block was kept since, as one translated by itself, is
    # translated: the progress is told from the kept blocks, so it holds after a restart.
    total = len(translated_numbers(document))
    match record.course:
        case Running():
            return Translating(model=record.model, translated=kept, total=total)
        case Halted() if kept == total:
            return Translated()
        case Halted(reason=reason):
            told = shown_reason(reason)
            return Stopped(model=record.model, translated=kept, total=total, reason=told)
        case course:
            return course


def is_current(records: list[TranslationRecord], run: int) -> bool:
    # Whether the run is the one the translation goes on in.
    return any(record.run == run and isinstance(record.course, Running) for record in records)


def restarted(
    records: list[TranslationRecord], first: TranslationRecord
) -> list[TranslationRecord]:
    # The translation as it starts: as the first record given when it was never asked for,
    # in a new run that asks the first record's model when it has stopped, and not at all
    # when it is under way, done or unneeded.
    match records:
        case []:
            return [first]
        case [TranslationRecord(course=Halted()) as record]:
            update = {"run": record.run + 1, "model": first.model, "course": Running()}
            return [record.model_copy(update=update)]
        case _:
            return []


def still_holds(library: Library, run: Run) -> bool:
    # Whether the run's item is in the library still and holds the run's document.
    return any(holds_document(item, run.document_id) for item in library.sought(run.item_id))


def gather_failure(failures: list[BaseException], request: Future[None]) -> None:
    if not request.cancelled() and (failure := request.exception()) is not None:
        logger.warning("blocks are left untranslated: %s", failure_reason(failure))
        failures.append(failure)


class Translator:
    # Translates documents of a library, block by block and off the thread that asks, and
    # keeps each block as it comes. A document's translations into two languages are apart:
    # each is kept, run, resumed and stopped by itself. A translation, and one block
    # translated again, is made into the language and with the model asked for, by its name;
    # the models are made when they are first asked for.
    def __init__(self, store: LibraryStore, models: Callable[[str], LanguageModel]) -> None:
        self.store = store
        self.models = models
        self.pool = ThreadPoolExecutor(
            max_workers=TRANSLATIONS_AT_ONCE, thread_name_prefix="translator"
        )
        # A translation is started, kept to and stopped by one thread at a time. So one that
        # is asked for twice at once is started once, and a run that another took the place
        # of keeps nothing.
        self.turn = Lock()
        # The end of each run at work, by owner, document and language: set when a later run
        # takes its place, when its item is read again or deleted for good, or when the service
        # stops. A run that has ended makes no more requests and gives up its place among the
        # translations at work.
        self.ends: dict[tuple[str, str, str], Event] = {}
        # Set when the service stops: a run then stays running, to go on when the service
        # starts again.
        self.closing = Event()

    @contextmanager
    def opened(self, owner: str) -> Iterator[tuple[Library, TranslationShelf]]:
        with self.store.transaction(owner) as transaction:
            yield Library(transaction), TranslationShelf(transaction)

    def standing(self, owner: str, item_id: str, language: ReadingLanguage) -> TranslationStanding:
        with self.opened(owner) as (library, shelf):
            document = library.holding(item_id).document
            records = shelf.records(document.id, language.name)
            blocks = shelf.blocks(document.id, language.name)
        progress: Progress = Unasked()
        input_tokens = output_tokens = 0
        for record in records:
            progress = progress_of(record, document, len(blocks))
            input_tokens, output_tokens = record.input_tokens, record.output_tokens
        return TranslationStanding(
            document=document.id,
            language=language,
            progress=progress,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            blocks=blocks,
            blocks_to_translate=translated_numbers(document),
        )

    @contextmanager
    def quiesced(self) -> Iterator[None]:
        # While it is held, no translation starts, keeps a block or stops: the turn, taken by a
        # thread that holds nothing of the translator's.
        with self.turn:
            yield

    def end_runs(self, owner: str, documents: list[str]) -> None:
        # The runs of the documents of an item deleted for good end. Called with the translator
        # quiesced.
        for (run_owner, document_id, _), ended in self.ends.items():
            if run_owner == owner and document_id in documents:
                ended.set()

    def new_end(self, run: Run) -> Event:
        # The end of a run that starts, which ends the run before it into the same language.
        # Called with the turn held.
        key = run.end_key()
        if key in self.ends:
            self.ends[key].set()
        self.ends[key] = Event()
        return self.ends[key]

    def ensure(
        self, owner: str, item_id: str, language: ReadingLanguage, model: str
    ) -> TranslationStanding:
        # Starts the translation into the language with the model when it was never asked for
        # or has stopped.
        with self.turn, self.opened(owner) as (library, shelf):
            holding = library.holding(item_id)
            first = TranslationRecord(
                document_id=holding.document.id,
                item_id=item_id,
                language=language.name,
                title=holding.title,
                survey=Unsurveyed(),
                run=1,
                model=model,
                course=Running(),
                input_tokens=0,
                output_tokens=0,
            )
            restarting = restarted(shelf.records(holding.document.id, language.name), first)
            for record in restarting:
                shelf.keep_record(record)
            runs = [run_of(owner, record, language) for record in restarting]
            started = [(run, self.new_end(run)) for run in runs]
        for run, ended in started:
            self.translate_in_background(run, ended)
        return self.standing(owner, item_id, language)

    def anew(
        self, owner: str, item_id: str, language: ReadingLanguage, model: str
    ) -> TranslationStanding:
        # Discards what was translated into the language and starts from the first block with
        # the model, in a run that takes the place of any under way into it. A document that
        # the survey found to need no translation, or that a reader asked for anew after that,
        # is translated whatever its language.
        with self.turn, self.opened(owner) as (library, shelf):
            holding = library.holding(item_id)
            earlier = shelf.records(holding.document.id, language.name)
            overruled = any(
                isinstance(record.course, Unneeded) or isinstance(record.survey, Overruled)
                for record in earlier
            )
            record = TranslationRecord(
                document_id=holding.document.id,
                item_id=item_id,
                language=language.name,
                title=holding.title,
                survey=Overruled() if overruled else Unsurveyed(),
                run=1 + max((record.run for record in earlier), default=0),
                model=model,
                course=Running(),
                input_tokens=0,
                output_tokens=0,
            )
            shelf.discard_blocks(record.document_id, language.name)
            shelf.keep_record(record)
            run = run_of(owner, record, language)
            ended = self.new_end(run)
        self.translate_in_background(run, ended)
        return self.standing(owner, item_id, language)

    def retranslated(
        self,
        owner: str,
        item_id: str,
        language: ReadingLanguage,
        block_number: BlockNumber,
        model: str,
    ) -> TranslatedBlock:
        # Translates one block of the translation into the language again with the model, and
        # keeps it in place of its earlier translation. Only a translation that was asked for
        # and is needed has blocks to translate again, and a block that is never translated
        # has none.
        with self.opened(owner) as (library, shelf):
            holding = library.holding(item_id)
            records = shelf.records(holding.document.id, language.name)
        if not records or any(isinstance(record.course, Unneeded) for record in records):
            raise TranslationNotAsked(NOT_ASKED.format(item_id=item_id))
        blocks = holding.document.blocks
        if block_number >= len(blocks) or not is_translated(blocks[block_number]):
            raise NotInLibrary(NOT_TRANSLATED.format(block_number=block_number, item_id=item_id))
        kept: list[TranslatedBlock] = []
        terms = [
            term
            for record in records
            if isinstance(record.survey, Surveyed)
            for term in record.survey.terms
        ]
        work = Work(
            document=holding.document,
            title=holding.title,
            terms=terms,
            first_uses=document_first_uses(holding.document, terms, language),
            numbers=[block_number],
        )
        keep = partial(self.keep_again, owner, holding.document.id, language, kept)
        translate_blocks(self.models(model), language, work, keep, lambda: True)
        [block] = kept
        return block

    def keep_again(
        self,
        owner: str,
        document_id: str,
        language: ReadingLanguage,
        kept: list[TranslatedBlock],
        done: list[TranslatedBlock],
        input_tokens: int,
        output_tokens: int,
    ) -> bool:
        # A block translated again, and the tokens it took, kept whatever the translation's
        # course.
        with self.turn, self.opened(owner) as (_, shelf):
            for record in shelf.records(document_id, language.name):
                shelf.keep_record(with_tokens(record, input_tokens, output_tokens))
            for block in done:
                shelf.keep_block(document_id, language.name, block)
        kept.extend(done)
        return True

    def keep_in_run(
        self, run: Run, done: list[TranslatedBlock], input_tokens: int, output_tokens: int
    ) -> bool:
        # Blocks that a run translated, and the tokens they took, kept while the run is the
        # current one and its item holds its document; a block kept already stays as it is.
        # A run whose item was read again, or deleted for good, keeps nothing more, and stops.
        with self.turn, self.opened(run.owner) as (library, shelf):
            records = shelf.records(run.document_id, run.language.name)
            current = is_current(records, run.number)
            holds = still_holds(library, run)
            for record in records if current and not holds else []:
                shelf.keep_record(record.model_copy(update={"course": Halted(reason=READ_AGAIN)}))
            for record in records if current and holds else []:
                shelf.keep_record(with_tokens(record, input_tokens, output_tokens))
                for block in done:
                    shelf.add_block(run.document_id, run.language.name, block)
        return current and holds and not self.closing.is_set()

    def keep_survey(
        self, run: Run, survey: StructuredCompletion[DocumentSurvey], course: Course
    ) -> None:
        # What a survey found, and the tokens it took. A document that needs no translation
        # keeps no terms.
        needed = not survey.output.matches_asked_language
        with self.turn, self.opened(run.owner) as (_, shelf):
            records = shelf.records(run.document_id, run.language.name)
            for record in records if is_current(records, run.number) else []:
                found = Surveyed(terms=survey.output.terms) if needed else record.survey
                changed = record.model_copy(update={"survey": found, "course": course})
                shelf.keep_record(with_tokens(changed, survey.input_tokens, survey.output_tokens))

    def course_changed(self, run: Run, course: Course) -> None:
        with self.turn, self.opened(run.owner) as (_, shelf):
            records = shelf.records(run.document_id, run.language.name)
            for record in records if is_current(records, run.number) else []:
                shelf.keep_record(record.model_copy(update={"course": course}))

    def goes_on(self, run: Run, ended: Event) -> bool:
        # Whether a run is still to ask for blocks: it has not ended, and its item still holds
        # its document. A run whose item was read again, or deleted for good, stops.
        if ended.is_set():
            return False
        with self.store.transaction(run.owner) as transaction:
            holds = still_holds(Library(transaction), run)
        if not holds:
            ended.set()
            self.course_changed(run, Halted(reason=READ_AGAIN))
        return holds

    def translate_in_background(self, run: Run, ended: Event) -> None:
        finished = self.pool.submit(self.translate, run, ended)
        finished.add_done_callback(partial(self.run_over, run, ended))

    def translate(self, run: Run, ended: Event) -> None:
        # One run of a translation. A document is surveyed first, for its language and its
        # terms, unless a run before surveyed it or a reader overruled the survey; the blocks
        # not kept are then asked for, several requests at once. A request whose blocks fail
        # every attempt leaves them untranslated, and the run goes on with the rest; a
        # translation that misses blocks at its end has stopped.
        if not self.goes_on(run, ended):
            return
        with self.opened(run.owner) as (library, shelf):
            records = shelf.records(run.document_id, run.language.name)
            holding = library.holding(run.item_id)
            kept = shelf.kept_numbers(run.document_id, run.language.name)
        if not is_current(records, run.number):
            return
        document = holding.document
        pending = [number for number in translated_numbers(document) if number not in kept]
        model = self.models(records[0].model)
        match records[0].survey:
            case Unsurveyed() if pending:
                survey = surveyed(model, run.language.name, document)
                if survey.output.matches_asked_language:
                    self.keep_survey(run, survey, Unneeded())
                    return
                self.keep_survey(run, survey, Running())
                terms = survey.output.terms
            case Surveyed(terms=found):
                terms = found
            case _:
                terms = []
        failures: list[BaseException] = []
        requesting = ThreadPoolExecutor(
            max_workers=REQUESTS_AT_ONCE, thread_name_prefix="translation-request"
        )
        firsts = document_first_uses(document, terms, run.language)
        requests = [
            requesting.submit(
                translate_blocks,
                model,
                run.language,
                Work(
                    document=document,
                    title=holding.title,
                    terms=terms,
                    first_uses=firsts,
                    numbers=numbers,
                ),
                partial(self.keep_in_run, run),
                partial(self.goes_on, run, ended),
            )
            for numbers in requests_of(document, pending)
        ]
        for request in requests:
            request.add_done_callback(partial(gather_failure, failures))
        while not ended.is_set() and not all(request.done() for request in requests):
            wait(requests, timeout=ENDED_CHECK_SECONDS)
        # A run that has ended does not wait for the requests under way: they keep nothing
        # when a later run took its place, and make no more requests.
        requesting.shutdown(wait=not ended.is_set(), cancel_futures=True)
        if not self.goes_on(run, ended):
            return
        with self.opened(run.owner) as (_, shelf):
            kept = shelf.kept_numbers(run.document_id, run.language.name)
        missing = [number for number in translated_numbers(document) if number not in kept]
        match missing, failures:
            case [], _:
                self.course_changed(run, Translated())
            case _, [*_, last]:
                self.course_changed(run, Halted(reason=kept_reason(last, run.owner)))
            case _:
                logger.error(
                    "document %s ended its run %d into %s with blocks missing",
                    run.document_id,
                    run.number,
                    run.language.name,
                )

    def run_over(self, run: Run, ended: Event, finished: Future[None]) -> None:
        # A run that is over lets go of its end, unless a later run has taken its place, and a
        # run that failed stops its translation.
        with self.turn:
            if self.ends.get(run.end_key()) is ended:
                del self.ends[run.end_key()]
        error = None if finished.cancelled() else finished.exception()
        if isinstance(error, NotInLibrary) and ended.is_set():
            logger.info("the translation of document %s ended with its item", run.document_id)
        elif error is not None:
            logger.error("translating document %s failed", run.document_id, exc_info=error)
            self.course_changed(run, Halted(reason=kept_reason(error, run.owner)))

    def resume(self) -> None:
        # Translations that were under way when the service stopped go on from what they
        # kept, each in its language; one whose item was read again meanwhile stops before it
        # asks for anything. A translation into a language no longer offered, which the
        # service was once set to, is left as it stands.
        for owner in self.store.owners():
            with self.opened(owner) as (_, shelf):
                running = shelf.running()
            for record in running:
                if record.language not in LANGUAGES_BY_NAME:
                    logger.warning(
                        "the translation of document %s into %s, a language no longer offered, "
                        "does not go on",
                        record.document_id,
                        record.language,
                    )
                    continue
                run = run_of(owner, record, LANGUAGES_BY_NAME[record.language])
                with self.turn:
                    ended = self.new_end(run)
                self.translate_in_background(run, ended)

    def close(self) -> None:
        self.closing.set()
        with self.turn:
            for ended in self.ends.values():
                ended.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
