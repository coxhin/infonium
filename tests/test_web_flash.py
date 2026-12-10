from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Locator, Page, Request, ViewportSize, expect, sync_playwright

from infonium.library import LOCAL_OWNER, item_identity
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import FeedStandin
from tests.model_standin import Rejection
from tests.service import LEDGER, SETTLE_SECONDS, App, keep_sources
from tests.subscribing import (
    admissions_ended,
    page_posting,
    poll_by_hand,
    polled,
    served_feed,
    subscribed,
)
from tests.test_flashes import (
    STEP,
    asked_for,
    failing,
    flash_reply,
    flash_text,
    holding,
    read_items,
    requests_made,
    side_flash,
    title_of,
)
from tests.test_preferences import preferences

# The flash view of the reading space's lists in a browser (docs/reference.md, "Flashes"): the
# app, built as it is served, against the service with its stand-ins. The switch at a list's
# head is one choice for every list, kept across a reload; a row's 写快讯 queues its flash,
# which the row shows waiting, being written and written, without a reload; a flash that failed
# says why and 重试 writes it; the line at a list's top writes every flash its rows lack; and
# once 自动写快讯 is on in the settings, an item a subscription brings shows its flash with
# nothing asked. A list asks for flashes only in their view and in sight, each row once as it is
# scrolled to, and while flashes are on their way one request at a time; and for all of them
# every minute, so that a flash written elsewhere shows within one.
APP_PORT = 9076
WINDOW = ViewportSize(width=1600, height=1000)
# How long the page has to show what the service tells it: a list asks for its flashes on their
# way every 1.5 seconds.
SHOWN_MILLISECONDS = SETTLE_SECONDS * 1000
TITLES, FLASHES = "标题", "快讯"
WRITE = "写快讯"
QUEUED = "排队中"
WRITING = "正在写快讯…"
REFUSED = "没写成\N{FULLWIDTH COLON}模型拒绝了这个请求。"
RETRY = "重试"
AUTO_FLASH = "自动写快讯"
EVERY_ITEM = "全部"
ON = "开"
FOLDER = "Batch"
FLASHES_PATH = "/api/flashes"
# How many items the list of the polling judgment holds: more than two of the pages of rows a
# list draws as it is scrolled.
MANY = 150
# The most items one reading of flashes names.
TOLD_AT_ONCE = 50
# How long the page is watched for readings it should not send, as a list on show would send one
# within 1.5 seconds; and for those it sends every 1.5 seconds while flashes are on their way.
QUIET_MILLISECONDS = 3000
TICKS_MILLISECONDS = 4500
# The notes space's segment of the switch between spaces.
NOTES_SPACE = 1
# How far the page's clock is moved on for a list to read all its rows' flashes again.
A_MINUTE = "01:00"
# The colour an element's words are drawn in, and the danger colour as the page draws it there.
COLOURS = (
    "(said) => { const probe = document.createElement('span');"
    " probe.style.color = 'var(--failure)'; said.parentElement.append(probe);"
    " const danger = getComputedStyle(probe).color; probe.remove();"
    " return [getComputedStyle(said).color, danger]; }"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def opened(page: Page, base: str, address: str) -> None:
    page.set_viewport_size(WINDOW)
    page.goto(f"{base}/{address}")
    page.locator(".library .list-views").wait_for()


def view_part(page: Page, name: str) -> Locator:
    return page.locator(".library .list-views").get_by_role("radio", name=name)


def row(page: Page, item_id: str) -> Locator:
    return page.locator(f'.library li[data-item="{item_id}"]')


def shown_flash(page: Page, item_id: str, text: str) -> None:
    expect(row(page, item_id).locator(".flash-text")).to_have_text(text, timeout=SHOWN_MILLISECONDS)


def with_chrome(chrome: Path, built: Path, app: App, look: Callable[[Page, str], None]) -> None:
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            look(browser.new_page(), base)
        finally:
            browser.close()


def foldered(app: App, name: str, item_ids: list[str]) -> str:
    made = app.client.post("/api/folders", json={"name": name})
    assert made.status_code == HTTPStatus.OK, made.text
    folder: str = made.json()["id"]
    placed = app.client.put(
        "/api/placements", json={"folder": folder, "subscriptions": [], "items": item_ids}
    )
    assert placed.status_code == HTTPStatus.NO_CONTENT, placed.text
    return folder


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_view_chosen_at_one_lists_head_is_every_lists_and_is_kept(
    start_app: Callable[..., App], feeds: FeedStandin, built: Path, chrome: Path
) -> None:
    app = start_app(poller=feeds.poller)
    app.model.reset(flash_reply)
    [item] = read_items(app, "kept-view")
    folder = foldered(app, FOLDER, [item])
    view = subscribed(app, served_feed(feeds, "kept", [page_posting(app, "kept-1")]), admit=1)
    admissions_ended(app, view["id"])

    def look(page: Page, base: str) -> None:
        opened(page, base, "#/read/all")
        expect(view_part(page, TITLES)).to_have_attribute("aria-checked", "true")
        assert page.locator(".library .flash-line, .library .flash-text").count() == 0, (
            "the title view shows how flashes stand"
        )
        view_part(page, FLASHES).click()
        expect(row(page, item).get_by_role("button", name=WRITE)).to_be_visible()
        for address in (
            "#/read/unfiled",
            f"#/read/folders/{folder}",
            f"#/read/subscriptions/{view['id']}",
        ):
            page.goto(f"{base}/{address}")
            expect(
                view_part(page, FLASHES), f"the flash view was not kept at {address}"
            ).to_have_attribute("aria-checked", "true")
        page.reload()
        expect(
            view_part(page, FLASHES), "the flash view was not kept across a reload"
        ).to_have_attribute("aria-checked", "true")
        view_part(page, TITLES).click()
        page.goto(f"{base}/#/read/all")
        expect(view_part(page, TITLES)).to_have_attribute("aria-checked", "true")
        expect(row(page, item)).to_be_visible()
        assert page.locator(".library .flash-line, .library .flash-text").count() == 0

    with_chrome(chrome, built, app, look)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_rows_flash_is_shown_queued_written_and_written_again_after_a_failure(
    start_app: Callable[..., App], built: Path, chrome: Path
) -> None:
    app = start_app()
    first, second, refused = read_items(app, "first", "second", "refused")
    gate = Event()
    app.model.reset(
        holding(
            gate,
            lambda title: title == title_of("first"),
            failing(title_of("refused"), Rejection(status=400, body="refused")),
        )
    )

    def look(page: Page, base: str) -> None:
        opened(page, base, "#/read/all")
        view_part(page, FLASHES).click()
        press = row(page, first).get_by_role("button", name=WRITE)
        press.focus()
        page.keyboard.press("Enter")
        expect(row(page, first).locator(".flash-state")).to_have_text(
            WRITING, timeout=SHOWN_MILLISECONDS
        )
        expect(
            row(page, first).locator(":scope > a"), "the keyboard did not go to the row"
        ).to_be_focused()
        row(page, second).get_by_role("button", name=WRITE).click()
        expect(row(page, second).locator(".flash-state")).to_have_text(QUEUED)
        gate.set()
        shown_flash(page, first, flash_text(title_of("first")))
        shown_flash(page, second, flash_text(title_of("second")))
        row(page, refused).get_by_role("button", name=WRITE).click()
        failure = row(page, refused).locator(".flash-failed")
        expect(failure).to_contain_text(REFUSED, timeout=SHOWN_MILLISECONDS)
        drawn, danger = failure.evaluate(COLOURS)
        assert drawn == danger, f"the failure is drawn in {drawn}, not the danger colour {danger}"
        app.model.reset(flash_reply)
        row(page, refused).get_by_role("button", name=RETRY).click()
        shown_flash(page, refused, flash_text(title_of("refused")))

    with_chrome(chrome, built, app, look)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_pages_line_writes_its_rows_flashes_and_auto_flash_writes_a_new_items(
    start_app: Callable[..., App], feeds: FeedStandin, built: Path, chrome: Path
) -> None:
    app = start_app(poller=feeds.poller)
    app.model.reset(flash_reply)
    items = read_items(app, "batch-1", "batch-2", "batch-3")
    folder = foldered(app, FOLDER, items)
    old = page_posting(app, "brought-old")
    view = subscribed(app, served_feed(feeds, "brought", [old]), admit=1)
    admissions_ended(app, view["id"])

    def look(page: Page, base: str) -> None:
        opened(page, base, f"#/read/folders/{folder}")
        view_part(page, FLASHES).click()
        line = page.locator(".library .flash-page-line")
        expect(line).to_contain_text("这一页有 3 篇没写快讯")
        line.get_by_role("button", name="写这 3 篇").click()
        for item, name in zip(items, ("batch-1", "batch-2", "batch-3"), strict=True):
            shown_flash(page, item, flash_text(title_of(name)))
        expect(line, "the line stayed once every flash was written").to_have_count(
            0, timeout=SHOWN_MILLISECONDS
        )
        page.goto(f"{base}/#/read/subscriptions/{view['id']}")
        page.locator(".library .flash-page-line").get_by_role("link", name="去设置").click()
        page.wait_for_function("() => location.hash === '#/settings/reading'")
        setting = page.get_by_role("radiogroup", name=AUTO_FLASH)
        expect(setting.get_by_role("radio", name="关")).to_have_attribute("aria-checked", "true")
        with page.expect_response(
            lambda answer: (
                answer.url.endswith("/api/preferences") and answer.request.method == "PATCH"
            )
        ):
            setting.get_by_role("radio", name=ON).click()
        expect(setting.get_by_role("radio", name=ON)).to_have_attribute("aria-checked", "true")
        assert preferences(app)["auto_flash"] is True, "自动写快讯 turned on was not kept"
        new = page_posting(app, "brought-new")
        served_feed(feeds, "brought", [new, old])
        at = feeds.clock.advance(STEP)
        poll_by_hand(app, view["id"])
        polled(app, view["id"], at)
        admissions_ended(app, view["id"])
        # The subscription's list is opened anew, so that it reads what the poll brought.
        page.goto(f"{base}/#/read/all")
        page.locator(".library .list-head h2", has_text=EVERY_ITEM).wait_for()
        page.goto(f"{base}/#/read/subscriptions/{view['id']}")
        shown_flash(page, item_identity(LOCAL_OWNER, new.address), flash_text(new.title))
        expect(page.locator(".library .flash-page-line")).to_have_count(0)
        expect(
            row(page, item_identity(LOCAL_OWNER, old.address)).get_by_role("button", name=WRITE)
        ).to_be_visible()

    with_chrome(chrome, built, app, look)


class FlashReads:
    # The items each reading of flashes that the page sends names, in the order sent.
    def __init__(self, page: Page) -> None:
        self.named: list[list[str]] = []
        page.on("request", self.heard)

    def heard(self, request: Request) -> None:
        address = urlsplit(request.url)
        if request.method == "GET" and address.path == FLASHES_PATH:
            self.named.append(parse_qs(address.query)["items"])


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_list_reads_flashes_in_their_view_in_sight_and_each_row_once_as_scrolled(
    start_app: Callable[..., App], built: Path, chrome: Path
) -> None:
    app = start_app()
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    kept = keep_sources(
        app.store, LOCAL_OWNER, [(f"Item {number:03}", [LEDGER[0]]) for number in range(MANY)]
    )

    def look(page: Page, base: str) -> None:
        reads = FlashReads(page)
        opened(page, base, "#/read/all")
        page.wait_for_timeout(QUIET_MILLISECONDS)
        assert reads.named == [], f"the title view read flashes: {reads.named}"
        view_part(page, FLASHES).click()
        line = page.locator(".library .flash-page-line")
        rows = page.locator(".library ul.items li[data-item]")
        expect(line).to_contain_text(f"这一页有 {rows.count()} 篇没写快讯")
        while rows.count() < MANY:
            drawn = rows.count()
            page.locator(".library .list-view").evaluate("(view) => view.scrollTo(0, 1e9)")
            expect(rows).not_to_have_count(drawn)
            expect(line).to_contain_text(f"这一页有 {rows.count()} 篇没写快讯")
        named = sorted(item for reading in reads.named for item in reading)
        assert named == sorted(source.item for source in kept), (
            f"scrolling the list read some rows' flashes again, or none: {len(named)} items named "
            f"for {MANY} rows"
        )
        first = rows.first.get_attribute("data-item")
        line.get_by_role("button", name=f"写这 {MANY} 篇").click()
        expect(row(page, str(first))).to_contain_text(WRITING, timeout=SHOWN_MILLISECONDS)
        held = len(reads.named)
        page.wait_for_timeout(TICKS_MILLISECONDS)
        ticks = reads.named[held:]
        assert 2 <= len(ticks) <= 4, (
            f"while flashes were on their way the list read {len(ticks)} times in "
            f"{TICKS_MILLISECONDS} ms, not one request every 1.5 seconds"
        )
        assert all(len(tick) <= TOLD_AT_ONCE and first in tick for tick in ticks), (
            "a reading of the flashes on their way named more than fifty, or not the one being "
            f"written: {[len(tick) for tick in ticks]}"
        )
        page.locator(".space-switch a").nth(NOTES_SPACE).click()
        page.wait_for_function("() => location.hash.startsWith('#/notes')")
        held = len(reads.named)
        page.wait_for_timeout(QUIET_MILLISECONDS)
        assert reads.named[held:] == [], "a list read flashes while another space was on show"

    try:
        with_chrome(chrome, built, app, look)
    finally:
        gate.set()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_flash_written_elsewhere_shows_within_a_minute_while_another_is_on_its_way(
    start_app: Callable[..., App], built: Path, chrome: Path
) -> None:
    app = start_app()
    gate = Event()
    held_title = title_of("held-on")
    app.model.reset(holding(gate, lambda title: title == held_title))
    held, elsewhere = read_items(app, "held-on", "elsewhere")
    asked_for(app, [held])
    requests_made(app, 1, "the request of the flash held on its way")

    def look(page: Page, base: str) -> None:
        page.clock.install()
        opened(page, base, "#/read/all")
        view_part(page, FLASHES).click()
        expect(row(page, held)).to_contain_text(WRITING, timeout=SHOWN_MILLISECONDS)
        unwritten = row(page, elsewhere).get_by_role("button", name=WRITE)
        expect(unwritten).to_be_visible()
        # Written in another window, as a list of this page did not ask for it.
        side_flash(app, elsewhere)
        page.wait_for_timeout(QUIET_MILLISECONDS)
        expect(unwritten, "the list read a row whose flash was not on its way").to_be_visible()
        page.clock.fast_forward(A_MINUTE)
        shown_flash(page, elsewhere, flash_text(title_of("elsewhere")))

    try:
        with_chrome(chrome, built, app, look)
    finally:
        gate.set()
