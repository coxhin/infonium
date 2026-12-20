import mimetypes
import time
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import date, datetime
from email.message import Message
from enum import StrEnum
from pathlib import Path, PurePosixPath
from threading import Event, Lock, Thread
from typing import Annotated, Literal, Protocol
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import BaseModel, Field

from infonium import egress, intake, lineage, media, webpage
from infonium.document import (
    CONTENT_TYPE,
    HTML_MEDIA_TYPE,
    OVERDUE_SOURCE,
    PDF_MEDIA_TYPE,
    UNDECLARED,
    WORD_GAP,
    Paragraph,
    Tagged,
    ToldFailure,
    UnreadableSource,
    is_recording,
    word_count,
)
from infonium.library import LibraryStore, item_identity
from infonium.medialook import LookedRecording
from infonium.reasons import kept_reason
from infonium.subscriptions.discovery import (
    APPLE_PODCASTS_HOST,
    CHANNEL_ID,
    YOUTUBE_FEED,
    YOUTUBE_HOSTS,
    Discovered,
    RoutesAsked,
    is_found_by_address,
    is_route,
    named_by_address,
)
from infonium.subscriptions.feed import Posting, UnreadableFeed
from infonium.subscriptions.page_feed import PageRule, legacy_page
from infonium.subscriptions.pageview import PageGroup
from infonium.subscriptions.program import preview_page, read_page
from infonium.subscriptions.subscription import (
    Subscriptions,
    Way,
    first_of_each_key,
    routes_asked_by,
    subscribed_address,
)

# A look tells what an address is and keeps nothing: it sorts the address as the import sorts
# it, and finds a feed as subscribing finds one, by the same code. The longest a look takes in
# all. Its own fetch waits a moment longer, so that a page that does not answer is told by the
# look's time, as overdue, and not by the fetch's own wait; the look then ends the fetch.
LOOK_LIMIT_SECONDS = 15.0
FETCH_OUTLASTS_SECONDS = 1.0
# How many looks are under way at once, in all and of one owner, each counted until the work it
# began has ended, the work it left behind when it was given up or ran out of time among it. A
# look beyond either is not begun, and is answered at once that infonium is busy, so that looks
# hold neither the threads that answer every request nor the connections they leave behind. The
# add panel makes one look at a time, and gives it up before the next.
LOOKS_AT_ONCE = 8
LOOKS_AT_ONCE_OF_AN_OWNER = 3
# The head of a page that is read for its preview, which is extracted from it in the service's
# own process. Its cost grows with the page: a page of 256 KiB of links took 2.8 seconds with
# the marks beside headings looked for as they were before the look, and an ordinary article is
# much less. A page that holds more is previewed by its head, and its words are not counted.
LOOK_PAGE_BYTES = 256 * 1024
# How many of a feed's latest postings a look lists, and how much of a page's first paragraphs
# it gives as the page's beginning.
LATEST_ENTRIES = 5
LEAD_CHARACTERS = 240
CUT_SHORT = "…"
CONTENT_LENGTH = "content-length"
CONTENT_DISPOSITION = "content-disposition"
# How a host is shown without the name most web hosts carry before their own.
WEB_HOST_PREFIX = "www."
GIVEN_UP = "the look at {source} was given up"
BUSY = "infonium is looking at as many addresses as it does at once; look at {source} again soon"
# An address that names one recording by its shape, though a list or a show stands in it too:
# a video of YouTube (watch, live, embed or short link) and an episode on Apple Podcasts. It is
# read as that recording, as the import reads it, and its list, show or channel is what
# following it follows.
YOUTUBE_WATCH_PATH = "/watch"
YOUTUBE_VIDEO = "v"
YOUTUBE_SHORT_HOST = "youtu.be"
APPLE_EPISODE = "i"


class LookKind(StrEnum):
    ARTICLE = "article"
    PDF = "pdf"
    RECORDING = "recording"
    FOLLOWABLE = "followable"
    UNTOLD = "untold"


class Following(StrEnum):
    # What a feed follows: a site's postings, a podcast's episodes, a YouTube channel's videos,
    # or a YouTube playlist's.
    SITE = "site"
    PODCAST = "podcast"
    CHANNEL = "channel"
    PLAYLIST = "playlist"


class ArticleLook(Tagged):
    # A web page as the import reads one: the address the look was asked about, which reading it
    # reads; the host that served it; what it is called; the site it says it belongs to and the
    # day it was published, where it says them; its beginning; and how many words it holds as
    # its address serves it, which a page its scripts build may hold more of once read, and
    # which are not counted where the page holds more than its head that the look reads.
    kind: Literal[LookKind.ARTICLE] = LookKind.ARTICLE
    address: str
    host: str
    title: str
    site: str | None
    published: date | None
    lead: str
    words: int | None


