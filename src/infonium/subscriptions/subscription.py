import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

import idna
import sqlalchemy
from pydantic import AwareDatetime, BaseModel, Field, StrictBool, StringConstraints, model_validator
from sqlalchemy.dialects import sqlite

from infonium.announcement import Announcement
from infonium.document import Tagged
from infonium.library import (
    SEEN_FORMAT,
    AcrossOwners,
    AttemptKind,
    NotInLibrary,
    OriginKind,
    OwnerTransaction,
    ReadingKind,
    SeenItem,
    attempt_kind,
    field_path,
    is_admin,
    item_identity,
    item_table,
    kept_document_id,
    media_type_table,
    metadata,
    origin_kind,
    publication_table,
    reading_kind,
    replacing_insert,
    seen_item,
    seen_table,
    timestamp_text,
)
from infonium.subscriptions.discovery import ROUTE_ADDRESS_PATTERN, RSSHUB_SCHEME, RoutesAsked
from infonium.subscriptions.feed import (
    ADDRESS_CHARACTERS,
    WEB_ADDRESS_PATTERN,
    Feed,
    Posting,
    UnreadableFeed,
)
from infonium.subscriptions.fetcher import Validators
from infonium.subscriptions.page_feed import LEGACY, PageRule, legacy_page
from infonium.subscriptions.page_links import link_key, page_link

# The most postings one poll admits to the library by itself, the newest ones; the others it
# finds are listed, for the reader to admit. A feed that renames all its postings at once
# looks, to a poll, like a feed of new postings.
MOST_ADMITTED_A_POLL = 10
# How many of its newest postings a new subscription admits unless its reader says otherwise.
ADMITTED_AT_FIRST = 3
# Stored with every body, as the library's tables do.
SUBSCRIPTION_FORMAT = 1
# Form 1 silently used the last update when the publication time was missing.
# Only a new copy from the feed or a saved article can confirm such a date.
POSTING_FORMAT = 2
RESUMPTION_FORMAT = 1
# The longest a feed whose polls fail waits for its next poll, however many failed in a row.
LONGEST_WAIT_AFTER_FAILURES = timedelta(days=1)
# What browsers and sites write before a feed's address: feed://host/path, or feed: and the
# whole address, as feed:https://host/path.
FEED_PREFIX = re.compile(r"^(?i:feed):")
# An address that names how it is reached, as https://, rsshub:// and mailto: do; one that
# names none is reached over HTTPS. A host followed by its port, as example.com:8080, names none,
# and neither does an address that begins with // and its host.
NAMED_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:(?!\d)")
ASSUMED_SCHEME = "https://"
HOST_FOLLOWS = "//"
# Where a web address's scheme ends, what ends the part that names its user, its host and its
# port, and what parts the host from a user before it and from a port after it.
SCHEME_END = "://"
AUTHORITY_END = re.compile(r"[/?#]")
USER_END = "@"
PORT_START = ":"
NO_FEED_ADDRESS = (
    "{address} is neither a web address (http:// or https://) nor a route of RSSHub"
    f" ({RSSHUB_SCHEME}…)"
)
# Times that a query compares are kept as whole microseconds since this instant, which order
# as the times do whatever their zone.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)

PostingNumber = Annotated[
    int,
    Field(
        ge=1,
        description=(
            "The place of a posting among the postings of its subscription, counted from 1 in"
            " the order the subscription came to list them: of two postings, the one with the"
            " higher number is the newer."
        ),
    ),
]


class Follows(StrEnum):
    # How a subscription follows its feed: it polls it and admits what is new, polls it and
    # only lists what is new, or does not poll it.
    READS = "reads"
    LISTS = "lists"
    PAUSED = "paused"


class Way(StrEnum):
    # The ways a subscription follows its feed while it is not paused, one of which a paused
    # subscription resumes with.
    READS = Follows.READS.value
    LISTS = Follows.LISTS.value


FeedAddress = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=ADDRESS_CHARACTERS)
]


class SubscriptionDraft(BaseModel):
    # What a reader subscribes to: an address, of a feed, of a page, a show or a channel that
    # leads to one, or of a route of RSSHub (rsshub://), and how many of the newest postings
    # the feed lists now are admitted to the library at once. The others are listed. A new
    # subscription follows its feed in the way given, and is placed in the folder given, none
    # being its reader's own; one the reader has already stays as it is.
    address: FeedAddress
    page: PageRule | None = None
    admit: Annotated[int, Field(ge=0, le=MOST_ADMITTED_A_POLL)] = ADMITTED_AT_FIRST
    way: Way = Way.READS
    folder: str | None = None


class FollowsChoice(BaseModel):
    follows: Follows


class PauseChoice(BaseModel):
    # Pauses a subscription, or resumes it.
    paused: StrictBool


class WayChoice(BaseModel):
    way: Way


class PollKind(StrEnum):
    UNDERWAY = "underway"
    SETTLED = "settled"
    FAILED = "failed"


class PollUnderway(Tagged):
    # A poll waits its turn or runs. The failures are the polls that failed in a row before it.
    kind: Literal[PollKind.UNDERWAY] = PollKind.UNDERWAY
    failures: Annotated[int, Field(ge=0)]


