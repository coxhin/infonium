import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock
from typing import Protocol

import sqlalchemy
from pydantic import AwareDatetime, BaseModel, ConfigDict

from infonium.folder import FolderDraft, Folders, Placing
from infonium.intake import Intake
from infonium.library import (
    Failed,
    Library,
    LibraryStore,
    Subscribed,
    is_busy,
    item_identity,
)
from infonium.marks import Marks
from infonium.reasons import failure_reason, kept_reason
from infonium.subscriptions import program
from infonium.subscriptions.discovery import Discovered, RoutesAsked
from infonium.subscriptions.feed import UnreadableFeed
from infonium.subscriptions.fetcher import Changed, Fetched, Unchanged, Validators
from infonium.subscriptions.page_feed import PageRule, legacy_page
from infonium.subscriptions.page_links import page_link
from infonium.subscriptions.subscription import (
    MOST_ADMITTED_A_POLL,
    Admitted,
    Awaited,
    CountedSubscription,
    Deleted,
    Follows,
    Poll,
    PollSettled,
    PollUnderway,
    ShownPosting,
    Subscription,
    SubscriptionDraft,
    Subscriptions,
    Unadmitted,
    Way,
    due_subscriptions,
    failures_in_a_row,
    first_of_each_key,
    is_subscribed_reading_underway,
    longest_awaited,
    poll_failed,
    routes_asked_by,
    subscribed_address,
    underway_polls,
)

# How many polls run at once; the others wait their turn.
POLLS_AT_ONCE = 2
SCHEDULE_STOPPED = (
    "the schedule of subscriptions stopped at {at} on a fault of infonium's own ({kind}), and no"
    " feed is polled and no posting admitted; infonium's log holds the fault, and infonium must"
    " be started again once it is mended"
)

logger = logging.getLogger(__name__)


class FindsFeeds(Protocol):
    # How the poller finds the feed an address leads to, at the RSSHub instance given, asking it
    # only the routes given.
    def __call__(self, address: str, rsshub: str, *, routes: RoutesAsked) -> Discovered: ...


class PollsFeeds(Protocol):
    # How the poller polls a feed from where it stopped, asking RSSHub only the routes given.
    def __call__(self, address: str, validators: Validators, *, routes: RoutesAsked) -> Fetched: ...


class ScheduleStopped(Exception):
    # The schedule of subscriptions stopped on a fault of infonium's own. Every operation on
    # subscriptions is refused with it until infonium starts again, so that a reader is told
    # where they look, not shown polls that were due long ago. Its sentence is fixed, with when
    # and the kind of the fault: the fault's own text may hold the rows of whichever owner's a
    # statement wrote, so it goes to the log alone, and is kept as the cause.
    pass


class ScheduleFault(BaseModel):
    # A fault the schedule stopped on, and when, by the system's clock: the poller's own may be
    # what failed.
    model_config = ConfigDict(arbitrary_types_allowed=True)
    at: AwareDatetime
    fault: BaseException


class BegunPoll(BaseModel):
    # A poll begun of an owner's subscription, as the subscription was when it was added: one
    # that was removed meanwhile, and maybe added again, is not this poll's to settle.
    owner: str
    subscription_id: str
    added: AwareDatetime
    previous: Poll


def polled(subscriptions: Subscriptions, begun: BegunPoll) -> list[Subscription]:
    # The subscription a poll was begun of, while that poll is under way; nothing once it was
    # removed.
    return [
        subscription
        for subscription in subscriptions.sought(begun.subscription_id)
        if subscription.added == begun.added and isinstance(subscription.poll, PollUnderway)
    ]


