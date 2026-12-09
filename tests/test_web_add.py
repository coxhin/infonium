import re
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event, Lock

import httpx
import pytest
from playwright.sync_api import Page, Request, ViewportSize, sync_playwright

from infonium import api, egress
from infonium.document import UnreadableSource
from infonium.look import Look, Looker
from infonium.medialook import LookedRecording
from infonium.subscriptions.discovery import Discovered, RoutesAsked
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import RSSHUB_BASE_URL, FeedStandin
from tests.service import LEDGER, SETTLE_SECONDS, App, Site, article
from tests.subscribing import (
    answered,
    listed,
    page_address,
    page_posting,
    served_feed,
    waited_for,
)

# The add panel in a browser (docs/reference.md, "The add panel and the look"): the app, built as
# it is served, against the service with its stand-ins, at 1600 pixels. An article is looked at,
# read and opened in the reading space, and its site, offered under it, subscribed to; a feed's
# latest entry is read, and the feed subscribed to with the folder and the way chosen; an address
# that tells nothing is read anyway; and a file dropped on the panel is read. Each lands the window
# in the reading space by one step of history, from whichever space the panel was opened in. A
# look is given up on the service as soon as the panel leaves it, by 取消 or by another address.
APP_PORT = 9075
WINDOW = ViewportSize(width=1600, height=1000)
SETTLE_MILLISECONDS = 1000
# How soon after the panel leaves a look the service has given it up, in seconds: well before
# the look's own time, and before the page it waits for answers.
GIVEN_UP_WITHIN_SECONDS = 5.0
PANEL = "dialog.add-panel"
FIELD = f"{PANEL} input[type=text]"
WAITING = f"{PANEL} .add-waiting"
PRIMARY = f"{PANEL} .add-actions button.primary"
ITEM_LINK = r"#/items/[0-9a-f]{64}"
SUBSCRIPTION_LINK = "#/read/subscriptions/{id}"
ARTICLE = "long-context-eval-2"
ARTICLE_TITLE = "Long context, part two: writing the questions"
SITE_NAME = "A Technical Blog"
BLOG = "blog"
NOTES = "field-notes"
NOTES_TITLE = "Field Notes"
ENTRIES = 4
REFUSING = "members-only"
REFUSING_TITLE = "A page that refused once"
HELD_ON_CANCEL = "held-on-cancel"
HELD_ON_ANOTHER = "held-on-another"
FOLDER = "Evaluation"
LISTS = "lists"
DROPPED = "dropped-notes.html"
DROPPED_TITLE = "Dropped notes"
# A feed's opening, which a look tells from what a page or a file opens with.
FEED_OPENING = b"<?xml version='1.0'?><rss version='2.0'><channel></channel></rss>"
# The most presses of Tab that go round the panel, and what the keyboard is on, in the panel.
TAB_ROUND = 12
KEYBOARD_ON = """(panel) => {
  const on = document.activeElement;
  return on?.closest(panel) ? `${on.tagName} ${on.className} ${on.textContent.trim()}` : null;
}"""
# Drops a file on the panel, as a file dragged from the computer is dropped.
DROP = """([name, content]) => {
  const carried = new DataTransfer();
  carried.items.add(new File([content], name, { type: "text/html" }));
  const ground = document.querySelector("dialog.add-panel .add-drop");
  for (const kind of ["dragenter", "dragover", "drop"]) {
    ground.dispatchEvent(
      new DragEvent(kind, { bubbles: true, cancelable: true, dataTransfer: carried }),
    );
  }
}"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


class Sites:
    # What the panel's looks and readings fetch, whatever host they name: a feed's address
    # answers with a feed's opening, as its server would, so that a look takes it for a feed; a
    # page the test names refuses its first fetch, as a site that turns away robots at times
    # does; anything else is the stand-in site's.
    def __init__(self, site: Site) -> None:
        self.site = site
        self.feeds: set[str] = set()
        self.refusing: set[str] = set()

    def answer(self, request: httpx.Request) -> httpx.Response:
        address = str(request.url)
        if address in self.feeds:
            return httpx.Response(
                200, headers={"content-type": "application/rss+xml"}, content=FEED_OPENING
            )
        if address in self.refusing:
            self.refusing.discard(address)
            return httpx.Response(403)
        return self.site.answer(request)


def no_recording(url: str, *, limit: float, given_up: Event) -> LookedRecording:
    raise UnreadableSource(f"{url} holds no recording")


class NotedLooker(Looker):
    # The service's looks, on the feeds' stand-in, each noted as it ends: when, and whether its
    # asker had left by then.
    def __init__(self, app: App, feeds: FeedStandin) -> None:
        def discovered(
            address: str, rsshub: str, *, routes: RoutesAsked, limit: float, given_up: Event
        ) -> Discovered:
            return feeds.discovered(address, rsshub, routes)

        super().__init__(
            store=app.store,
            discovered=discovered,
            media_looked=no_recording,
            rsshub=RSSHUB_BASE_URL,
        )
        self.lock = Lock()
        self.ended: dict[str, tuple[float, bool]] = {}

    def look(self, owner: str, asked: str, given_up: Event) -> Look:
        try:
            return super().look(owner, asked, given_up)
        finally:
            with self.lock:
                self.ended[asked] = (time.monotonic(), given_up.is_set())

    def ended_look(self, address: str) -> tuple[float, bool] | None:
        with self.lock:
            return self.ended.get(address)


def panel_app(
    start_app: Callable[..., App], feeds: FeedStandin, monkeypatch: pytest.MonkeyPatch
) -> tuple[App, Sites, NotedLooker]:
    app = start_app(poller=feeds.poller)
    sites = Sites(app.site)
    monkeypatch.setattr(egress, "public_transport", lambda: httpx.MockTransport(sites.answer))
    looker = NotedLooker(app, feeds)
    monkeypatch.setattr(api, "looker", lambda: looker)
    return app, sites, looker


def in_chrome(chrome: Path, built: Path, *walks: Callable[[Page, str], None]) -> None:
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            for walk in walks:
                walk(browser.new_page(viewport=WINDOW), base)
        finally:
            browser.close()


def where(page: Page) -> tuple[str, int]:
    shown: tuple[str, int] = tuple(page.evaluate("[location.hash, history.length]"))
    return shown


def opened(page: Page) -> None:
    # The panel opened by the sidebar's 添加, the keyboard in its field.
    page.locator(".sidebar-add").click()
    page.locator(f"{PANEL}[open]").wait_for()
    assert page.evaluate(f"document.activeElement?.matches('{FIELD}') ?? false"), (
        "the panel opened without the keyboard in its field"
    )


def entered(page: Page, address: str) -> None:
    page.locator(FIELD).fill(address)
    page.locator(FIELD).press("Enter")


def shown(page: Page, part: str) -> None:
    # Waits until the panel shows the part given, with nothing under way.
    page.locator(f"{PANEL} {part}").first.wait_for()
    page.wait_for_function(f"() => document.querySelector('{WAITING}') === null")


def landed(page: Page, before: tuple[str, int], link: str) -> str:
    # Where adding took the window: the address of the reading space given, by one step of
    # history, the panel closed.
    page.wait_for_function(
        "([was, panel]) => location.hash !== was && !document.querySelector(panel).open",
        arg=[before[0], PANEL],
        timeout=SETTLE_SECONDS * 1000,
    )
    now = where(page)
    assert re.fullmatch(link, now[0]), f"adding took the window to {now[0]}, not to {link}"
    assert now[1] == before[1] + 1, (
        f"adding took the window from {before[0]} by {now[1] - before[1]} steps of history, not one"
    )
    return now[0]


def item_of(app: App, link: str) -> dict[str, object]:
    entry: dict[str, object] = answered(
        app.client.get(f"/api/items/{link.removeprefix('#/items/')}"), "the item read"
    )
    return entry


def opened_in_reader(page: Page, link: str, title: str) -> None:
    page.locator(f'li[data-item="{link.removeprefix("#/items/")}"] a[aria-current]').wait_for()
    page.locator(".reader", has_text=title).wait_for()


def subscription_to(app: App, feed: str) -> dict[str, object]:
    made: list[dict[str, object]] = waited_for(
        lambda: [view for view in listed(app) if view["feed"] == feed], bool, "the subscription"
    )
    return made[0]


def subscription_selected(page: Page, subscription_id: object) -> None:
    page.locator(f'[data-key="subscription:{subscription_id}"][aria-selected="true"]').wait_for()


def keeps_the_keyboard(page: Page) -> None:
    # Tab goes from the field round the panel's controls, one after another, and back to the
    # field, never leaving the panel.
    walked: list[str | None] = []
    for _ in range(TAB_ROUND):
        page.keyboard.press("Tab")
        walked.append(page.evaluate(KEYBOARD_ON, PANEL))
        if page.evaluate(f"document.activeElement?.matches('{FIELD}') ?? false"):
            break
    assert None not in walked, f"Tab took the keyboard out of the open panel: {walked}"
    assert len(set(walked)) == len(walked) > 2, f"Tab did not go round the panel: {walked}"
    assert page.evaluate(f"document.activeElement?.matches('{FIELD}') ?? false"), (
        f"Tab did not come back to the field: {walked}"
    )


def reads_an_article_then_follows_its_site(app: App, feeds: FeedStandin) -> Callable[..., None]:
    app.site.pages[ARTICLE] = article(ARTICLE_TITLE, LEDGER)
    postings = [page_posting(app, f"{BLOG}-{number}") for number in range(3)]
    feed = served_feed(feeds, BLOG, postings, title=SITE_NAME)
    feeds.lead(page_address(ARTICLE), feed)

    def walk(page: Page, base: str) -> None:
        # From the notes space the article is read and opened in the reading space; Back goes
        # back to the notes space. Opened again, the panel still offers the article's site,
        # whose subscription selects the subscription, by a step of its own.
        page.goto(f"{base}/#/notes")
        opened(page)
        entered(page, page_address(ARTICLE))
        shown(page, ".look-site")
        assert page.locator(f"{PANEL} .look-title").inner_text() == ARTICLE_TITLE
        assert SITE_NAME in page.locator(f"{PANEL} .look-site").inner_text()
        keeps_the_keyboard(page)
        before = where(page)
        page.locator(PRIMARY).click()
        link = landed(page, before, ITEM_LINK)
        assert item_of(app, link)["origin"] == {"kind": "link", "url": page_address(ARTICLE)}
        opened_in_reader(page, link, ARTICLE_TITLE)
        page.go_back()
        page.wait_for_function("(was) => location.hash === was", arg=before[0])
        page.go_forward()
        page.wait_for_function("(link) => location.hash === link", arg=link)
        opened(page)
        assert page.locator(f"{PANEL} .add-done").count() == 1, (
            "the panel opened again does not say the article was read"
        )
        before = where(page)
        page.locator(f"{PANEL} .look-site button").click()
        made = subscription_to(app, feed)
        landed(page, before, re.escape(SUBSCRIPTION_LINK.format(id=made["id"])))
        subscription_selected(page, made["id"])
        opened(page)
        assert page.locator(FIELD).input_value() == "", (
            "the panel kept the article though nothing of it is left to add"
        )

    return walk


def reads_an_entry_then_follows_the_feed(
    app: App, feeds: FeedStandin, sites: Sites
) -> Callable[..., None]:
    postings = [
        page_posting(app, f"{NOTES}-{number}", title=f"Field note {number}")
        for number in range(ENTRIES)
    ]
    feed = served_feed(feeds, NOTES, postings, title=NOTES_TITLE)
    sites.feeds.add(feed)
    folder = answered(app.client.post("/api/folders", json={"name": FOLDER}), "the folder")

    def walk(page: Page, base: str) -> None:
        # From the subscriptions space one of the feed's latest entries is read, and the feed
        # subscribed to afterwards into the folder and in the way chosen before.
        page.goto(f"{base}/#/subscriptions")
        opened(page)
        entered(page, feed)
        shown(page, ".look-entries")
        entries = page.locator(f"{PANEL} .look-entries li")
        assert entries.count() == ENTRIES, f"the panel shows {entries.count()} latest entries"
        page.locator(f"{PANEL} .add-choices select").select_option(label=FOLDER)
        page.locator(f"{PANEL} .add-choices .seg button").nth(1).click()
        before = where(page)
        entries.nth(1).locator("button").click()
        link = landed(page, before, ITEM_LINK)
        assert item_of(app, link)["origin"] == {"kind": "link", "url": postings[1].address}
        opened_in_reader(page, link, f"Page of {NOTES}-1")
        opened(page)
        assert entries.nth(1).locator(".add-done").count() == 1, (
            "the panel opened again does not say the entry was read"
        )
        assert page.locator(f"{PANEL} .add-choices select").input_value() == folder["id"]
        before = where(page)
        page.locator(PRIMARY).click()
        made = subscription_to(app, feed)
        landed(page, before, re.escape(SUBSCRIPTION_LINK.format(id=made["id"])))
        subscription_selected(page, made["id"])
        assert (made["folder"], made["follows"]) == (folder["id"], LISTS), (
            f"the subscription was made in {made['folder']}, following by {made['follows']}"
        )

    return walk


def reads_anyway_what_tells_nothing(app: App, sites: Sites) -> Callable[..., None]:
    app.site.pages[REFUSING] = article(REFUSING_TITLE, LEDGER)
    sites.refusing.add(page_address(REFUSING))

    def walk(page: Page, base: str) -> None:
        page.goto(f"{base}/#/read/all")
        opened(page)
        entered(page, page_address(REFUSING))
        shown(page, ".add-untold")
        assert "403" in page.locator(f"{PANEL} .add-untold").inner_text()
        before = where(page)
        page.locator(PRIMARY).click()
        link = landed(page, before, ITEM_LINK)
        assert item_of(app, link)["origin"] == {"kind": "link", "url": page_address(REFUSING)}
        opened_in_reader(page, link, REFUSING_TITLE)

    return walk


def gives_looks_up(app: App, looker: NotedLooker) -> Callable[..., None]:
    app.site.pages[ARTICLE] = article(ARTICLE_TITLE, LEDGER)
    for held in (HELD_ON_CANCEL, HELD_ON_ANOTHER):
        app.site.pages[held] = article(f"Page {held}", LEDGER)
        app.site.held[held] = Event()

    def given_up_soon(address: str, left: float, how: str) -> None:
        ended = waited_for(lambda: looker.ended_look(address), bool, f"the look left by {how}")
        assert ended is not None and ended[1], f"the look left by {how} was not given up"
        assert ended[0] - left < GIVEN_UP_WITHIN_SECONDS, (
            f"the look left by {how} went on {ended[0] - left:.1f} seconds on the service"
        )

    def walk(page: Page, base: str) -> None:
        # 取消 closes the panel, leaving the space as it was, and the service gives the look up;
        # another address given up the look before, whose answer, coming later, changes nothing.
        given_up: list[str] = []

        def failed(request: Request) -> None:
            if "/api/look?" in request.url:
                given_up.append(request.url)

        page.on("requestfailed", failed)
        page.goto(f"{base}/#/read/all")
        opened(page)
        before = where(page)
        entered(page, page_address(HELD_ON_CANCEL))
        page.locator(WAITING).wait_for()
        page.locator(f"{PANEL} .add-actions button").click()
        left = time.monotonic()
        page.wait_for_function(f"() => !document.querySelector('{PANEL}').open")
        assert where(page) == before, f"取消 took the window from {before} to {where(page)}"
        assert page.evaluate("document.activeElement?.matches('.sidebar-add') ?? false"), (
            "the keyboard did not go back to the sidebar's 添加 as the panel closed"
        )
        given_up_soon(page_address(HELD_ON_CANCEL), left, "取消")
        opened(page)
        assert page.locator(FIELD).input_value() == "", "the panel closed by 取消 kept its address"
        entered(page, page_address(HELD_ON_ANOTHER))
        page.locator(WAITING).wait_for()
        entered(page, page_address(ARTICLE))
        left = time.monotonic()
        shown(page, ".look-card")
        given_up_soon(page_address(HELD_ON_ANOTHER), left, "another address")
        app.site.held[HELD_ON_ANOTHER].set()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert page.locator(f"{PANEL} .look-title").inner_text() == ARTICLE_TITLE
        assert len(given_up) == 2, f"the page did not give up both looks: {given_up}"
        page.keyboard.press("Escape")
        page.wait_for_function(f"() => !document.querySelector('{PANEL}').open")

    return walk


def reads_a_file_dropped(app: App) -> Callable[..., None]:
    dropped = article(DROPPED_TITLE, LEDGER).decode()

    def walk(page: Page, base: str) -> None:
        page.goto(f"{base}/#/subscriptions")
        opened(page)
        before = where(page)
        page.evaluate(DROP, [DROPPED, dropped])
        link = landed(page, before, ITEM_LINK)
        assert item_of(app, link)["origin"] == {"kind": "upload", "name": DROPPED}
        opened_in_reader(page, link, DROPPED_TITLE)

    return walk


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_an_article_read_and_its_site_followed_each_land_the_window_by_one_step(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    built: Path,
    chrome: Path,
) -> None:
    app, _, _ = panel_app(start_app, feeds, monkeypatch)
    in_chrome(chrome, built, reads_an_article_then_follows_its_site(app, feeds))


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_feeds_entry_is_read_and_the_feed_followed_in_the_folder_and_way_chosen(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    built: Path,
    chrome: Path,
) -> None:
    app, sites, _ = panel_app(start_app, feeds, monkeypatch)
    in_chrome(chrome, built, reads_an_entry_then_follows_the_feed(app, feeds, sites))


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_what_tells_nothing_is_read_anyway_a_file_dropped_is_read_and_looks_are_given_up(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    built: Path,
    chrome: Path,
) -> None:
    app, sites, looker = panel_app(start_app, feeds, monkeypatch)
    in_chrome(
        chrome,
        built,
        reads_anyway_what_tells_nothing(app, sites),
        gives_looks_up(app, looker),
        reads_a_file_dropped(app),
    )
