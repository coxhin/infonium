import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from threading import Event, Timer
from typing import Any

import httpx
import httpx2
import psutil
import pytest
import sqlalchemy
from fastapi.testclient import TestClient

from infonium import api, egress, look, medialook
from infonium.accounts.account import AccountStore
from infonium.accounts.invite import InviteDraft
from infonium.document import NOT_PUBLIC_SOURCE, OVERDUE_SOURCE, UNREACHABLE, UnreadableSource
from infonium.library import LIBRARY_FILE, LOCAL_OWNER, metadata
from infonium.look import LOOK_LIMIT_SECONDS, Looker
from infonium.medialook import LookedRecording
from infonium.subscriptions import program
from infonium.subscriptions.discovery import CHANNEL_ID, YOUTUBE_FEED, Discovered, RoutesAsked
from infonium.subscriptions.feed import Feed, Posting, UnreadableFeed
from tests.feed_standin import FEEDS_SITE, RSSHUB_BASE_URL, FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER
from tests.public_sites import PublicSite, moved
from tests.service import SETTLE_SECONDS, App, as_owner, new_owner
from tests.subscribing import answered, feed_address, served_feed, subscribed

# A look at an address (docs/reference.md, "The add panel and the look"): what it is, as the
# import sorts addresses and subscribing finds feeds, told without keeping anything; held to
# egress's judgment and to a time; given up when its asker leaves; and the owner's alone.
LOOK = "/api/look"
FOLLOWING = "/api/look/following"
BLOG = "https://blog.test"
ARTICLE_PATH = "/2026/12/long-context-eval-2"
ARTICLE = f"{BLOG}{ARTICLE_PATH}"
SITE_NAME = "A Technical Blog"
ARTICLE_TITLE = "Long context, part two: writing the questions"
FIRST_SENTENCE = "The first part said how to read the scores."
FILLER = "".join(f"<p>Paragraph {number} goes on about the questions.</p>" for number in range(12))
ARTICLE_PAGE = f"""<!doctype html><html><head><title>{ARTICLE_TITLE}</title>
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:image" content="/covers/eval-2.png">
<meta property="article:published_time" content="2026-12-06T08:00:00Z"></head>
<body><article><h1>{ARTICLE_TITLE}</h1>
<p>{FIRST_SENTENCE} This part says how to write the questions: retrieval apart from reasoning,
and where in the context the answer stands.</p>
{FILLER}
</article></body></html>""".encode()
PDF_PATH = "/papers/lost-in-the-middle.pdf"
PDF_NAME = "Lost in the Middle.pdf"
PDF_BYTES = 20 * 1024**2
SOUND_PATH = "/episodes/twelve.mp3"
SOUND = b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(4096)
ARCHIVE_PATH = "/files/notes.zip"
ARCHIVE = b"PK\x03\x04" + bytes(4096)
# Pieces of a file as a server sends them, in bytes.
PIECE = 64 * 1024
FEED_BODY = b"<?xml version='1.0'?><rss version='2.0'><channel></channel></rss>"
HANDLE = "https://www.youtube.com/@ExampleTalks"
CHANNEL_PAGE = "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv"
VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
ROUTE = "rsshub://example/updates"
NOT_AN_ADDRESS = "not an address at all"
LATEST = 5


class LookedSite:
    # The sites a test's looks fetch from, answered in this process whatever host is asked: each
    # path as the test serves it, and how many bytes of each were sent.
    def __init__(self) -> None:
        self.answers: dict[str, Callable[[], httpx.Response]] = {}
        self.sent: Counter[str] = Counter()
        self.held = Event()

    def serve(self, path: str, content: bytes, kind: str, **headers: str) -> None:
        def pieces() -> Iterator[bytes]:
            for start in range(0, len(content), PIECE):
                self.sent[path] += len(content[start : start + PIECE])
                yield content[start : start + PIECE]

        self.answers[path] = lambda: httpx.Response(
            200, headers={"content-type": kind, **headers}, content=pieces()
        )

    def hold(self, path: str) -> None:
        # The path answers once the test lets it go, as a server that does not answer does.
        def held() -> httpx.Response:
            self.held.wait(SETTLE_SECONDS)
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"")

        self.answers[path] = held

    def answer(self, request: httpx.Request) -> httpx.Response:
        made = self.answers.get(request.url.path)
        return made() if made is not None else httpx.Response(HTTPStatus.NOT_FOUND)