class PdfLook(Tagged):
    # A PDF: the address, the host, the name its server gives it or its address ends in, and its
    # size where its server says it.
    kind: Literal[LookKind.PDF] = LookKind.PDF
    address: str
    host: str
    name: str
    size: int | None


class RecordingLook(Tagged):
    # A sound or a video, a file or a media page's: the address, the host, its name, its size
    # where a server says it, how long it runs and what it belongs to where a media page says
    # them; and, of a media page's, that whether its list, show or channel can be followed is
    # still unknown, as the following look tells.
    kind: Literal[LookKind.RECORDING] = LookKind.RECORDING
    address: str
    host: str
    name: str
    size: int | None
    duration: float | None
    channel: str | None
    site_unknown: bool


class LatestEntry(BaseModel):
    # A posting a feed lists now: what it is called, the address reading it reads, and when it
    # was published, where the feed says.
    title: str
    address: str
    published: datetime | None


class PageEntry(LatestEntry):
    summary: str


class PageLook(BaseModel):
    # Only a few examples and the proposed rule cross into the reader. The site's
    # HTML and the rest of the extracted feed stay out of the preview.
    address: str
    name: str
    rule: PageRule | None
    entries: list[PageEntry]
    count: int
    groups: list[PageGroup]
    subscribed: str | None


class FollowableLook(Tagged):
    # A feed that an address leads to: what it follows, what it is called, the address a
    # subscription to it subscribes to, the host of its site, its latest postings as subscribing
    # would list them, the newest first; the way and the folder a new subscription gets (none:
    # unfiled), and the owner's subscription to it where there is one.
    kind: Literal[LookKind.FOLLOWABLE] = LookKind.FOLLOWABLE
    following: Following
    name: str
    address: str
    host: str
    entries: list[LatestEntry]
    way: Way
    folder: str | None
    subscribed: str | None


class UntoldLook(Tagged):
    # An address that the look could not tell, and why: the web address reading it anyway would
    # read, where the address is one; and whether it is still unknown if its site can be
    # followed, as where the page could not be fetched.
    kind: Literal[LookKind.UNTOLD] = LookKind.UNTOLD
    address: str | None
    reason: str
    site_unknown: bool


Look = Annotated[
    ArticleLook | PdfLook | RecordingLook | FollowableLook | UntoldLook,
    Field(discriminator="kind"),
]
FollowingLook = Annotated[FollowableLook | UntoldLook, Field(discriminator="kind")]


class FindsFeedsWithin(Protocol):
    # How a look finds the feed an address leads to, at the RSSHub instance given, asking it
    # only the routes given, within the time given and until the look is given up.
    def __call__(
        self, address: str, rsshub: str, *, routes: RoutesAsked, limit: float, given_up: Event
    ) -> Discovered: ...


class LooksAtMedia(Protocol):
    # How a look asks a media page what recording it holds.
    def __call__(self, url: str, *, limit: float, given_up: Event) -> LookedRecording: ...


class LedOn(BaseModel):
    # An address that led on to a media page, as a short link does.
    served: str


class Served(BaseModel):
    # What an address served, as much of it as a look reads: the address that served it, what
    # kind of file it is, its opening, or for a page its head; whether that is all of it; the
    # name the file goes by, and its size where its server says it.
    address: str
    media_type: str
    content: bytes
    whole: bool
    name: str
    size: int | None


class Unsorted(BaseModel):
    # What the import reads as no page, PDF or recording: a feed, where it is one.
    pass


def shown_host(address: str) -> str:
    host = urlsplit(address).hostname or address
    return host.removeprefix(WEB_HOST_PREFIX)


def name_in(address: str) -> str:
    # The last name of an address's path, as a file it serves would be called.
    return unquote(PurePosixPath(urlsplit(address).path).name) or shown_host(address)


def declared_name(disposition: str | None) -> str | None:
    # The name a server gives the file it serves, where it gives one.
    if disposition is None:
        return None
    header = Message()
    header[CONTENT_DISPOSITION] = disposition
    return (header.get_filename() or "").strip() or None


def declared_size(length: str | None) -> int | None:
    return int(length) if length is not None and length.isdigit() else None


def lead_of(text: webpage.PageText) -> str:
    # How a page begins: its paragraphs from the first, as many characters of them as make up a
    # few sentences, cut short past those; where it has none, what it tells of itself.
    paragraphs = WORD_GAP.join(block.text for block in text.blocks if isinstance(block, Paragraph))
    lead = WORD_GAP.join(paragraphs.split()) or WORD_GAP.join((text.description or "").split())
    if len(lead) <= LEAD_CHARACTERS:
        return lead
    return lead[:LEAD_CHARACTERS].rstrip() + CUT_SHORT