class PollSettled(Tagged):
    # The last poll read the feed: when, how many postings it found that the subscription had
    # not listed, and when the next poll is due.
    kind: Literal[PollKind.SETTLED] = PollKind.SETTLED
    at: AwareDatetime
    found: Annotated[int, Field(ge=0)]
    due: AwareDatetime


class PollFailed(Tagged):
    # The last poll failed: when, why, how many polls have failed in a row with it, and when
    # the next is due, which is later the more have failed.
    kind: Literal[PollKind.FAILED] = PollKind.FAILED
    at: AwareDatetime
    reason: str
    failures: Annotated[int, Field(ge=1)]
    due: AwareDatetime


# How the latest poll of a subscription stands. A subscription that is paused keeps the time
# its next poll was due, and is not polled then.
Poll = Annotated[PollUnderway | PollSettled | PollFailed, Field(discriminator="kind")]


class AdmissionKind(StrEnum):
    UNADMITTED = "unadmitted"
    AWAITED = "awaited"
    ADMITTED = "admitted"
    DELETED = "deleted"


class Unadmitted(Tagged):
    # The posting is listed, and nothing of it is in the library.
    kind: Literal[AdmissionKind.UNADMITTED] = AdmissionKind.UNADMITTED


class Awaited(Tagged):
    # The posting waits to be handed to the library, since the time given: the postings that
    # subscriptions bring are read one at a time.
    kind: Literal[AdmissionKind.AWAITED] = AdmissionKind.AWAITED
    since: AwareDatetime


class Admitted(Tagged):
    # The posting was handed to the library as the item named. How its reading stands is the
    # item's to tell.
    kind: Literal[AdmissionKind.ADMITTED] = AdmissionKind.ADMITTED
    item: str


class Deleted(Tagged):
    # The posting was admitted as an item that its reader has since deleted for good, or names
    # the address of one: nothing of the item is in the library, and the posting is not admitted
    # again unless its reader asks for it to be read.
    kind: Literal[AdmissionKind.DELETED] = AdmissionKind.DELETED


# What has come of admitting a posting to the library.
Admission = Annotated[Unadmitted | Awaited | Admitted | Deleted, Field(discriminator="kind")]