class MediaStandin:
    # yt-dlp's look at a media page: a recording of each page the test names.
    def __init__(self) -> None:
        self.pages: dict[str, LookedRecording] = {}
        self.asked: list[str] = []

    def looked(self, url: str, *, limit: float, given_up: Event) -> LookedRecording:
        self.asked.append(url)
        if url not in self.pages:
            raise UnreadableSource(f"{url} holds no recording")
        return self.pages[url]


def finding(feeds: FeedStandin) -> look.FindsFeedsWithin:
    # The feeds' stand-in, as a look asks it.
    def discovered(
        address: str, rsshub: str, *, routes: RoutesAsked, limit: float, given_up: Event
    ) -> Discovered:
        return feeds.discovered(address, rsshub, routes)

    return discovered


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[LookedSite]:
    served = LookedSite()
    yield served
    served.held.set()


@pytest.fixture
def media() -> MediaStandin:
    return MediaStandin()


def looking(
    app: App,
    feeds: FeedStandin,
    media: MediaStandin,
    monkeypatch: pytest.MonkeyPatch,
    discovered: look.FindsFeedsWithin | None = None,
) -> None:
    # The service's looks made on the test's library, with the feeds' and yt-dlp's stand-ins.
    looker = Looker(
        store=app.store,
        discovered=discovered or finding(feeds),
        media_looked=media.looked,
        rsshub=RSSHUB_BASE_URL,
    )
    monkeypatch.setattr(api, "looker", lambda: looker)


@pytest.fixture
def looked_app(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    site: LookedSite,
    media: MediaStandin,
    monkeypatch: pytest.MonkeyPatch,
) -> App:
    app = start_app(poller=feeds.poller)
    monkeypatch.setattr(egress, "public_transport", lambda: httpx.MockTransport(site.answer))
    looking(app, feeds, media, monkeypatch)
    return app


def looked_at(client: TestClient | httpx2.Client, address: str, path: str = LOOK) -> Any:
    response = client.get(path, params={"address": address})
    assert response.headers.get("cache-control") == "no-store", (
        f"the browser may keep the look at {address}: {response.headers.get('cache-control')}"
    )
    return answered(response, f"the look at {address}")


def posting(name: str, address: str, day: int) -> Posting:
    return Posting(
        key=name,
        title=f"Posting {name}",
        address=address,
        published=datetime(2026, 12, day, 8, tzinfo=UTC),
    )


def library_now(app: App, data: Path) -> tuple[dict[str, list[Any]], dict[str, bytes]]:
    # Every row of every table of the library, and every file kept beside it, but the library's
    # own file, which its rows stand for.
    with app.store.engine.connect() as connection:
        rows = {
            table.name: sorted(map(tuple, connection.execute(sqlalchemy.select(table))), key=repr)
            for table in metadata.sorted_tables
        }
    files = {
        str(file.relative_to(data)): file.read_bytes()
        for file in sorted(data.rglob("*"))
        if file.is_file() and not file.name.startswith(LIBRARY_FILE)
    }
    return rows, files