def published_on(written: str | None) -> date | None:
    if written is None:
        return None
    try:
        return date.fromisoformat(written)
    except ValueError:
        return None


def names_one_recording(address: str) -> bool:
    parts = urlsplit(address)
    host = (parts.hostname or "").casefold()
    query = parse_qs(parts.query)
    if host in YOUTUBE_HOSTS:
        if parts.path == YOUTUBE_WATCH_PATH:
            return YOUTUBE_VIDEO in query
        return media.is_youtube_path_video(address)
    if host == YOUTUBE_SHORT_HOST:
        return parts.path.strip("/") != ""
    return host == APPLE_PODCASTS_HOST and APPLE_EPISODE in query


def article_of(address: str, served: str, content: bytes, whole: bool) -> ArticleLook:
    text = intake.checked_text(address, content, served, fast=True)
    return ArticleLook(
        address=address,
        host=shown_host(served),
        title=text.title,
        site=text.site,
        published=published_on(text.published),
        lead=lead_of(text),
        words=word_count(text.blocks) if whole else None,
    )


def bytes_up_to(chunks: Iterator[bytes], most: int, given_up: Event, source: str) -> bytes:
    # The bytes that arrive, until at least as many as given have, or all have; a look given up
    # meanwhile reads no further.
    read = bytearray()
    for chunk in chunks:
        if given_up.is_set():
            raise UnreadableSource(GIVEN_UP.format(source=source))
        read += chunk
        if len(read) >= most:
            break
    return bytes(read)


def served_for_look(address: str, ends: float, given_up: Event) -> Served | LedOn:
    # What an address serves, told by its opening as the import tells it. Of a page, its head is
    # read, and a byte past it, which tells whether the page holds more; of anything else, no
    # more than its opening.
    with (
        egress.waits_ending_by(ends + FETCH_OUTLASTS_SECONDS),
        intake.answered(address) as response,
    ):
        served = intake.served_address(response)
        if media.is_media_page(served):
            return LedOn(served=served)
        chunks = response.iter_bytes()
        opening = bytes_up_to(chunks, intake.SORTED_BYTES, given_up, address)
        media_type = intake.media_type_of_opening(
            opening, response.headers.get(CONTENT_TYPE, UNDECLARED)
        )
        rest = (
            bytes_up_to(chunks, LOOK_PAGE_BYTES + 1 - len(opening), given_up, address)
            if media_type == HTML_MEDIA_TYPE
            else b""
        )
        read = opening + rest
        return Served(
            address=served,
            media_type=media_type,
            content=read[:LOOK_PAGE_BYTES],
            whole=len(read) <= LOOK_PAGE_BYTES,
            name=declared_name(response.headers.get(CONTENT_DISPOSITION)) or name_in(served),
            size=declared_size(response.headers.get(CONTENT_LENGTH)),
        )


def source_looked(
    address: str, ends: float, given_up: Event
) -> ArticleLook | PdfLook | RecordingLook | LedOn | Unsorted:
    served = served_for_look(address, ends, given_up)
    if isinstance(served, LedOn):
        return served
    host = shown_host(served.address)
    if served.media_type == HTML_MEDIA_TYPE:
        return article_of(address, served.address, served.content, served.whole)
    if served.media_type == PDF_MEDIA_TYPE:
        return PdfLook(address=address, host=host, name=served.name, size=served.size)
    if is_recording(served.media_type):
        return RecordingLook(
            address=address,
            host=host,
            name=served.name,
            size=served.size,
            duration=None,
            channel=None,
            site_unknown=False,
        )
    return Unsorted()


class Turn:
    # A look's place among those under way, held by the look and by the work it began in
    # threads of their own, and given back once the last of them lets go of it.
    def __init__(self, release: Callable[[], None]) -> None:
        self.lock = Lock()
        self.holders = 1
        self.release = release

    def hold(self) -> None:
        with self.lock:
            self.holders += 1

    def let_go(self) -> None:
        with self.lock:
            self.holders -= 1
            ended = self.holders == 0
        if ended:
            self.release()