# The subscriptions of every owner. The column scheduled says when the schedule is to poll a
# subscription next, and is empty while it is paused or a poll of it is under way.
subscription_table = sqlalchemy.Table(
    "subscription",
    metadata,
    sqlalchemy.Column("id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("scheduled", sqlalchemy.Integer, index=True),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)
# The postings that each subscription lists, by their numbers, each key of its feed once. The
# columns beside the body say, of a posting that waits to be admitted, since when, and of one
# that was admitted, as which item.
posting_table = sqlalchemy.Table(
    "posting",
    metadata,
    sqlalchemy.Column(
        "subscription_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(subscription_table.c.id),
        primary_key=True,
    ),
    sqlalchemy.Column("number", sqlalchemy.Integer, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("key", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("awaited", sqlalchemy.Integer),
    sqlalchemy.Column("item_id", sqlalchemy.String, sqlalchemy.ForeignKey(item_table.c.id)),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
    sqlalchemy.UniqueConstraint("subscription_id", "key"),
    # A subscription's postings counted, and its admitted ones found, from the index alone.
    sqlalchemy.Index("posting_item", "subscription_id", "owner", "item_id"),
)
# The postings that wait, in the order they are admitted.
sqlalchemy.Index("posting_awaited", posting_table.c.awaited, posting_table.c.number.desc())
# The way a paused subscription resumes with, in a row beside its own: written as it is paused,
# with the way it had, changed as a way is chosen while it is paused, and gone as it resumes or
# is removed. Its own row keeps that it is paused, so that a service before this row still reads
# it as paused. A subscription paused before ways were kept has none, and resumes listing what is
# new, which reads nothing by itself. The library's file refuses a row of a subscription it does
# not hold, and the removal of a subscription that has its row.
resumption_table = sqlalchemy.Table(
    "resumption",
    metadata,
    sqlalchemy.Column(
        "subscription_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(subscription_table.c.id),
        primary_key=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("way", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)
# The way a paused subscription resumes with where none was kept.
UNKEPT_WAY = Way.LISTS


class Subscription(BaseModel):
    # A subscription as it is kept: the address its reader gave, the feed that address led to,
    # what the feed calls itself and the site it says it belongs to, when it was added, how it
    # follows the feed, how its latest poll stands, and where its fetcher stopped.
    id: str
    address: str
    feed: str
    title: str
    site: str | None
    added: AwareDatetime
    follows: Follows
    poll: Poll
    validators: Validators
    page: PageRule | None = Field(default=None, exclude_if=lambda rule: rule is None)

    @model_validator(mode="after")
    def read_old_page(self) -> Self:
        # Keep the address the old id derives from in feed. The first write
        # persists the page rule without touching placements or posting numbers.
        if self.page is None and (old := legacy_page(self.feed)):
            self.address, self.page = old
        return self


class CountedSubscription(BaseModel):
    # A subscription, with how many postings it lists and how many items they stand for that a
    # subscription brought, whichever it was, that are read, and that their reader has not seen;
    # and, while it is paused, the way it resumes with.
    subscription: Subscription
    postings: int
    unseen: int
    resumes: Way | None


class ListedPosting(BaseModel):
    # A posting as its subscription lists it: its number, the posting as the feed listed it
    # when it was first found, and what has come of admitting it.
    number: PostingNumber
    posting: Posting
    admission: Admission


class HeldItem(Tagged):
    # The posting was admitted as this item, as the library holds it now.
    kind: Literal[AdmissionKind.ADMITTED] = AdmissionKind.ADMITTED
    item: SeenItem


class ShownPosting(BaseModel):
    # A posting as a reader is shown it: one that was admitted, with its item.
    number: PostingNumber
    posting: Posting
    admission: Annotated[Unadmitted | Awaited | HeldItem | Deleted, Field(discriminator="kind")]


class OwnedSubscription(BaseModel):
    # A subscription of any owner's, as the schedule finds it.
    owner: str
    subscription: Subscription


class AwaitedPosting(BaseModel):
    # A posting of any owner's that waits to be admitted.
    owner: str
    subscription_id: str
    number: PostingNumber


def missing_subscription(subscription_id: str) -> NotInLibrary:
    return NotInLibrary(f"subscription {subscription_id} is not in the library")


def missing_posting(subscription_id: str, number: int) -> NotInLibrary:
    return NotInLibrary(f"subscription {subscription_id} lists no posting {number}")


def instant_order(instant: datetime) -> int:
    return (instant - EPOCH) // MICROSECOND


def named_host(web_address: str) -> str:
    # The host a web address names, without the user it may name before it and the port after
    # it; nothing where it names none, as https:///path, https://:8080/path and
    # https://user@/path do.
    authority = AUTHORITY_END.split(web_address.partition(SCHEME_END)[2], maxsplit=1)[0]
    return authority.rpartition(USER_END)[2].partition(PORT_START)[0]


def subscribed_address(address: str) -> str:
    # The address that is looked into for a feed, for the one a reader gave: the web address
    # that one written for a feed (feed:) stands for, and reached over HTTPS where it names no
    # scheme. One that is then neither a web address that names its host nor a route of RSSHub
    # leads to no feed, and nothing is fetched.
    unwrapped = FEED_PREFIX.sub("", address, count=1)
    named = (
        unwrapped
        if NAMED_SCHEME.match(unwrapped)
        else f"{ASSUMED_SCHEME}{unwrapped.removeprefix(HOST_FOLLOWS)}"
    )
    is_web_address = bool(re.fullmatch(WEB_ADDRESS_PATTERN, named)) and bool(named_host(named))
    # A route's scheme is told in any case, as the discovery tells it.
    if not is_web_address and not re.fullmatch(ROUTE_ADDRESS_PATTERN, named, re.IGNORECASE):
        raise UnreadableFeed(NO_FEED_ADDRESS.format(address=address))
    # An address that cannot be split into its parts, as one whose host holds the fullwidth
    # colon or slash a Chinese input method types (U+FF1A, U+FF0F), is no address to look into.
    # Reject malformed ASCII IDNA labels before a client or the resolver tries to interpret them.
    try:
        parts = urlsplit(named)
        host = (parts.hostname or "") if is_web_address else ""
        for label in host.split("."):
            if label.startswith("xn--"):
                idna.decode(label)
    except ValueError as failure:
        raise UnreadableFeed(NO_FEED_ADDRESS.format(address=address)) from failure
    return named


def routes_asked_by(owner: str) -> RoutesAsked:
    # The admin may subscribe to every route of RSSHub, and every other account to those that
    # name no site's address.
    return RoutesAsked.EVERY if is_admin(owner) else RoutesAsked.NAMING_NO_HOST


def first_of_each_key(feed: Feed) -> list[Posting]:
    # The postings of a feed in its order, each key where the feed first lists it: a feed is
    # another site's text, and may list a key twice.
    firsts: dict[str, Posting] = {}
    for posting in feed.postings:
        firsts.setdefault(posting.key, posting)
    return list(firsts.values())


def admission_anew(
    posting: Posting, place: int, awaited: int, since: datetime, held: Mapping[str, str]
) -> Admission:
    # What has come of a posting when its subscription comes to list it, at its place among
    # the new ones, the newest first: one whose address the library holds an item of already
    # is admitted as that item, and nothing is read for it; of the others, the first as many
    # as are awaited wait.
    if posting.key in held:
        return Admitted(item=held[posting.key])
    return Awaited(since=since) if place < awaited else Unadmitted()


def listed_anew(
    postings: list[Posting], highest: int, awaited: int, since: datetime, held: Mapping[str, str]
) -> list[ListedPosting]:
    # Postings that a subscription comes to list, in the order the feed lists them, numbered on
    # from the highest number it lists so that the first the feed lists gets the highest. The
    # newest of them, as many as are awaited, wait to be admitted from the time given, but for
    # those the library holds already, by their keys, which are admitted as the items it holds.
    return [
        ListedPosting(
            number=highest + len(postings) - place,
            posting=posting,
            admission=admission_anew(posting, place, awaited, since, held),
        )
        for place, posting in enumerate(postings)
    ]


def failures_in_a_row(poll: Poll) -> int:
    # How many polls have failed in a row, up to the latest that ended.
    match poll:
        case PollFailed(failures=failures) | PollUnderway(failures=failures):
            return failures
        case _:
            return 0


def wait_after_failures(interval: timedelta, failures: int) -> timedelta:
    # The next poll is due one interval after the first failure in a row, two after the
    # second, four after the third and so on, a day at most.
    wait = min(interval, LONGEST_WAIT_AFTER_FAILURES)
    for _ in range(failures - 1):
        wait = min(wait * 2, LONGEST_WAIT_AFTER_FAILURES)
    return wait


def poll_failed(underway: Poll, at: datetime, reason: str, interval: timedelta) -> PollFailed:
    # The poll under way failed, one more in a row.
    failures = failures_in_a_row(underway) + 1
    return PollFailed(
        at=at, reason=reason, failures=failures, due=at + wait_after_failures(interval, failures)
    )


def followed(subscription: Subscription, follows: Follows, now: datetime) -> Subscription:
    # A subscription set to follow its feed as given. One that was paused and is set to poll
    # has its next poll due at once, unless one is under way.
    unpaused = subscription.follows is Follows.PAUSED and follows is not Follows.PAUSED
    match subscription.poll:
        case PollSettled() | PollFailed() as poll if unpaused:
            due_now = poll.model_copy(update={"due": now})
            return subscription.model_copy(update={"follows": follows, "poll": due_now})
        case _:
            return subscription.model_copy(update={"follows": follows})


def resuming_way(subscription: Subscription, kept: str | None) -> Way | None:
    # The way a subscription resumes with, by the way kept for it: none while it is not paused,
    # and where none was kept, listing what is new.
    if subscription.follows is not Follows.PAUSED:
        return None
    return UNKEPT_WAY if kept is None else Way(kept)


def scheduled(subscription: Subscription) -> int | None:
    # When the schedule is to poll the subscription next: when its next poll is due, unless it
    # is paused or a poll of it is under way.
    match subscription.poll:
        case PollSettled(due=due) | PollFailed(due=due) if (
            subscription.follows is not Follows.PAUSED
        ):
            return instant_order(due)
        case _:
            return None


def subscription_row(
    subscription: Subscription, owner: str
) -> dict[sqlalchemy.Column[Any], str | int | None]:
    return {
        subscription_table.c.id: subscription.id,
        subscription_table.c.owner: owner,
        subscription_table.c.scheduled: scheduled(subscription),
        subscription_table.c.format: SUBSCRIPTION_FORMAT,
        subscription_table.c.body: subscription.model_dump_json(),
    }


def posting_row(
    subscription_id: str, owner: str, listed: ListedPosting
) -> dict[str, str | int | None]:
    admission = listed.admission
    return {
        posting_table.c.subscription_id.name: subscription_id,
        posting_table.c.number.name: listed.number,
        posting_table.c.owner.name: owner,
        posting_table.c.key.name: listed.posting.key,
        posting_table.c.awaited.name: (
            instant_order(admission.since) if isinstance(admission, Awaited) else None
        ),
        posting_table.c.item_id.name: admission.item if isinstance(admission, Admitted) else None,
        posting_table.c.format.name: POSTING_FORMAT,
        posting_table.c.body.name: listed.model_dump_json(),
    }


def kept_listing(body: str, version: int) -> ListedPosting:
    listed = ListedPosting.model_validate_json(body)
    if version < POSTING_FORMAT:
        listed.posting.published = None
    return listed


def shown_posting(
    body: str, version: int, item: str | None, seen: str | None, noted: str | None, day: date | None
) -> ShownPosting:
    # A posting as it is kept, and, of one that was admitted, its item as it is kept with when
    # it was seen and the media type noted of the document it holds.
    listed = kept_listing(body, version)
    if listed.posting.published is None:
        listed.posting.published = day
    match listed.admission:
        case Admitted() if item is not None:
            admission: Unadmitted | Awaited | HeldItem | Deleted = HeldItem(
                item=seen_item(item, seen, noted)
            )
        case Admitted(item=item_id):
            raise NotInLibrary(f"item {item_id}, which a posting was admitted as, is missing")
        case Unadmitted() | Awaited() | Deleted() as unheld:
            admission = unheld
    return ShownPosting(number=listed.number, posting=listed.posting, admission=admission)


PUBLICATION_PATH = field_path((ListedPosting, "posting"), (Posting, "published"))
poll_kind = sqlalchemy.func.json_extract(
    subscription_table.c.body, field_path((Subscription, "poll"), (PollUnderway, "kind"))
)
posting_address = sqlalchemy.func.json_extract(
    posting_table.c.body, field_path((ListedPosting, "posting"), (Posting, "address"))
)


class Subscriptions:
    # The subscriptions of one owner and the postings they list, read and written in one
    # transaction.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner

    def sought(self, subscription_id: str) -> list[Subscription]:
        # The subscription of this id when the owner has it, and nothing when they do not.
        bodies = self.connection.execute(
            sqlalchemy.select(subscription_table.c.body).where(
                subscription_table.c.owner == self.owner,
                subscription_table.c.id == subscription_id,
            )
        ).scalars()
        return [Subscription.model_validate_json(body) for body in bodies]

    def page_at(self, address: str, rule: PageRule | None = None) -> Subscription | None:
        matches = self.matching_pages(address, rule)
        return matches[0] if len(matches) == 1 else None

    def matching_pages(
        self, address: str, rule: PageRule | None, *, exact: bool = False
    ) -> list[Subscription]:
        # Adding follows one list per page. Restoring OPML must also distinguish
        # older subscriptions to different lists on the same page.
        site = page_link(address, "")
        if not site:
            return []
        key = link_key(site)
        body_column = subscription_table.c.body
        stored = sqlalchemy.func.json_extract(body_column, field_path((Subscription, "address")))
        feed = sqlalchemy.func.json_extract(body_column, field_path((Subscription, "feed")))
        bodies = self.connection.execute(
            sqlalchemy.select(body_column).where(
                subscription_table.c.owner == self.owner,
                # Select old rows with either case of an escaped byte, then
                # compare case-sensitive paths and queries below.
                (stored.collate("NOCASE") == site) | feed.startswith(LEGACY),
            )
        ).scalars()
        other: list[Subscription] = []
        for body in bodies:
            subscription = Subscription.model_validate_json(body)
            if subscription.page is not None and link_key(subscription.address) == key:
                if subscription.page == rule:
                    return [subscription]
                if not exact:
                    other.append(subscription)
        return other

    def holds_address(self, address: str) -> bool:
        # An OPML file may name the original address or the resolved feed, even while its
        # publisher is unavailable. The latter determines the subscription's id.
        original = sqlalchemy.func.json_extract(
            subscription_table.c.body, field_path((Subscription, "address"))
        )
        return self.connection.execute(
            sqlalchemy.select(
                sqlalchemy.exists().where(
                    subscription_table.c.owner == self.owner,
                    (subscription_table.c.id == item_identity(self.owner, address))
                    | (
                        (original == address)
                        & sqlalchemy.func.json_extract(
                            subscription_table.c.body, field_path((Subscription, "page"))
                        ).is_(None)
                    ),
                )
            )
        ).scalar_one()

    def subscription(self, subscription_id: str) -> Subscription:
        found = self.sought(subscription_id)
        if not found:
            raise missing_subscription(subscription_id)
        return found[0]

    def keep(self, subscription: Subscription) -> None:
        self.connection.execute(
            replacing_insert(subscription_table, subscription_row(subscription, self.owner))
        )

    def kept_way(self, subscription_id: str) -> str | None:
        return self.connection.execute(
            sqlalchemy.select(resumption_table.c.way).where(
                resumption_table.c.owner == self.owner,
                resumption_table.c.subscription_id == subscription_id,
            )
        ).scalar_one_or_none()

    def keep_resumption(self, subscription_id: str, way: Way) -> None:
        self.connection.execute(
            replacing_insert(
                resumption_table,
                {
                    resumption_table.c.subscription_id: subscription_id,
                    resumption_table.c.owner: self.owner,
                    resumption_table.c.way: way.value,
                    resumption_table.c.format: RESUMPTION_FORMAT,
                },
            )
        )

    def remove_resumption(self, subscription_id: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(resumption_table).where(
                resumption_table.c.owner == self.owner,
                resumption_table.c.subscription_id == subscription_id,
            )
        )

    def follow(self, subscription: Subscription, follows: Follows, now: datetime) -> None:
        # The subscription follows its feed as given from now on. Pausing it keeps the way it
        # had, which it resumes with, and pausing a paused one keeps the way kept; a way resumes
        # a paused one with that way, and the way kept goes.
        if follows is not Follows.PAUSED:
            self.remove_resumption(subscription.id)
        elif subscription.follows is not Follows.PAUSED:
            self.keep_resumption(subscription.id, Way(subscription.follows))
        self.keep(followed(subscription, follows, now))

    def pause(self, subscription: Subscription, paused: bool, now: datetime) -> None:
        # The subscription is paused, keeping the way it had, or resumed with the way kept. One
        # paused already, or following its feed already, stays as it is.
        if paused:
            self.follow(subscription, Follows.PAUSED, now)
            return
        resumes = resuming_way(subscription, self.kept_way(subscription.id))
        if resumes is not None:
            self.follow(subscription, Follows(resumes), now)

    def choose_way(self, subscription: Subscription, way: Way, now: datetime) -> None:
        # A paused subscription stays paused and resumes with the way chosen; any other follows
        # its feed in that way from now on.
        if subscription.follows is Follows.PAUSED:
            self.keep_resumption(subscription.id, way)
        else:
            self.follow(subscription, Follows(way), now)

    def every_counted(self, *where: sqlalchemy.ColumnElement[bool]) -> list[CountedSubscription]:
        # The owner's subscriptions, or those that the conditions hold of, with their counts and
        # the way each paused one resumes with, the one added last first, in one query.
        listed = (
            sqlalchemy.select(sqlalchemy.func.count())
            .where(
                posting_table.c.owner == self.owner,
                posting_table.c.subscription_id == subscription_table.c.id,
            )
            .scalar_subquery()
        )
        unseen = self.unseen_of(
            subscription_table.c.id,
            sqlalchemy.func.count(sqlalchemy.distinct(posting_table.c.item_id)),
        ).scalar_subquery()
        rows = self.connection.execute(
            sqlalchemy.select(subscription_table.c.body, listed, unseen, resumption_table.c.way)
            .select_from(
                subscription_table.outerjoin(
                    resumption_table,
                    sqlalchemy.and_(
                        resumption_table.c.subscription_id == subscription_table.c.id,
                        resumption_table.c.owner == self.owner,
                    ),
                )
            )
            .where(subscription_table.c.owner == self.owner, *where)
        ).all()
        counted = []
        for body, postings, new, kept in rows:
            subscription = Subscription.model_validate_json(body)
            counted.append(
                CountedSubscription(
                    subscription=subscription,
                    postings=postings,
                    unseen=new,
                    resumes=resuming_way(subscription, kept),
                )
            )
        return sorted(counted, key=lambda each: each.subscription.added, reverse=True)

    def unseen_of(
        self,
        subscription_id: sqlalchemy.ColumnElement[str] | str,
        column: sqlalchemy.ColumnElement[Any],
    ) -> sqlalchemy.Select[tuple[Any]]:
        # Of the items a subscription's postings stand for, those that a subscription brought,
        # whichever it was, that are read and that the reader has not seen: what its count of
        # unseen counts, and what its unseen items are.
        return (
            sqlalchemy.select(column)
            .select_from(posting_table)
            .join(item_table, item_table.c.id == posting_table.c.item_id)
            .outerjoin(seen_table, seen_table.c.item_id == posting_table.c.item_id)
            .where(
                posting_table.c.owner == self.owner,
                posting_table.c.subscription_id == subscription_id,
                posting_table.c.item_id.is_not(None),
                item_table.c.owner == self.owner,
                origin_kind == OriginKind.SUBSCRIBED,
                reading_kind == ReadingKind.READ,
                seen_table.c.item_id.is_(None),
            )
        )

    def unseen_items(self, subscription_id: str) -> list[str]:
        # The ids of the items the subscription's count of unseen counts, each once.
        self.subscription(subscription_id)
        return list(
            self.connection.execute(
                self.unseen_of(subscription_id, posting_table.c.item_id)
                .distinct()
                .order_by(posting_table.c.item_id)
            ).scalars()
        )

    def unseen_dates(self, subscription_id: str) -> dict[str, date | None]:
        # Each new item once, in the same subscription as the full list. Where
        # several postings share an item, use the one displayed first.
        self.subscription(subscription_id)
        columns = posting_table.c
        query = (
            self.unseen_of(subscription_id, columns.item_id)
            .add_columns(columns.body, columns.format, publication_table.c.day)
            .outerjoin(
                publication_table,
                (publication_table.c.owner == self.owner)
                & (publication_table.c.document_id == kept_document_id),
            )
            .order_by(columns.number.desc())
        )
        dates: dict[str, date | None] = {}
        for item_id, body, version, day in self.connection.execute(query):
            if item_id not in dates:
                dates[item_id] = kept_listing(body, version).posting.published or day
        return dates

    def counted(self, subscription_id: str) -> CountedSubscription:
        found = self.every_counted(subscription_table.c.id == subscription_id)
        if not found:
            raise missing_subscription(subscription_id)
        return found[0]

    def of_subscription(self, subscription_id: str) -> list[sqlalchemy.ColumnElement[bool]]:
        return [
            posting_table.c.owner == self.owner,
            posting_table.c.subscription_id == subscription_id,
        ]

    def confirm_dates(self, subscription_id: str, postings: list[Posting], page: bool) -> None:
        # A later check may supply a publication date, including after a change
        # of page rule. No other field, numbering or admission changes with it.
        dated = {p.key: p for p in postings if p.published is not None}
        if not dated:
            return
        columns = posting_table.c
        by_link = {link_key(p.address): p for p in dated.values()} if page else {}
        missing = sqlalchemy.select(columns.number, columns.key, posting_address).where(
            *self.of_subscription(subscription_id),
            (columns.format < POSTING_FORMAT)
            | sqlalchemy.func.json_extract(columns.body, PUBLICATION_PATH).is_(None),
        )
        if not page:
            missing = missing.where(columns.key.in_(dated))
        for number, key, address in self.connection.execute(missing).all():
            if page:
                match = by_link.get(link_key(page_link(address, "") or address))
            else:
                match = dated.get(key)
                if match is not None and match.address != address:
                    continue
            if match is not None and match.published is not None:
                self.connection.execute(
                    sqlalchemy.update(posting_table)
                    .where(*self.of_subscription(subscription_id), columns.number == number)
                    .values(
                        format=POSTING_FORMAT,
                        body=sqlalchemy.func.json_set(
                            columns.body, PUBLICATION_PATH, match.published.isoformat()
                        ),
                    )
                )

    def list_feed(
        self, subscription_id: str, feed: Feed, awaited: int, since: datetime, *, page: bool = False
    ) -> int:
        # The feed's postings that the subscription does not list yet are listed, the newest of
        # them, as many as are awaited, waiting to be admitted from the time given; how many
        # they are. One whose address the library holds an item of is listed as that item. A
        # posting listed already keeps its identity and any confirmed publication date.
        listed = self.of_subscription(subscription_id)
        known = set(
            self.connection.execute(sqlalchemy.select(posting_table.c.key).where(*listed)).scalars()
        )
        if page:
            # Older RSSHub entries may have a GUID unrelated to the article URL.
            # Their keys, read status and item links survive.
            address = sqlalchemy.func.json_extract(
                posting_table.c.body, field_path((ListedPosting, "posting"), (Posting, "address"))
            )
            # Compare both sides in the spelling used by the page extractor.
            # RSS can keep a fragment, a default port or an unescaped path.
            previous = self.connection.execute(sqlalchemy.select(address).where(*listed)).scalars()
            known.update(link_key(page_link(url, "") or url) for url in previous)
        highest = self.connection.execute(
            sqlalchemy.select(
                sqlalchemy.func.coalesce(sqlalchemy.func.max(posting_table.c.number), 0)
            ).where(*listed)
        ).scalar_one()
        postings = first_of_each_key(feed)
        if known:
            self.confirm_dates(subscription_id, postings, page)
        new = [
            posting
            for posting in postings
            if posting.key not in known and (not page or link_key(posting.address) not in known)
        ]
        if new:
            # The item each new posting would be, by its address, and which of those the
            # library holds: a posting of something the reader has already is that item.
            items = {posting.key: item_identity(self.owner, posting.address) for posting in new}
            in_library = set(
                self.connection.execute(
                    sqlalchemy.select(item_table.c.id).where(
                        item_table.c.owner == self.owner, item_table.c.id.in_(items.values())
                    )
                ).scalars()
            )
            held = {key: item for key, item in items.items() if item in in_library}
            self.connection.execute(
                sqlalchemy.insert(posting_table),
                [
                    posting_row(subscription_id, self.owner, posting)
                    for posting in listed_anew(new, highest, awaited, since, held)
                ],
            )
        return len(new)

    def listed_posting(self, subscription_id: str, number: int) -> ListedPosting:
        row = self.connection.execute(
            sqlalchemy.select(posting_table.c.body, posting_table.c.format).where(
                *self.of_subscription(subscription_id), posting_table.c.number == number
            )
        ).one_or_none()
        if row is None:
            raise missing_posting(subscription_id, number)
        return kept_listing(*row)

    def announcements(self, subscription_id: str, address: str) -> list[Announcement]:
        # What a subscription tells of the recording a posting of its is read at: the posting's
        # title and description, and the title of the feed. Nothing once the subscription was
        # removed.
        rows = self.connection.execute(
            sqlalchemy.select(subscription_table.c.body, posting_table.c.body)
            .join(subscription_table, subscription_table.c.id == posting_table.c.subscription_id)
            .where(*self.of_subscription(subscription_id), posting_address == address)
            .order_by(posting_table.c.number.desc())
        ).all()
        told = [
            (
                Subscription.model_validate_json(subscription),
                ListedPosting.model_validate_json(listed).posting,
            )
            for subscription, listed in rows
        ]
        return [
            Announcement(
                title=posting.title, channel=subscription.title, description=posting.description
            )
            for subscription, posting in told
        ]

    def keep_admission(self, subscription_id: str, listed: ListedPosting) -> None:
        row = posting_row(subscription_id, self.owner, listed)
        changed = (
            posting_table.c.awaited,
            posting_table.c.item_id,
            posting_table.c.format,
            posting_table.c.body,
        )
        self.connection.execute(
            sqlalchemy.update(posting_table)
            .where(*self.of_subscription(subscription_id), posting_table.c.number == listed.number)
            .values({column: row[column.name] for column in changed})
        )

    def forget_item(self, item_id: str, addresses: list[str]) -> None:
        # The owner's postings that were admitted as an item deleted for good, or that name one
        # of the addresses it was read from, are its no longer: they say it was deleted, and
        # wait for nothing.
        rows = self.connection.execute(
            sqlalchemy.select(
                posting_table.c.subscription_id, posting_table.c.body, posting_table.c.format
            ).where(
                posting_table.c.owner == self.owner,
                sqlalchemy.or_(posting_table.c.item_id == item_id, posting_address.in_(addresses)),
            )
        ).all()
        for subscription_id, body, version in rows:
            listed = kept_listing(body, version)
            self.keep_admission(subscription_id, listed.model_copy(update={"admission": Deleted()}))

    def shown_postings(
        self, subscription_id: str, limit: int, *where: sqlalchemy.ColumnElement[bool]
    ) -> list[ShownPosting]:
        # The postings that the conditions hold of, the newest first, with the items of those
        # that were admitted, in one query.
        rows = self.connection.execute(
            sqlalchemy.select(
                posting_table.c.body,
                posting_table.c.format,
                item_table.c.body,
                seen_table.c.seen,
                media_type_table.c.media_type,
                publication_table.c.day,
            )
            .select_from(posting_table)
            .outerjoin(
                item_table,
                (item_table.c.id == posting_table.c.item_id) & (item_table.c.owner == self.owner),
            )
            .outerjoin(seen_table, seen_table.c.item_id == posting_table.c.item_id)
            .outerjoin(
                media_type_table,
                (media_type_table.c.owner == self.owner)
                & (media_type_table.c.document_id == kept_document_id),
            )
            .outerjoin(
                publication_table,
                (publication_table.c.owner == self.owner)
                & (publication_table.c.document_id == kept_document_id),
            )
            .where(*self.of_subscription(subscription_id), *where)
            .order_by(posting_table.c.number.desc())
            .limit(limit)
        ).all()
        return [shown_posting(*row) for row in rows]

    def page(self, subscription_id: str, before: int | None, limit: int) -> list[ShownPosting]:
        # The newest postings, or the newest of those below the number given.
        self.subscription(subscription_id)
        older = [] if before is None else [posting_table.c.number < before]
        return self.shown_postings(subscription_id, limit, *older)

    def shown(self, subscription_id: str, number: int) -> ShownPosting:
        found = self.shown_postings(subscription_id, 1, posting_table.c.number == number)
        if not found:
            raise missing_posting(subscription_id, number)
        return found[0]

    def see(self, subscription_id: str, at: datetime) -> None:
        # Every item of the subscription's postings that is read and not seen is seen now.
        self.subscription(subscription_id)
        read_items = (
            sqlalchemy.select(
                posting_table.c.item_id,
                sqlalchemy.literal(self.owner),
                sqlalchemy.literal(timestamp_text(at)),
                sqlalchemy.literal(SEEN_FORMAT),
            )
            .join(item_table, item_table.c.id == posting_table.c.item_id)
            .where(
                *self.of_subscription(subscription_id),
                posting_table.c.item_id.is_not(None),
                item_table.c.owner == self.owner,
                reading_kind == ReadingKind.READ,
            )
        )
        self.connection.execute(
            sqlite.insert(seen_table)
            .from_select(
                [seen_table.c.item_id, seen_table.c.owner, seen_table.c.seen, seen_table.c.format],
                read_items,
            )
            .on_conflict_do_nothing(index_elements=[seen_table.c.item_id])
        )

    def remove(self, subscription_id: str) -> None:
        # The subscription goes with the postings it lists and the way it resumes with; the items
        # they brought stay. It is removed only after `Folders.release`, in the same transaction:
        # the library's file refuses to remove a subscription that has its placement, and only
        # `release` takes the placements of their own from the items it brought where it is in no
        # folder.
        self.connection.execute(
            sqlalchemy.delete(posting_table).where(*self.of_subscription(subscription_id))
        )
        self.remove_resumption(subscription_id)
        removed = self.connection.execute(
            sqlalchemy.delete(subscription_table).where(
                subscription_table.c.owner == self.owner,
                subscription_table.c.id == subscription_id,
            )
        )
        if removed.rowcount == 0:
            raise missing_subscription(subscription_id)


def owned_subscriptions(
    every_owner: AcrossOwners, *where: sqlalchemy.ColumnElement[bool]
) -> list[OwnedSubscription]:
    rows = every_owner.rows(
        sqlalchemy.select(subscription_table.c.owner, subscription_table.c.body).where(*where)
    )
    return [
        OwnedSubscription(owner=owner, subscription=Subscription.model_validate_json(body))
        for owner, body in rows
    ]


def due_subscriptions(every_owner: AcrossOwners, now: datetime) -> list[OwnedSubscription]:
    # Every owner's subscriptions that the schedule is to poll by the time given.
    return owned_subscriptions(every_owner, subscription_table.c.scheduled <= instant_order(now))


def underway_polls(every_owner: AcrossOwners) -> list[OwnedSubscription]:
    # Every owner's subscriptions whose poll is under way.
    return owned_subscriptions(every_owner, poll_kind == PollKind.UNDERWAY)


def longest_awaited(every_owner: AcrossOwners) -> list[AwaitedPosting]:
    # The posting of all owners' that has waited longest to be admitted, and of those that
    # have waited as long the one of the higher number; nothing while none waits.
    rows = every_owner.rows(
        sqlalchemy.select(
            posting_table.c.owner, posting_table.c.subscription_id, posting_table.c.number
        )
        .where(posting_table.c.awaited.is_not(None))
        .order_by(
            posting_table.c.awaited, posting_table.c.number.desc(), posting_table.c.subscription_id
        )
        .limit(1)
    )
    return [
        AwaitedPosting(owner=owner, subscription_id=subscription_id, number=number)
        for owner, subscription_id, number in rows
    ]


def is_subscribed_reading_underway(every_owner: AcrossOwners) -> bool:
    # Whether an item of anyone's that a subscription brought is being read.
    reading = every_owner.rows(
        sqlalchemy.select(
            sqlalchemy.exists().where(
                origin_kind == OriginKind.SUBSCRIBED, attempt_kind == AttemptKind.UNDERWAY
            )
        )
    )
    return bool(reading[0][0])
