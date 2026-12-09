import logging
from concurrent.futures import Future, ThreadPoolExecutor
from math import ceil
from threading import Event
from time import monotonic

import sqlalchemy
from pydantic import NonNegativeInt, PositiveInt, ValidationError, validate_call

from infonium.finding.changes import Change, change_table
from infonium.finding.found import Findings, FoundItem, FoundNote, found_items, found_notes
from infonium.finding.hits import sought_parts
from infonium.finding.index import Holder, has_words
from infonium.finding.intake import set_aside, take_change
from infonium.finding.ranking import (
    SOUGHT_HOLDERS,
    Sought,
    page_of,
    rank_order,
    ranked_holders,
)
from infonium.library import WRITER_PATIENCE_MILLISECONDS, LibraryStore, is_busy
from infonium.search import SearchQuery

# How many changes are taken in at a time, by the worker in a round and by a search before it
# reads.
CHANGES_AT_ONCE = 50
# How long the worker rests when no change waits, which is how long a change no search took in
# first may wait.
REST_SECONDS = 2.0
# How long the worker takes changes in, one after another, before it rests, and how long it rests
# then. A writer that finds the library's file held tries again after pauses that grow to a tenth
# of a second: a worker that let the file go only between one change and the next would leave it
# no time to find the file free, and a note saved, or a search, while the index of a whole
# library is built would wait for the last of it.
TAKING_SECONDS = 0.1
GIVING_WAY_SECONDS = 0.1
# How long a search takes in the owner's changes that wait before it reads, so that a note
# written just before is found, and a library whose index is being built is searched as far as
# it is built. Its wait for the library's file, which another writer may hold, is part of it.
CATCH_UP_SECONDS = 0.1
MILLISECONDS_PER_SECOND = 1000
# How many items and notes a page of a search gives by default, and at most.
FOUND_PER_PAGE = 20
MOST_FOUND = 50
SET_ASIDE = (
    "the index cannot take in the %s row %s (language %r, block %s) of owner %s, which does not "
    "hold what it should: the change is set aside and the index keeps what it took in of the row "
    "before; the row is taken in again as soon as it is written again, as mending it does"
)
FINDING_FAILED = (
    "searching the library's items and notes has failed; infonium must be started again"
)

logger = logging.getLogger(__name__)


class FindingFailed(Exception):
    # The worker that keeps the index stopped on a fault: until infonium starts again the index
    # is not kept, and every search fails rather than miss what it holds.
    pass


