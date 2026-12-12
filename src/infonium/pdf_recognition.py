"""Look for independent works after a PDF has been read, without delaying its reader."""

import logging
import re
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from threading import Lock
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert

from infonium.document import PDF_MEDIA_TYPE, Document, Heading
from infonium.language_model import LanguageModel
from infonium.library import (
    Library,
    LibraryStore,
    NotInLibrary,
    OwnerTransaction,
    document_table,
    holds_document,
    metadata,
)
from infonium.marks import Marks
from infonium.model_connection import Ending
from infonium.pdf_collection import (
    Collection,
    assessed,
    collection_of,
    keep_collection,
    pdf_document,
    require_pdf,
)
from infonium.preferences import Defaults, PreferenceShelf, applied

logger = logging.getLogger(__name__)

# A cue only invites a closer look. Neither a title nor a change of author decides
# where a work begins. The reader can ask for a full assessment even without cues.
VOLUME = re.compile(
    r"\b(?:anthology|proceedings|collected (?:works|essays|stories|papers)|"
    r"special issue|reprinted (?:from|by)|published separately)\b|"
    r"论文集|論文集|文选|文選|文集|合集|短篇小说集|书信集|書信集|来往书札|本期目录|本期目錄",
    re.IGNORECASE,
)
ATTRIBUTION = re.compile(
    r"^(?:by\s+|author[s]?\s*[:\uff1a]|[文图圖]\s*[/\uff0f|\uff5c]|作者\s*[:\uff1a]|致\S|Dear\s+)|"
    r"(?:\s[—\u2013]\s|\bfirst published\b|原载|原載|署名|^摘要\s*[:\uff1a]|^abstract\b|^doi\s*:)",
    re.IGNORECASE,
)


def possible_collection(document: Document) -> bool:
    if document.media_type != PDF_MEDIA_TYPE:
        return False
    titles: set[str] = set()
    late_title = False
    first_credit: int | None = None
    volume = False
    passages = 0
    for block in document.blocks:
        text = block.text.strip()
        if not text:
            continue
        passages += 1
        if isinstance(block, Heading) and block.level == 1:
            titles.add(text.casefold())
            # Some PDFs begin with an untitled contribution, followed by a new title.
            late_title |= passages > 3
        # A subheading beginning with "By" is not a byline. Several credits in
        # the same opening (author, DOI, abstract) are also only one signal.
        if not isinstance(block, Heading) and len(text) <= 240 and ATTRIBUTION.search(text):
            if first_credit is None:
                first_credit = passages
            elif passages - first_credit >= 3:
                return True
        if passages <= 12 and VOLUME.search(text[:500]):
            volume = True
        if passages >= 2 and (
            volume or len(titles) >= 2 or (late_title and first_credit is not None)
        ):
            return True
    return False


# Kept in the same transaction as the PDF, so even an immediately opened reader can
# tell that a result is coming. A deleted and reimported file gets a new job id.
pending_table = sa.Table(
    "pending_pdf_recognition",
    metadata,
    sa.Column("document", sa.ForeignKey(document_table.c.id, ondelete="CASCADE"), primary_key=True),
    sa.Column("job", sa.String, nullable=False),
)


def queued(library: Library, document_id: str) -> str | None:
    return library.connection.scalar(
        sa.select(pending_table.c.job).where(pending_table.c.document == document_id)
    )


class Recognition:
    def __init__(
        self,
        store: LibraryStore,
        models: Callable[[str], LanguageModel],
        defaults: Callable[[], Defaults],
    ) -> None:
        self.store = store
        self.models = models
        self.defaults = defaults
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-recognition")
        self.turn = Lock()
        self.ending = Ending()
        self.running: dict[tuple[str, str], Future[Collection]] = {}

    def enqueue(self, transaction: OwnerTransaction, document_id: str) -> str | None:
        library = Library(transaction)
        if (
            not applied(PreferenceShelf(transaction).chosen(), self.defaults()).auto_pdf_works
            or collection_of(library, document_id) is not None
        ):
            return None
        job = uuid4().hex
        added = transaction.connection.execute(
            insert(pending_table).values(document=document_id, job=job).on_conflict_do_nothing()
        )
        return job if added.rowcount else None

    def resume(self) -> None:
        with self.store.every_owner() as owners:
            jobs = owners.rows(
                sa.select(document_table.c.owner, pending_table.c.document, pending_table.c.job)
                .select_from(pending_table)
                .join(document_table)
            )
        for owner, document_id, job in jobs:
            self.begin(owner, document_id, job)

    def begin(self, owner: str, document_id: str, job: str) -> None:
        with self.turn:
            if not self.ending.ended:
                self.pool.submit(self.run, owner, document_id, job)

    def close(self) -> None:
        with self.turn:
            self.ending.end()
            self.pool.shutdown(wait=False, cancel_futures=True)

    def run(self, owner: str, document_id: str, job: str) -> None:
        with self.turn:
            if self.ending.ended:
                return
            self.ending = Ending()
        try:
            with self.store.read_transaction(owner) as transaction:
                library = Library(transaction)
                if queued(library, document_id) != job:
                    return
                preferences = applied(PreferenceShelf(transaction).chosen(), self.defaults())
                if not preferences.auto_pdf_works:
                    return
                item_id = transaction.connection.scalar(
                    sa.select(document_table.c.item_id).where(
                        document_table.c.id == document_id, document_table.c.owner == owner
                    )
                )
                if (
                    item_id is None
                    or not holds_document(library.item(item_id), document_id)
                    or Marks(transaction).is_trashed(item_id)
                ):
                    return
            self.identify(
                owner, document_id, partial(self.models, preferences.answering_model), job=job
            )
        except NotInLibrary:
            pass
        except Exception as error:
            if not self.ending.ended:
                logger.warning(
                    "PDF recognition failed for %s (%s)", document_id, type(error).__name__
                )
        finally:
            # Interrupted work resumes on startup. A failed model call leaves the reader
            # free to retry and never marks a successful import as failed.
            if not self.ending.ended:
                with self.store.transaction(owner) as transaction:
                    transaction.connection.execute(
                        pending_table.delete().where(
                            pending_table.c.document == document_id, pending_table.c.job == job
                        )
                    )

    def pending(self, owner: str, document_id: str) -> bool:
        with self.turn:
            return (owner, document_id) in self.running

    def identify(
        self,
        owner: str,
        document_id: str,
        model: Callable[[], LanguageModel],
        *,
        job: str | None = None,
        retry_single: bool = False,
    ) -> Collection:
        # A reader asking while the automatic assessment runs shares its answer. A
        # manual request for a queued file can go ahead of the rest of the queue.
        key = (owner, document_id)
        with self.turn:
            waiting = self.running.get(key)
            future: Future[Collection] = Future()
            if waiting is None:
                self.running[key] = future
        if waiting is not None:
            return waiting.result()
        try:
            with self.store.library(owner) as library:
                document = pdf_document(library, document_id)
                result = collection_of(library, document_id)
            if result is None or (retry_single and not result.works):
                result = assessed(document, model(), self.ending if job else None)
                with self.store.write_transaction(owner) as transaction:
                    library = Library(transaction)
                    require_pdf(library, document_id)
                    if job and queued(library, document_id) != job:
                        raise NotInLibrary("the original PDF was removed")
                    result = keep_collection(
                        library, document_id, result, retry_single=retry_single
                    )
            future.set_result(result)
            return result
        except Exception as error:
            future.set_exception(error)
            raise
        finally:
            with self.turn:
                del self.running[key]