class Turns:
    # The looks under way, by owner, as many in all and of each owner as given.
    def __init__(self, at_once: int, of_an_owner: int) -> None:
        self.lock = Lock()
        self.at_once = at_once
        self.of_an_owner = of_an_owner
        self.under_way: Counter[str] = Counter()

    def taken(self, owner: str) -> Turn | None:
        # A turn for the owner's look, where there is one now; none is waited for.
        with self.lock:
            if self.under_way.total() >= self.at_once or self.under_way[owner] >= self.of_an_owner:
                return None
            self.under_way[owner] += 1
        return Turn(lambda: self.given_back(owner))

    def given_back(self, owner: str) -> None:
        with self.lock:
            self.under_way[owner] -= 1
            if self.under_way[owner] == 0:
                del self.under_way[owner]

    def counted(self) -> int:
        with self.lock:
            return self.under_way.total()


def within_look[Done](
    work: Callable[[], Done], ends: float, given_up: Event, source: str, turn: Turn
) -> Done:
    # What work done in a thread of its own comes to, waited for until the look's time is up or
    # the look is given up; the work holds the look's turn until it ends. Work left behind has
    # its connections shut, which ends any wait on them at once.
    done: list[Done] = []
    failed: list[BaseException] = []
    finished = Event()
    connections = egress.Connections()

    def run() -> None:
        try:
            with egress.connections_kept_in(connections):
                done.append(work())
        except BaseException as failure:
            failed.append(failure)
        finally:
            finished.set()
            turn.let_go()

    turn.hold()
    try:
        Thread(target=run, daemon=True).start()
    except BaseException:
        turn.let_go()
        raise
    while not finished.wait(lineage.WAITING_WATCH_SECONDS):
        if given_up.is_set():
            connections.shut_every_one()
            raise UnreadableSource(GIVEN_UP.format(source=source))
        if time.monotonic() >= ends:
            connections.shut_every_one()
            raise UnreadableSource(OVERDUE_SOURCE.format(source=source))
    if failed:
        raise failed[0]
    return done[0]


def following_of(asked: str, discovered: Discovered, entries: list[Posting]) -> Following:
    # What a feed follows, told by its address and its postings: YouTube's feeds are of a
    # channel or a playlist; a show on Apple Podcasts is a podcast, and so is a feed whose
    # postings are recordings.
    if discovered.address.startswith(YOUTUBE_FEED.format(query="")):
        query = parse_qs(urlsplit(discovered.address).query)
        return Following.CHANNEL if CHANNEL_ID in query else Following.PLAYLIST
    shows, _ = named_by_address(asked)
    recordings = [
        entry for entry in entries if is_recording(mimetypes.guess_type(entry.address)[0] or "")
    ]
    return Following.PODCAST if shows or recordings else Following.SITE


def remaining(ends: float) -> float:
    return max(ends - time.monotonic(), 0.0)