def serve_every_kind(site: LookedSite, feeds: FeedStandin, media: MediaStandin) -> dict[str, str]:
    # An address of each kind a look tells, by the kind's name in the test.
    site.serve(ARTICLE_PATH, ARTICLE_PAGE, "text/html; charset=utf-8")
    pdf = b"%PDF-1.7\n" + bytes(PDF_BYTES)
    site.serve(
        PDF_PATH,
        pdf,
        "application/octet-stream",
        **{
            "content-length": str(len(pdf)),
            "content-disposition": f'inline; filename="{PDF_NAME}"',
        },
    )
    site.serve(SOUND_PATH, SOUND, "audio/mpeg", **{"content-length": str(len(SOUND))})
    site.serve(ARCHIVE_PATH, ARCHIVE, "application/zip")
    blog_feed = feed_address("blog")
    site.serve(blog_feed.removeprefix(FEEDS_SITE), FEED_BODY, "application/rss+xml")
    feeds.serve(
        blog_feed,
        Feed(
            title=SITE_NAME,
            site=BLOG,
            postings=[posting(f"p{day}", f"{BLOG}/posts/{day}", day) for day in range(7, 0, -1)],
        ),
    )
    podcast = feed_address("podcast")
    site.serve(podcast.removeprefix(FEEDS_SITE), FEED_BODY, "application/rss+xml")
    served_feed(
        feeds,
        "podcast",
        [posting(f"e{day}", f"{FEEDS_SITE}/episodes/{day}.mp3", day) for day in range(3, 0, -1)],
        title="A Podcast",
    )
    channel = YOUTUBE_FEED.format(query=f"{CHANNEL_ID}=UCabcdefghijklmnopqrstuv")
    feeds.serve(
        channel,
        Feed(
            title="Example Talks",
            site=CHANNEL_PAGE,
            postings=[posting("v1", VIDEO, 7)],
        ),
    )
    feeds.lead(HANDLE, channel)
    feeds.lead(CHANNEL_PAGE, channel)
    feeds.serve(ROUTE, Feed(title="Updates", site=None, postings=[posting("u1", f"{BLOG}/u", 1)]))
    media.pages[VIDEO] = LookedRecording(title="A talk", channel="Example Talks", duration=3725.0)
    return {
        "article": ARTICLE,
        "pdf": f"{BLOG}{PDF_PATH}",
        "sound": f"{BLOG}{SOUND_PATH}",
        "archive": f"{BLOG}{ARCHIVE_PATH}",
        "feed": blog_feed,
        "podcast": podcast,
        "handle": HANDLE,
        "channel": CHANNEL_PAGE,
        "video": VIDEO,
        "route": ROUTE,
        "nothing": NOT_AN_ADDRESS,
        "unschemed": f"blog.test{ARTICLE_PATH}",
    }


def test_a_look_tells_what_each_kind_of_address_is_and_keeps_nothing(
    looked_app: App,
    feeds: FeedStandin,
    site: LookedSite,
    media: MediaStandin,
    tmp_path: Path,
) -> None:
    addresses = serve_every_kind(site, feeds, media)
    before = library_now(looked_app, tmp_path / DATA_FOLDER)
    told = {name: looked_at(looked_app.client, address) for name, address in addresses.items()}

    article = told["article"]
    assert (article["kind"], article["address"], article["title"]) == (
        "article",
        ARTICLE,
        ARTICLE_TITLE,
    ), f"S3b: an article was not told as one, by its address and title: {article}"
    assert (article["site"], article["host"], article["published"]) == (
        SITE_NAME,
        "blog.test",
        "2026-12-06",
    ), f"S3c: an article's preview lacks its site or its day: {article}"
    assert article["lead"].startswith(FIRST_SENTENCE) and article["words"] > 100, (
        f"S3c: an article's preview does not begin as the article does: {article}"
    )
    assert article["picture"] == f"{BLOG}/covers/eval-2.png", (
        f"S3c: the picture the page names was not given by its whole address: {article}"
    )
    assert told["unschemed"]["kind"] == "article" and told["unschemed"]["address"] == ARTICLE, (
        f"an address without its scheme was not looked at over HTTPS: {told['unschemed']}"
    )

    pdf = told["pdf"]
    assert (pdf["kind"], pdf["name"], pdf["size"]) == ("pdf", PDF_NAME, PDF_BYTES + 9), (
        f"a PDF was not told by the name and the size its server gives: {pdf}"
    )
    assert site.sent[PDF_PATH] <= 2 * PIECE, (
        f"a look downloaded {site.sent[PDF_PATH]} bytes of a PDF of {PDF_BYTES}"
    )
    sound = told["sound"]
    assert (sound["kind"], sound["name"], sound["size"]) == (
        "recording",
        "twelve.mp3",
        len(SOUND),
    ), f"a sound file was not told as a recording, by its name and size: {sound}"
    video = told["video"]
    assert (video["kind"], video["name"], video["duration"], video["channel"]) == (
        "recording",
        "A talk",
        3725.0,
        "Example Talks",
    ), f"a YouTube video was not told as a recording by what its page says: {video}"

    feed = told["feed"]
    assert (feed["kind"], feed["following"], feed["name"], feed["address"]) == (
        "followable",
        "site",
        SITE_NAME,
        addresses["feed"],
    ), f"S3d: a feed was not told as one that can be followed: {feed}"
    assert [entry["title"] for entry in feed["entries"]] == [
        f"Posting p{day}" for day in range(7, 7 - LATEST, -1)
    ], f"S3d: a feed's latest entries are not its first five, in its order: {feed['entries']}"
    assert feed["entries"][0]["address"] == f"{BLOG}/posts/7", (
        f"S3d: an entry does not carry the address reading it reads: {feed['entries'][0]}"
    )
    assert (feed["way"], feed["folder"], feed["subscribed"]) == ("reads", None, None), (
        f"S3d: a feed does not say the way and folder a new subscription gets: {feed}"
    )
    assert (told["podcast"]["kind"], told["podcast"]["following"]) == ("followable", "podcast"), (
        f"a podcast's feed was not told as a podcast: {told['podcast']}"
    )
    for name in ("handle", "channel"):
        assert (told[name]["kind"], told[name]["following"]) == ("followable", "channel"), (
            f"S3d: a YouTube {name} was not told as a channel: {told[name]}"
        )
    assert (told["route"]["kind"], told["route"]["name"]) == ("followable", "Updates"), (
        f"a route of RSSHub was not told as what can be followed: {told['route']}"
    )

    archive = told["archive"]
    assert (archive["kind"], archive["address"]) == ("untold", addresses["archive"]), (
        f"S3e: an address that serves nothing infonium reads was told as something: {archive}"
    )
    assert archive["reason"], f"S3e: an address told as nothing has no reason: {archive}"
    nothing = told["nothing"]
    assert (nothing["kind"], nothing["address"]) == ("untold", None), (
        f"S3e: what is not an address was told as something, or as one to read anyway: {nothing}"
    )
    assert library_now(looked_app, tmp_path / DATA_FOLDER) == before, (
        "R3: looks of every kind changed the library: a row or a file came of them"
    )