class Finder:
    # Finds the items and notes of an owner's library by their words. Its index is kept in tables
    # of its own in the library's file (infonium.finding.index), which the file notes changed as
    # items, notes and translations are written. A worker takes the changes in in the background,
    # and a search takes in the owner's own before it reads, for as long as a search may wait.
    def __init__(self, store: LibraryStore) -> None:
        self.store = store
        self.stopped = Event()
        self.woken = Event()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="finder")
        # No worker runs until the finder is resumed.
        self.worker: Future[None] = Future()
        self.rested = monotonic()

    def resume(self) -> None:
        self.worker = self.pool.submit(self.work)
        self.worker.add_done_callback(self.record)

    def close(self) -> None:
        self.stopped.set()
        self.woken.set()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def record(self, finished: Future[None]) -> None:
        error = None if finished.cancelled() else finished.exception()
        if error is not None:
            logger.error(
                "the index of items and notes stopped; every search fails until infonium "
                "starts again",
                exc_info=error,
            )

    def raise_failure(self) -> None:
        if self.worker.done() and not self.worker.cancelled():
            failure = self.worker.exception()
            if failure is not None:
                raise FindingFailed(FINDING_FAILED) from failure

    def work(self) -> None:
        while not self.stopped.is_set():
            if not self.work_round():
                self.woken.wait(REST_SECONDS)
                self.woken.clear()
                self.rested = monotonic()

    def work_round(self) -> bool:
        # The changes that wait first, of every owner, each in a transaction of its own; whether
        # any waited. A library's file that another writer holds past the wait leaves the work for
        # the next round.
        try:
            with self.store.every_owner() as owners:
                waiting = [
                    Change.model_validate(row, from_attributes=True)
                    for row in owners.rows(
                        sqlalchemy.select(change_table)
                        .order_by(change_table.c.id)
                        .limit(CHANGES_AT_ONCE)
                    )
                ]
            for change in waiting:
                if not self.stopped.is_set():
                    self.take(change)
                    self.give_way()
            return bool(waiting)
        except sqlalchemy.exc.OperationalError as error:
            if not is_busy(error):
                raise
            logger.warning("the library's file is busy, so indexing waits a round: %s", error.orig)
            return False

    def take(
        self, change: Change, patience_milliseconds: int = WRITER_PATIENCE_MILLISECONDS
    ) -> None:
        # A row that does not hold what it should is no fault of the index's: its change is set
        # aside, and the index is kept for every other row and every other owner.
        with self.store.write_transaction(change.owner, patience_milliseconds) as transaction:
            try:
                with transaction.connection.begin_nested():
                    take_change(transaction, change)
            except ValidationError as error:
                logger.error(
                    SET_ASIDE,
                    change.kind,
                    change.subject,
                    change.language,
                    change.block_number,
                    change.owner,
                    exc_info=error,
                )
                set_aside(transaction, change)

    def give_way(self) -> None:
        # The worker rests once it has taken changes in for TAKING_SECONDS since it last rested.
        if monotonic() - self.rested >= TAKING_SECONDS:
            self.stopped.wait(GIVING_WAY_SECONDS)
            self.rested = monotonic()

    def owner_waiting(self, owner: str) -> list[Change]:
        with self.store.read_transaction(owner) as transaction:
            rows = transaction.connection.execute(
                sqlalchemy.select(change_table)
                .where(change_table.c.owner == owner)
                .order_by(change_table.c.id)
                .limit(CHANGES_AT_ONCE)
            )
            return [Change.model_validate(row, from_attributes=True) for row in rows]

    def catch_up(self, owner: str) -> bool:
        # The owner's changes that wait, taken in for as long as a search may wait; whether none
        # waits then. A library's file that another writer holds past that time leaves them to
        # the worker.
        deadline = monotonic() + CATCH_UP_SECONDS
        try:
            waiting = self.owner_waiting(owner)
            while waiting and (left := deadline - monotonic()) > 0:
                self.take(waiting.pop(0), ceil(left * MILLISECONDS_PER_SECOND))
                waiting = waiting or self.owner_waiting(owner)
        except sqlalchemy.exc.OperationalError as error:
            if not is_busy(error):
                raise
            logger.warning("the library's file is busy, so a search reads the index as it is")
            return False
        return not waiting

    @validate_call
    def search(
        self,
        owner: str,
        query: SearchQuery,
        sought: Sought,
        language: str,
        offset: NonNegativeInt,
        limit: PositiveInt,
    ) -> Findings:
        # A page of the owner's items and notes that hold every part of the query between their
        # titles, texts and translations into the reading language, best first (rank_order).
        self.raise_failure()
        caught_up = self.catch_up(owner)
        parts = sought_parts(query)
        needles = [part.needle for part in parts]
        with self.store.read_transaction(owner) as transaction:
            searchable = bool(parts) and has_words(transaction)
            ranked = sorted(
                ranked_holders(transaction, parts, language) if searchable else [], key=rank_order
            )
            page = page_of(ranked, sought, offset, limit)
            items = found_items(
                transaction, [held for held in page if held.holder == Holder.ITEM], needles
            )
            notes = found_notes(
                transaction, [held for held in page if held.holder == Holder.NOTE], needles
            )
        found: list[FoundItem | FoundNote] = [
            items[held.holder_id] if held.holder == Holder.ITEM else notes[held.holder_id]
            for held in page
        ]
        chosen = len([held for held in ranked if held.holder in SOUGHT_HOLDERS[sought]])
        return Findings(
            building=not caught_up,
            items=len([held for held in ranked if held.holder == Holder.ITEM]),
            notes=len([held for held in ranked if held.holder == Holder.NOTE]),
            found=found,
            more=chosen > offset + len(page),
        )
