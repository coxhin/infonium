import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest
import uvicorn
from playwright.sync_api import Page, ViewportSize, sync_playwright
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from infonium import api
from infonium.subscriptions.discovery import Discovered, RoutesAsked
from tests.feed_standin import FeedStandin
from tests.service import SETTLE_SECONDS, App
from tests.subscribing import (
    admissions_ended,
    answered,
    feed_address,
    listed,
    page_posting,
    served_feed,
    subscribed,
    subscription_path,
    waited_for,
)

# The subscriptions space in a browser (docs/reference.md, "The subscriptions space"): the app,
# built as it is served, against the service with its stand-ins. A subscription's count of new
# items in the table lists those items alone in the reading space, also where that space has not
# been drawn yet; and a subscription answered after the window went to another space leaves the
# window there, its panel open for when the subscriptions space is shown again.
WEB = Path(__file__).parent.parent / "web"
LOOPBACK = "127.0.0.1"
APP_PORT = 9056
START_SECONDS = 10.0
POLL_SECONDS = 0.01
# How long the page takes to draw what it was answered.
SETTLE_MILLISECONDS = 1000
WINDOW = ViewportSize(width=1600, height=1000)
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES, SUBSCRIPTIONS = range(3)
FRESH_FEED = "fresh"
LATE_FEED = "late"
POSTINGS = 3
# The rows of items the list column shows, by their items.
LISTED_ITEMS = (
    "() => [...document.querySelectorAll('.library li[data-item]')].map((row) => row.dataset.item)"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # The app as `vite build` makes it, by the bundler the app is built with.
    node = shutil.which("node")
    vite = WEB / "node_modules" / "vite" / "bin" / "vite.js"
    if node is None or not vite.exists():
        pytest.skip("node or the app's own packages not found: run make install")
    folder = tmp_path_factory.mktemp("built")
    subprocess.run(
        [node, str(vite), "build", "--outDir", str(folder), "--emptyOutDir", "--logLevel", "warn"],
        cwd=WEB,
        env={**os.environ, "API_PORT": str(APP_PORT)},
        check=True,
        capture_output=True,
    )
    return folder


def app_and_service(built: Path) -> ASGIApp:
    # The service under its prefix, and the app's files beside it, as one origin.
    files = StaticFiles(directory=built, html=True)

    async def served(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(api.API_PREFIX):
            await api.app(scope, receive, send)
        else:
            await files(scope, receive, send)

    return served


@contextmanager
def listening(served: ASGIApp) -> Iterator[str]:
    # Served by uvicorn in this process on the loopback, beside the test's client of the same
    # service, which started it.
    config = uvicorn.Config(
        served, host=LOOPBACK, port=APP_PORT, lifespan="off", log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + START_SECONDS
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"uvicorn did not start on port {APP_PORT}")
        time.sleep(POLL_SECONDS)
    try:
        yield f"http://{LOOPBACK}:{APP_PORT}"
    finally:
        server.should_exit = True
        thread.join()


class HeldDiscovery:
    # The finding of one address's feed waits, once asked, until the test lets it go, as over a
    # slow link: the subscription is answered late. One the test never lets go ends with it.
    def __init__(self, feeds: FeedStandin, address: str) -> None:
        self.found = feeds.discovered
        self.address = address
        self.reached = Event()
        self.released = Event()

    def discovered(self, address: str, rsshub: str, routes: RoutesAsked) -> Discovered:
        if address == self.address:
            self.reached.set()
            self.released.wait(SETTLE_SECONDS)
        return self.found(address, rsshub, routes)


def where(page: Page) -> tuple[str, int]:
    shown: tuple[str, int] = tuple(page.evaluate("[location.hash, history.length]"))
    return shown


def lists_the_new_items_alone(page: Page, base: str, app: App, feeds: FeedStandin) -> None:
    # Of three items a subscription read, the oldest seen, its count in the table, followed from
    # a page where the reading space was never drawn, lists the two others alone.
    postings = [page_posting(app, f"{FRESH_FEED}-{number}") for number in range(POSTINGS)]
    view = subscribed(app, served_feed(feeds, FRESH_FEED, postings), admit=POSTINGS)
    read = [posting["admission"]["item"]["id"] for posting in admissions_ended(app, view["id"])]
    assert len(read) == POSTINGS, f"the subscription did not read its postings: {read}"
    answered(app.client.put(f"/api/items/{read[-1]}/seen"), "seeing an item")
    unseen = answered(app.client.get(f"{subscription_path(view['id'])}/unseen"), "its new items")
    assert sorted(unseen) == sorted(read[:-1]), f"the service counts other items as new: {unseen}"

    page.set_viewport_size(WINDOW)
    page.goto(f"{base}/#/subscriptions")
    count = page.locator(f'tr[data-subscription="{view["id"]}"] .col-fresh a')
    count.wait_for()
    assert count.inner_text() == str(len(unseen)), "the table counts other items as new"
    count.click()
    page.wait_for_function(
        "(link) => location.hash === link", arg=f"#/read/subscriptions/{view['id']}/new"
    )
    page.locator(".library li[data-item]").first.wait_for()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    shown: list[str] = page.evaluate(LISTED_ITEMS)
    assert sorted(shown) == sorted(unseen), (
        "S-M3: the count of new items, followed where the reading space was not drawn yet, did "
        f"not list the new items alone: {shown}, where {unseen} are new"
    )


def leaves_the_window_where_it_went(page: Page, base: str, app: App, held: HeldDiscovery) -> None:
    # A subscription asked for in the subscriptions space and answered after the window went to
    # the reading space leaves the window there, the keyboard too, and its panel is open when the
    # subscriptions space is shown again.
    page.set_viewport_size(WINDOW)
    page.goto(f"{base}/#/subscriptions")
    page.locator("tr[data-subscription]").first.wait_for()
    page.locator(".feeds-add").click()
    page.locator("form.subscribe input[type=text]").fill(held.address)
    page.locator("form.subscribe select").select_option("0")
    page.locator("form.subscribe button.primary").click()
    assert held.reached.wait(SETTLE_SECONDS), "the subscription's feed was not looked for"
    page.locator(".space-switch a").nth(READ).click()
    page.wait_for_function("() => !location.hash.startsWith('#/subscriptions')")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    page.locator(".space-switch a").nth(READ).focus()
    page.evaluate("document.activeElement.dataset.heldBefore = 'yes'")
    before = where(page)
    with page.expect_response(
        lambda response: (
            response.url.endswith("/api/subscriptions") and response.request.method == "POST"
        )
    ):
        held.released.set()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert where(page) == before, (
        f"S-M2: a subscription answered late took the window from {before} to {where(page)}"
    )
    assert page.evaluate("document.activeElement?.dataset.heldBefore") == "yes", (
        "S-M2: a subscription answered late took the keyboard"
    )
    made = waited_for(
        lambda: [view for view in listed(app) if view["feed"] == held.address],
        bool,
        "the late subscription",
    )[0]
    page.locator(".space-switch a").nth(SUBSCRIPTIONS).click()
    page.wait_for_function("(link) => location.hash === link", arg=f"#/subscriptions/{made['id']}")
    page.locator(".subscription-panel h2", has_text=made["title"]).wait_for()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_count_lists_new_items_alone_and_a_late_subscription_leaves_the_window(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    built: Path,
    chrome: Path,
) -> None:
    held = HeldDiscovery(feeds, feed_address(LATE_FEED))
    monkeypatch.setattr(feeds, "discovered", held.discovered)
    app = start_app(poller=feeds.poller)
    served_feed(feeds, LATE_FEED, [page_posting(app, LATE_FEED)], title="A Feed Found Late")
    try:
        with listening(app_and_service(built)) as base, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
            try:
                lists_the_new_items_alone(browser.new_page(), base, app, feeds)
                leaves_the_window_where_it_went(browser.new_page(), base, app, held)
            finally:
                browser.close()
    finally:
        held.released.set()