def test_an_articles_site_is_followed_by_the_feed_subscribing_would_find(
    looked_app: App, feeds: FeedStandin, site: LookedSite, media: MediaStandin
) -> None:
    serve_every_kind(site, feeds, media)
    feeds.lead(ARTICLE, feed_address("blog"))
    following = looked_at(looked_app.client, ARTICLE, FOLLOWING)
    assert (following["kind"], following["address"], following["host"]) == (
        "followable",
        feed_address("blog"),
        "blog.test",
    ), f"S3c: the site of an article whose site keeps a feed was not offered: {following}"
    unfollowed = looked_at(looked_app.client, f"{BLOG}{SOUND_PATH}", FOLLOWING)
    assert unfollowed["kind"] == "untold" and unfollowed["reason"], (
        f"an address that leads to no feed was offered as one: {unfollowed}"
    )


def test_a_feed_followed_already_is_told_as_the_owners_subscription_alone(
    looked_app: App, feeds: FeedStandin, site: LookedSite, media: MediaStandin
) -> None:
    serve_every_kind(site, feeds, media)
    made = subscribed(looked_app, feed_address("blog"), admit=0)
    own = looked_at(looked_app.client, feed_address("blog"))
    assert own["subscribed"] == made["id"], (
        f"S3d: a feed the owner follows already was not told as their subscription: {own}"
    )
    with as_owner(new_owner()):
        other = looked_at(looked_app.client, feed_address("blog"))
    assert other["subscribed"] is None, (
        f"R4: another account's look was told of the owner's subscription: {other}"
    )


def test_a_look_at_a_page_that_does_not_answer_ends_at_its_time(
    looked_app: App, site: LookedSite, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(look, "LOOK_LIMIT_SECONDS", 1.0)
    site.hold("/silent")
    began = time.monotonic()
    told = looked_at(looked_app.client, f"{BLOG}/silent")
    took = time.monotonic() - began
    assert told["reason"] == OVERDUE_SOURCE.format(source=f"{BLOG}/silent"), (
        f"R4: a look at a page that does not answer was not told as overdue: {told}"
    )
    assert took < 3.0, f"R4: a look held to one second took {took:.1f} s"
    assert LOOK_LIMIT_SECONDS <= 15.0, f"R4: a look may take {LOOK_LIMIT_SECONDS} s, over 15"


SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]


def is_sleeper(process: psutil.Process) -> bool:
    with suppress(psutil.Error):
        return process.cmdline()[1:3] == SLEEPER[1:]
    return False


def sleepers() -> list[psutil.Process]:
    # The stand-in programs still running that this process started, in its folder given.
    return [process for process in psutil.Process().children(recursive=True) if is_sleeper(process)]