class Poller:
    # Keeps the subscriptions of every owner of a library: subscribes to the feeds that readers
    # give, polls each subscription's feed when it is due, a few at a time and off the thread
    # that asks, and hands the postings that wait to the intake one at a time. The two feed
    # functions are given: the service gives it those of the subscriptions package.
    # Our own loop: the due times must live in the library's file, which a job store would copy.
    def __init__(
        self,
        store: LibraryStore,
        intake: Intake,
        discovered: FindsFeeds,
        fetched: PollsFeeds,
        rsshub: str,
        clock: Callable[[], datetime],
        interval: timedelta,
        watch: timedelta,
        browser: Path | None = None,
    ) -> None:
        self.store = store
        self.browser = browser
        self.intake = intake
        self.discovered = discovered
        self.fetched = fetched
        self.rsshub = rsshub
        self.clock = clock
        self.interval = interval
        self.watch_interval = watch
        self.pool = ThreadPoolExecutor(max_workers=POLLS_AT_ONCE, thread_name_prefix="poller")
        self.watching = ThreadPoolExecutor(max_workers=1, thread_name_prefix="poll-watch")
        # A subscription and the postings it lists are changed by one thread at a time. So a
        # poll is begun once whoever asks for it, a posting is admitted once, and a poll of a
        # subscription that was removed keeps nothing. The turn is taken only where an
        # operation begins, in a thread that holds nothing: what runs with it held never takes
        # it, and no callback of a future takes it.
        self.turn = Lock()
        self.stopped = Event()
        self.interrupted: list[tuple[datetime, BegunPoll]] = []
        # The faults the schedule stopped on; every operation on subscriptions is refused with
        # the first.
        self.faults: list[ScheduleFault] = []

    def start(self) -> None:
        # Polls that the service's stopping cut off begin again, and the watch begins.
        with self.store.every_owner() as every_owner:
            cut_off = underway_polls(every_owner)
        for owned in cut_off:
            self.poll_in_background(owned.owner, owned.subscription)
        self.watching.submit(self.watch).add_done_callback(self.record_end)

    def raise_failure(self) -> None:
        # Once the schedule has stopped on a fault, every operation on subscriptions fails with
        # it, as the index's worker fails every search.
        for stop in self.faults[:1]:
            raise ScheduleStopped(
                SCHEDULE_STOPPED.format(
                    at=stop.at.isoformat(timespec="seconds"), kind=type(stop.fault).__name__
                )
            ) from stop.fault

    @contextmanager
    def quiesced(self) -> Iterator[None]:
        # While it is held, no subscription and no posting changes, and no posting is admitted:
        # the turn, taken by a thread that holds nothing of the poller's.
        with self.turn:
            yield

    def stop_on(self, fault: BaseException) -> None:
        # The schedule stops on a fault: the watch ends at its next round, and every operation
        # on subscriptions is refused from now on. The fault is logged here, once. This takes
        # no lock, for it may run in a thread that holds the turn.
        self.faults.append(ScheduleFault(at=datetime.now(UTC), fault=fault))
        self.stopped.set()
        logger.error(
            "the schedule of subscriptions stopped; every operation on subscriptions is refused"
            " until infonium starts again",
            exc_info=fault,
        )

    def close(self) -> None:
        # The watch ends its round first, so that it hands no posting to an intake that closes
        # after it. A poll that waits its turn stays under way in the library, and begins again
        # when the service starts again.
        self.stopped.set()
        self.watching.shutdown(wait=True, cancel_futures=True)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def record_end(self, finished: Future[None]) -> None:
        # The end of the watch, or of a poll, which keeps its own end: a fault that escapes
        # either is a fault of the schedule, and stops it. This runs in whichever thread ends
        # the work or registers last, which may hold the turn.
        error = None if finished.cancelled() else finished.exception()
        if error is not None:
            self.stop_on(error)

    def watch(self) -> None:
        # At each watch the polls that are due begin, and the posting that has waited longest
        # is admitted. A library file that another writer holds past the wait leaves the
        # watch's work for the next.
        while not self.stopped.is_set():
            try:
                self.begin_due_polls()
                self.admit_next()
            except sqlalchemy.exc.OperationalError as error:
                if not is_busy(error):
                    raise
                logger.warning(
                    "the library's file is busy, so subscriptions wait a watch: %s", error
                )
            self.stopped.wait(self.watch_interval.total_seconds())

    def begin_due_polls(self) -> None:
        with self.turn:
            with self.store.every_owner() as every_owner:
                due = due_subscriptions(every_owner, self.clock())
            while self.interrupted and self.interrupted[0][0] <= self.clock():
                _, begun = self.interrupted.pop(0)
                self.pool.submit(self.poll, begun).add_done_callback(self.record_end)
            for owned in due:
                self.begin_poll(owned.owner, owned.subscription)

    def begin_poll(self, owner: str, subscription: Subscription) -> None:
        # Called with the turn held, of a subscription whose poll is not under way.
        underway = PollUnderway(failures=failures_in_a_row(subscription.poll))
        with self.store.transaction(owner) as transaction:
            Subscriptions(transaction).keep(subscription.model_copy(update={"poll": underway}))
        self.poll_in_background(owner, subscription)

    def poll_in_background(self, owner: str, subscription: Subscription) -> None:
        begun = BegunPoll(
            owner=owner,
            subscription_id=subscription.id,
            added=subscription.added,
            previous=subscription.poll,
        )
        self.pool.submit(self.poll, begun).add_done_callback(self.record_end)

    def poll(self, begun: BegunPoll) -> None:
        # The feed is asked for from where the fetcher stopped, unless the subscription was
        # removed before the poll had its turn. A poll whose feed cannot be fetched keeps that
        # failure itself, in the poller's own thread, which holds nothing when it begins. What
        # the library raises while the poll settles is no failure of the feed: it escapes, and
        # stops the schedule as any fault of its own does. A poll whose turn comes once the
        # schedule has stopped stays under way, and begins again when infonium does.
        if self.stopped.is_set():
            return
        with self.store.transaction(begun.owner) as transaction:
            asked = polled(Subscriptions(transaction), begun)
        for subscription in asked:
            try:
                fetched = (
                    program.read_page(subscription.address, subscription.page, browser=self.browser)
                    if subscription.page is not None
                    else self.fetched(
                        subscription.feed,
                        subscription.validators,
                        routes=routes_asked_by(begun.owner),
                    )
                )
            except program.PageBusy:
                self.defer(begun)
            except Exception as failure:
                self.keep_failure(begun, failure)
            else:
                self.settle(begun, fetched)
        if not asked:
            logger.info("subscription %s was removed before its poll began", begun.subscription_id)

    def defer(self, begun: BegunPoll) -> None:
        # Local contention must not count against the site or occupy a polling
        # thread while it waits. Keep even a previous failure and its reason.
        with self.turn, self.store.transaction(begun.owner) as transaction:
            subscriptions = Subscriptions(transaction)
            for subscription in polled(subscriptions, begun):
                due = self.clock() + min(self.interval, timedelta(seconds=30))
                if (
                    isinstance(begun.previous, PollUnderway)
                    or subscription.follows is Follows.PAUSED
                ):
                    # An interrupted poll has no earlier result on disk. A
                    # paused feed has no scheduled check to take the place
                    # of a manual one. Keep either request under way.
                    self.interrupted.append((due, begun))
                else:
                    later = begun.previous.model_copy(update={"due": due})
                    subscriptions.keep(subscription.model_copy(update={"poll": later}))

    def settle(self, begun: BegunPoll, fetched: Fetched) -> None:
        # What is new in the feed is listed, and where the subscription reads its feed the
        # newest of that waits to be admitted; the subscription takes what the feed says of
        # itself, and the poll settles. A subscription removed meanwhile keeps nothing.
        with self.turn, self.store.transaction(begun.owner) as transaction:
            subscriptions = Subscriptions(transaction)
            settling = polled(subscriptions, begun)
            for subscription in settling:
                at = self.clock()
                match fetched:
                    case Unchanged():
                        found, following = 0, subscription
                    case Changed(feed=feed, validators=validators):
                        admitted = (
                            MOST_ADMITTED_A_POLL if subscription.follows is Follows.READS else 0
                        )
                        found = subscriptions.list_feed(
                            subscription.id, feed, admitted, at, page=subscription.page is not None
                        )
                        following = subscription.model_copy(
                            update={
                                "title": feed.title,
                                "site": feed.site,
                                "validators": validators,
                            }
                        )
                settled = PollSettled(at=at, found=found, due=at + self.interval)
                subscriptions.keep(following.model_copy(update={"poll": settled}))
                logger.info("polling %s found %d new postings", subscription.feed, found)
        if not settling:
            logger.info("subscription %s was removed while it was polled", begun.subscription_id)

    def keep_failure(self, begun: BegunPoll, error: Exception) -> None:
        # A poll that failed is kept as failed, unless its subscription was removed meanwhile.
        # A feed that cannot be read, the way to it included, fails as UnreadableFeed and is
        # logged with its reason; anything else raised is a fault, logged with its traceback.
        with self.turn, self.store.transaction(begun.owner) as transaction:
            subscriptions = Subscriptions(transaction)
            failing = polled(subscriptions, begun)
            for subscription in failing:
                failed = poll_failed(
                    subscription.poll, self.clock(), kept_reason(error, begun.owner), self.interval
                )
                subscriptions.keep(subscription.model_copy(update={"poll": failed}))
        for subscription in failing:
            if isinstance(error, UnreadableFeed):
                logger.warning("polling %s failed: %s", subscription.feed, failure_reason(error))
            else:
                logger.error("polling %s failed", subscription.feed, exc_info=error)
        if not failing:
            logger.info("subscription %s was removed while it was polled", begun.subscription_id)

    def admit_next(self) -> None:
        # The posting that has waited longest is admitted, unless an item that a subscription
        # brought is being read: so the postings that subscriptions bring keep one reader at
        # most, and what a reader adds by hand does not wait behind them.
        with self.turn:
            with self.store.every_owner() as every_owner:
                waiting = longest_awaited(every_owner)
                if waiting and is_subscribed_reading_underway(every_owner):
                    return
            for posting in waiting:
                self.admit(posting.owner, posting.subscription_id, posting.number)

    def admit(self, owner: str, subscription_id: str, number: int) -> None:
        # Called with the turn held. A posting whose address the owner's library holds an item
        # of already is admitted as that item, whose origin and reading stay as they are; any
        # other begins to be read as an item that the subscription brought, called what the
        # posting is called.
        with self.store.transaction(owner) as transaction:
            listed = Subscriptions(transaction).listed_posting(subscription_id, number)
            held = Library(transaction).sought(item_identity(owner, listed.posting.address))
        posting = listed.posting
        item = (
            held[0]
            if held
            else self.intake.begin_address(
                owner,
                Subscribed(url=posting.address, called=posting.title, subscription=subscription_id),
            )
        )
        admitted = listed.model_copy(update={"admission": Admitted(item=item.id)})
        with self.store.transaction(owner) as transaction:
            Subscriptions(transaction).keep_admission(subscription_id, admitted)
        logger.info(
            "posting %d of subscription %s is admitted as item %s", number, subscription_id, item.id
        )

    # The operations a reader asks for answer the subscription or the posting as the operation
    # left it, read with the turn still held, before a poll it began can settle.

    def subscribe(self, owner: str, draft: SubscriptionDraft) -> CountedSubscription:
        # The feed the address leads to is found and read, and a subscription to it kept that
        # follows it in the way the draft gives and lists every posting the feed holds, the
        # newest of them, as many as the draft says, waiting to be admitted; it is placed in
        # the draft's folder with it, or not kept at all. A feed the owner is subscribed to
        # already is that subscription, unchanged and not polled. A folder that is not the
        # owner's is refused before the feed is looked for.
        if draft.folder is not None:
            with self.store.read_transaction(owner) as transaction:
                Folders(transaction).folder(draft.folder)
        counted, _ = self.keep_feed(owner, draft)
        return counted

    def import_feed(
        self, owner: str, address: str, group: str | None, page: PageRule | None = None
    ) -> bool:
        # Existing subscriptions keep their settings, including when discovery is offline.
        old = legacy_page(address) if page is None else None
        with self.store.read_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            if old and subscriptions.sought(item_identity(owner, address)):
                return False
            if old:
                address, page = old
            if page is not None:
                if subscriptions.matching_pages(subscribed_address(address), page, exact=True):
                    return False
            elif subscriptions.holds_address(address):
                return False
        _, added = self.keep_feed(
            owner,
            SubscriptionDraft(
                address=address, admit=0, page=page, way=Way.LISTS if page else Way.READS
            ),
            group,
            restoring=True,
        )
        return added

    def keep_feed(
        self,
        owner: str,
        draft: SubscriptionDraft,
        group: str | None = None,
        *,
        restoring: bool = False,
    ) -> tuple[CountedSubscription, bool]:
        address = subscribed_address(draft.address)
        # Recognise a supported route before discovery, and again if discovery
        # resolved an alias. All paths then share the same transactional check.
        page = (address, draft.page) if draft.page else legacy_page(address)
        if page is None:
            discovered = self.discovered(address, self.rsshub, routes=routes_asked_by(owner))
            page = legacy_page(discovered.address)
        if page is not None:
            site = page_link(page[0], "")
            if not site:
                raise UnreadableFeed("give a public web address")
            discovered = Discovered(
                address=site, fetched=program.read_page(site, page[1], browser=self.browser)
            )
        rule = page[1] if page else None
        feed = discovered.fetched.feed
        # The id follows from the owner and the feed's address, as an item's does from its own.
        subscription_id = item_identity(owner, discovered.address)
        with self.turn, self.store.write_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            if rule is not None:
                matches = subscriptions.matching_pages(discovered.address, rule, exact=restoring)
                if len(matches) > 1:
                    raise UnreadableFeed("this page has several lists; choose an existing list")
                if matches:
                    return subscriptions.counted(matches[0].id), False
                # A regular feed can share this URL. A backup can also contain
                # several distinct old lists at the URL, and in any order.
                identity = "page:" + discovered.address
                if restoring:
                    identity += "\n" + rule.model_dump_json()
                subscription_id = item_identity(owner, identity)
                # Editing an imported rule leaves the original ID attached to
                # its history. An older backup may still need that first rule.
                copy = 0
                while subscriptions.sought(subscription_id):
                    copy += 1
                    subscription_id = item_identity(owner, f"{identity}\n{copy}")
            added = rule is not None or not subscriptions.sought(subscription_id)
            if added:
                now = self.clock()
                subscriptions.keep(
                    Subscription(
                        id=subscription_id,
                        address=draft.address if rule is None else discovered.address,
                        page=rule,
                        feed=discovered.address,
                        title=feed.title,
                        site=feed.site,
                        added=now,
                        follows=Follows.LISTS if restoring and rule else Follows(draft.way),
                        poll=PollSettled(
                            at=now, found=len(first_of_each_key(feed)), due=now + self.interval
                        ),
                        validators=discovered.fetched.validators,
                    )
                )
                subscriptions.list_feed(subscription_id, feed, draft.admit, now)
                folders = Folders(transaction)
                folder = draft.folder
                if group is not None:
                    folder = folders.id_named(group)
                    if folder is None:
                        folder = folders.make(FolderDraft(name=group), now).id
                if folder is not None:
                    folders.place(Placing(folder=folder, subscriptions=[subscription_id]))
            return subscriptions.counted(subscription_id), added

    def change_page(self, owner: str, subscription_id: str, rule: PageRule) -> CountedSubscription:
        with self.store.read_transaction(owner) as transaction:
            before = Subscriptions(transaction).subscription(subscription_id)
        if before.page is None:
            raise UnreadableFeed("this subscription does not follow a web page")
        feed = program.read_page(before.address, rule, browser=self.browser).feed
        with self.turn, self.store.write_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            current = subscriptions.subscription(subscription_id)
            if (
                current.added != before.added
                or current.page != before.page
                or isinstance(current.poll, PollUnderway)
            ):
                raise UnreadableFeed("the subscription has changed or is being checked; try again")
            if current.page != rule and subscriptions.matching_pages(
                current.address, rule, exact=True
            ):
                raise UnreadableFeed("this list is already followed on another subscription")
            now = self.clock()
            # Editing the list can expose a whole archive. List those entries
            # without queuing them for automatic reading.
            found = subscriptions.list_feed(subscription_id, feed, 0, now, page=True)
            settled = PollSettled(at=now, found=found, due=now + self.interval)
            subscriptions.keep(
                current.model_copy(
                    update={
                        "page": rule,
                        "title": feed.title,
                        "site": feed.site,
                        "poll": settled,
                        "validators": Validators(),
                    }
                )
            )
            return subscriptions.counted(subscription_id)

    def poll_now(self, owner: str, subscription_id: str) -> CountedSubscription:
        # A poll begins now, whenever the next was due and though the subscription be paused,
        # unless one is under way.
        with self.turn:
            with self.store.transaction(owner) as transaction:
                subscription = Subscriptions(transaction).subscription(subscription_id)
            if not isinstance(subscription.poll, PollUnderway):
                self.begin_poll(owner, subscription)
            with self.store.transaction(owner) as transaction:
                return Subscriptions(transaction).counted(subscription_id)

    def follow(self, owner: str, subscription_id: str, follows: Follows) -> CountedSubscription:
        with self.turn, self.store.write_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            subscription = subscriptions.subscription(subscription_id)
            subscriptions.follow(subscription, follows, self.clock())
            return subscriptions.counted(subscription_id)

    def pause(self, owner: str, subscription_id: str, paused: bool) -> CountedSubscription:
        with self.turn, self.store.write_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            subscription = subscriptions.subscription(subscription_id)
            subscriptions.pause(subscription, paused, self.clock())
            return subscriptions.counted(subscription_id)

    def choose_way(self, owner: str, subscription_id: str, way: Way) -> CountedSubscription:
        with self.turn, self.store.write_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            subscription = subscriptions.subscription(subscription_id)
            subscriptions.choose_way(subscription, way, self.clock())
            return subscriptions.counted(subscription_id)

    def unsubscribe(self, owner: str, subscription_id: str) -> None:
        # The items the subscription brought stay where it was, in its folder or in none.
        with self.turn, self.store.write_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            subscriptions.subscription(subscription_id)
            Folders(transaction).release(subscription_id)
            subscriptions.remove(subscription_id)

    def read_posting(self, owner: str, subscription_id: str, number: int) -> ShownPosting:
        # A posting is read at the reader's word: one that is not admitted, waits, or was
        # admitted as an item deleted for good since, is admitted now without waiting for its
        # turn, and one whose item's reading failed is read again with the origin the item has,
        # unless the item is in the trash. One whose item is being read, or is read, is left as
        # it stands.
        with self.turn:
            with self.store.transaction(owner) as transaction:
                admission = (
                    Subscriptions(transaction).listed_posting(subscription_id, number).admission
                )
                failed = (
                    isinstance(admission, Admitted)
                    and isinstance(
                        Library(transaction).item(admission.item).reading.attempt, Failed
                    )
                    and not Marks(transaction).is_trashed(admission.item)
                )
            match admission:
                case Unadmitted() | Awaited() | Deleted():
                    self.admit(owner, subscription_id, number)
                case Admitted(item=item_id) if failed:
                    self.intake.begin_again(owner, item_id)
            with self.store.transaction(owner) as transaction:
                return Subscriptions(transaction).shown(subscription_id, number)