class Looker:
    # Looks at addresses for owners, within LOOK_LIMIT_SECONDS each, and keeps nothing: it reads
    # an owner's subscriptions only to say which feed the owner follows already.
    def __init__(
        self,
        store: LibraryStore,
        discovered: FindsFeedsWithin,
        media_looked: LooksAtMedia,
        rsshub: str,
    ) -> None:
        self.store = store
        self.discovered = discovered
        self.media_looked = media_looked
        self.rsshub = rsshub
        self.turns = Turns(LOOKS_AT_ONCE, LOOKS_AT_ONCE_OF_AN_OWNER)

    def look(self, owner: str, asked: str, given_up: Event) -> Look:
        # What the address is. Whatever keeps the look from telling it is said as the import or
        # subscribing would say it to the owner; a look given up is answered so too, to nobody.
        ends = time.monotonic() + LOOK_LIMIT_SECONDS
        try:
            address = subscribed_address(asked.strip())
        except ToldFailure as failure:
            return UntoldLook(address=None, reason=kept_reason(failure, owner), site_unknown=False)
        readable = None if is_route(address) else address
        turn = self.turns.taken(owner)
        if turn is None:
            return UntoldLook(
                address=readable, reason=BUSY.format(source=address), site_unknown=False
            )
        try:
            return self.kind_of(owner, address, ends, given_up, turn)
        except ToldFailure as failure:
            return UntoldLook(
                address=readable, reason=kept_reason(failure, owner), site_unknown=False
            )
        finally:
            turn.let_go()

    def kind_of(self, owner: str, address: str, ends: float, given_up: Event, turn: Turn) -> Look:
        # An address that names one recording by its shape is that recording. A route, an
        # address that names its feed by itself and a media page that lists recordings are
        # followed, if at all; a media page of one recording is a recording; every other
        # address is told by what it serves. Where it serves nothing that can be read, whether
        # its site can be followed is still unknown.
        if names_one_recording(address) and media.is_media_page(address):
            return self.recording_page(address, address, ends, given_up)
        if is_route(address) or is_found_by_address(address) or media.lists_recordings(address):
            return self.followable(owner, address, ends, given_up)
        if media.is_media_page(address):
            return self.recording_page(address, address, ends, given_up)
        try:
            looked = within_look(
                lambda: source_looked(address, ends, given_up), ends, given_up, address, turn
            )
        except UnreadableSource as failure:
            return UntoldLook(
                address=address, reason=kept_reason(failure, owner), site_unknown=True
            )
        match looked:
            case LedOn(served=served) if not names_one_recording(served) and media.lists_recordings(
                served
            ):
                return self.followable(owner, served, ends, given_up)
            case LedOn(served=served):
                return self.recording_page(address, served, ends, given_up)
            case Unsorted():
                return self.followable(owner, address, ends, given_up)
            case ArticleLook() | PdfLook() | RecordingLook():
                return looked

    def recording_page(
        self, address: str, page: str, ends: float, given_up: Event
    ) -> RecordingLook:
        looked = self.media_looked(page, limit=remaining(ends), given_up=given_up)
        return RecordingLook(
            address=address,
            host=shown_host(page),
            name=looked.title,
            size=None,
            duration=looked.duration,
            channel=looked.channel or None,
            site_unknown=True,
        )

    def following(self, owner: str, asked: str, given_up: Event) -> FollowableLook | UntoldLook:
        # The feed the address leads to, as subscribing to it would find it: for a page, the
        # feed of its site, where the site keeps one; for a recording, its list, show or
        # channel. It takes a turn as a look does.
        ends = time.monotonic() + LOOK_LIMIT_SECONDS
        turn = self.turns.taken(owner)
        if turn is None:
            return UntoldLook(
                address=None, reason=BUSY.format(source=asked.strip()), site_unknown=False
            )
        try:
            return self.followable(owner, subscribed_address(asked.strip()), ends, given_up)
        except ToldFailure as failure:
            return UntoldLook(address=None, reason=kept_reason(failure, owner), site_unknown=False)
        finally:
            turn.let_go()

    def page(
        self,
        owner: str,
        asked: str,
        rule: PageRule | None,
        dynamic: bool,
        browser: Path,
        given_up: Event,
    ) -> PageLook:
        # A page preview shares the owner's allowance with ordinary looks. No
        # database transaction stays open across the fetch or the browser run.
        address = subscribed_address(asked.strip())
        turn = self.turns.taken(owner)
        if turn is None:
            raise UnreadableFeed(BUSY.format(source=address))
        try:
            preview = preview_page(
                address, rule, browser=browser, dynamic=dynamic, given_up=given_up
            )
        finally:
            turn.let_go()
        feed = preview.feed
        postings = first_of_each_key(feed) if feed else []
        with self.store.read_transaction(owner) as transaction:
            held = Subscriptions(transaction).page_at(address, preview.rule)
        return PageLook(
            address=address,
            name=feed.title if feed else shown_host(address),
            rule=preview.rule,
            entries=[
                PageEntry(
                    title=entry.title,
                    address=entry.address,
                    published=entry.published,
                    summary=entry.description[:LEAD_CHARACTERS],
                )
                for entry in postings[:LATEST_ENTRIES]
            ],
            count=len(postings),
            groups=preview.groups,
            subscribed=held.id if held else None,
        )

    def followable(self, owner: str, address: str, ends: float, given_up: Event) -> FollowableLook:
        # Use the same page and rule as a later subscription, even if RSSHub
        # would refuse to load the site. Keep the route for the confirmation.
        route = address
        page = legacy_page(route)
        if page is None:
            discovered = self.discovered(
                address,
                self.rsshub,
                routes=routes_asked_by(owner),
                limit=remaining(ends),
                given_up=given_up,
            )
            route = discovered.address
            page = legacy_page(route)
        if page is not None:
            site, rule = page
            fetched = read_page(site, rule, limit=remaining(ends), given_up=given_up)
            discovered = Discovered(address=route, fetched=fetched)
        feed = discovered.fetched.feed
        entries = first_of_each_key(feed)[:LATEST_ENTRIES]
        with self.store.read_transaction(owner) as transaction:
            subscriptions = Subscriptions(transaction)
            if page is not None:
                held = subscriptions.page_at(*page)
            else:
                held = next(iter(subscriptions.sought(item_identity(owner, route))), None)
        return FollowableLook(
            following=following_of(address, discovered, entries),
            name=feed.title,
            address=discovered.address,
            host=shown_host(feed.site or discovered.address),
            entries=[
                LatestEntry(title=entry.title, address=entry.address, published=entry.published)
                for entry in entries
            ],
            way=Way.READS,
            folder=None,
            subscribed=held.id if held else None,
        )