@pytest.mark.parametrize("ending", ["time", "given up"])
def test_a_looks_programs_are_ended_at_its_time_or_once_it_is_given_up(
    monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    # The discovery of a feed and the look at a media page each run in a program of their own,
    # which a look ends with all it started at the look's time, or as soon as it is given up.
    monkeypatch.setattr(program, "FETCHER", SLEEPER)
    monkeypatch.setattr(medialook, "LOOKER", SLEEPER)
    for asked in (
        lambda limit, given_up: program.discovered_apart(
            f"{BLOG}/", RSSHUB_BASE_URL, limit=limit, given_up=given_up
        ),
        lambda limit, given_up: medialook.looked_apart(VIDEO, limit=limit, given_up=given_up),
    ):
        given_up = Event()
        limit = 0.5 if ending == "time" else SETTLE_SECONDS
        if ending == "given up":
            Timer(0.3, given_up.set).start()
        began = time.monotonic()
        with pytest.raises((UnreadableFeed, UnreadableSource)) as refused:
            asked(limit, given_up)
        took = time.monotonic() - began
        assert "takes longer than infonium waits" in str(refused.value), (
            f"a program ended by its {ending} was told otherwise: {refused.value}"
        )
        assert took < 2.0, f"R4: a program was ended by its {ending} only after {took:.1f} s"
        assert not sleepers(), f"R4: a program a look ended by its {ending} is still running"


class HeldFinding:
    # A discovery that waits until its look is given up, noting that it was.
    def __init__(self) -> None:
        self.reached = Event()
        self.given_up = Event()

    def discovered(
        self, address: str, rsshub: str, *, routes: RoutesAsked, limit: float, given_up: Event
    ) -> Discovered:
        self.reached.set()
        if given_up.wait(SETTLE_SECONDS):
            self.given_up.set()
        raise UnreadableFeed(f"{address} was held")


def test_a_look_whose_asker_leaves_is_given_up_at_once(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    media: MediaStandin,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = start_app(poller=feeds.poller)
    held = HeldFinding()
    looking(app, feeds, media, monkeypatch, discovered=held.discovered)
    with app.served() as client:
        with pytest.raises(httpx2.ReadTimeout):
            client.get(FOLLOWING, params={"address": ARTICLE}, timeout=1.0)
        assert held.reached.is_set(), "the held look did not reach its discovery"
        assert held.given_up.wait(5.0), "R4: a look whose asker left was not given up"


def test_a_look_is_refused_local_and_private_addresses_in_accounts_mode(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    media: MediaStandin,
    public_site: PublicSite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api.settings, "accounts", True)
    accounts = AccountStore(tmp_path / DATA_FOLDER)
    monkeypatch.setattr(api, "account_store", lambda: accounts)
    now = datetime.now(UTC)
    accounts.add("admin", "a ferry at nine", now)
    app = start_app(poller=feeds.poller)
    monkeypatch.setattr(egress, "public_transport", egress.PublicTransport)
    looking(app, feeds, media, monkeypatch)
    public_site.answers["/moved"] = moved("http://10.1.2.3/admin")
    admin = TestClient(api.app)
    answered(
        admin.post("/api/session", json={"name": "admin", "password": "a ferry at nine"}),
        "signing in",
    )
    code = accounts.make_invite(LOCAL_OWNER, InviteDraft(), now).code
    other = TestClient(api.app)
    registration = {
        "invite": code,
        "name": "reader",
        "password": "a ferry at ten",
        "interface_language": "zh",
    }
    answered(other.post("/api/accounts", json=registration), "registering")
    try:
        for address in (
            "http://127.0.0.1:8750/v1/models",
            "http://localhost:8750/v1/models",
            "http://192.168.0.1/",
            "http://news.test/moved",
        ):
            admins = looked_at(admin, address)
            others = looked_at(other, address)
            assert admins["reason"] == NOT_PUBLIC_SOURCE.format(source=address), (
                f"R4: the admin's look at {address} was not refused as off the public internet:"
                f" {admins}"
            )
            assert others["reason"] == UNREACHABLE.format(source=address), (
                f"R4: another account's look at {address} was told more than that it could not"
                f" be reached: {others}"
            )
        heard = [host for host, _ in public_site.heard]
        assert heard == ["news.test/moved", "news.test/moved"], (
            f"R4: a look reached a host off the public internet: {heard}"
        )
    finally:
        admin.close()
        other.close()
        accounts.close()
