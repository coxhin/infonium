import codecs
import re
from collections.abc import Callable
from pathlib import Path
from threading import Event

import pytest
from playwright.sync_api import FilePayload, Page, ViewportSize, sync_playwright

from infonium.subscriptions.discovery import Discovered, RoutesAsked
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import FeedStandin
from tests.service import SETTLE_SECONDS, App, as_owner, new_owner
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
APP_PORT = 9056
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
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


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
        with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
            try:
                lists_the_new_items_alone(browser.new_page(), base, app, feeds)
                leaves_the_window_where_it_went(browser.new_page(), base, app, held)
            finally:
                browser.close()
    finally:
        held.released.set()


@pytest.mark.chrome
@pytest.mark.enable_socket
@pytest.mark.parametrize(
    ("encoding", "signature", "declaration"),
    [
        ("utf-8", b"", "UTF-8"),
        ("utf-16-le", codecs.BOM_UTF16_LE, "UTF-16"),
        ("utf-16-be", codecs.BOM_UTF16_BE, "UTF-16"),
        ("cp1252", b"", "windows-1252"),
    ],
)
def test_opml_imports_folders_and_exports_the_whole_account(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    built: Path,
    chrome: Path,
    encoding: str,
    signature: bytes,
    declaration: str,
) -> None:
    from xml.etree import ElementTree

    app = start_app(poller=feeds.poller)
    alpha = served_feed(feeds, "alpha", [page_posting(app, "old-posting")], title="A & B")
    beta = served_feed(feeds, "beta", [])
    existing = subscribed(app, beta, admit=0)
    other = new_owner()
    with as_owner(other):
        private = subscribed(app, served_feed(feeds, "private", []), admit=0)
        other_subscriptions = listed(app)
    source = f"""<?xml version="1.0" encoding="{declaration}"?><opml version="2.0"><body>
       <outline text="Café &amp; Arts"><outline text="Nested">
       <outline xmlUrl="{alpha}"/><outline xmlUrl="{alpha}"/>
       <outline xmlUrl="{beta}"/><outline type="rss" text="Missing"/>
       </outline></outline></body></opml>"""
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page()
            page.goto(f"{base}/#/subscriptions")
            file = page.locator(".feeds-opml input[type=file]")
            upload: FilePayload = {
                "name": "feeds.opml",
                "mimeType": "text/xml",
                "buffer": signature + source.encode(encoding),
            }
            status_text = "document.querySelector('.feeds-opml [role=status]').textContent"
            # Keep the visible list at its pre-import contents through the first download.
            page.route(
                "**/api/subscriptions",
                lambda route: (
                    route.fulfill(json=[existing])
                    if route.request.method == "GET"
                    else route.continue_()
                ),
            )
            file.set_input_files(upload)
            page.wait_for_function(f"() => /1.*2.*1/.test({status_text})")
            page.locator(".feeds-opml li", has_text="Missing").wait_for()
            folders = app.client.get("/api/folders").json()
            assert [f["name"] for f in folders] == ["Café & Arts"]
            views = {v["feed"]: v for v in listed(app)}
            assert views[alpha]["folder"] == folders[0]["id"]
            assert views[beta]["folder"] == existing["folder"]
            assert app.client.get("/api/items").json() == []
            page.locator(".feeds-filter").fill("no matching subscription")
            with page.expect_download() as downloaded:
                page.locator(".feeds-opml button").last.click()
            path = downloaded.value.path()
            assert path
            assert re.match(rb"""<\?xml [^?]*encoding=["']UTF-8["']""", path.read_bytes())
            exported = ElementTree.parse(path)
            group = exported.find("./body/outline[@text='Café & Arts']")
            assert group is not None
            assert exported.find(f".//outline[@xmlUrl='{private['feed']}']") is None
            nested = group.find("outline")
            assert nested is not None
            assert nested.attrib == {
                "type": "rss",
                "text": "A & B",
                "xmlUrl": alpha,
                "htmlUrl": views[alpha]["site"],
            }
            assert exported.find(f"./body/outline[@xmlUrl='{beta}']") is not None
            file.set_input_files(path)
            page.wait_for_function(f"() => /0.*2.*0/.test({status_text})")
            # The management tab still lists beta after a different client unsubscribes.
            assert app.client.delete(subscription_path(existing["id"])).status_code == 204
            file.set_input_files(path)
            page.wait_for_function(f"() => /1.*1.*0/.test({status_text})")
            assert {v["feed"] for v in listed(app)} == {alpha, beta}
            file.set_input_files({**upload, "buffer": b"<opml>"})
            page.locator(".feeds-opml li", has_text="OPML").wait_for()
            # A rejected byte sequence or DTD must fail before any feed or folder is added.
            for bad in (
                b'<?xml version="1.0" encoding="not-a-charset"?><opml/>',
                b"<opml><body>\xff</body></opml>",
            ):
                file.set_input_files({**upload, "buffer": bad})
                page.locator(".feeds-opml li", has_text="UTF-8").wait_for()
            dtd = f'<!DOCTYPE opml><opml><body><outline xmlUrl="{alpha}"/></body></opml>'
            file.set_input_files(
                {**upload, "buffer": codecs.BOM_UTF16_BE + dtd.encode("utf-16-be")}
            )
            page.locator(".feeds-opml li", has_text="有效").wait_for()
            if encoding == "utf-16-be":
                file.set_input_files({**upload, "buffer": bytes(8 * 1024 * 1024 + 1)})
                page.locator(".feeds-opml li", has_text="8 MiB").wait_for()
            assert len(listed(app)) == 2
            with as_owner(other):
                assert listed(app) == other_subscriptions
                assert app.client.get("/api/folders").json() == []
        finally:
            browser.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_publication_days_keep_their_calendar_date_in_subscription_lists(
    subscribing_app: App, feeds: FeedStandin, built: Path, chrome: Path
) -> None:
    app = subscribing_app
    posts = [page_posting(app, name) for name in ("dated", "undated")]
    app.site.pages["dated"] = app.site.pages["dated"].replace(
        b"</head>", b'<meta property="article:published_time" content="2020-03-01"></head>'
    )
    sid = subscribed(app, served_feed(feeds, "dates", posts), admit=2)["id"]
    admissions_ended(app, sid)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(timezone_id="America/Los_Angeles", viewport=WINDOW)
            for path, selector in [
                (f"read/subscriptions/{sid}", ".subscription-items [data-posting]"),
                (f"subscriptions/{sid}", ".subscription-panel [data-posting]"),
                (f"read/subscriptions/{sid}/new", ".library .items li[data-item]"),
            ]:
                page.goto(f"{base}/#/{path}")
                rows = page.locator(selector)
                rows.nth(1).wait_for(timeout=5000)
                shown = rows.filter(has_text="Posting dated").locator("time")
                assert shown.get_attribute("datetime") == "2020-03-01"
                assert shown.inner_text() == "2020年3月1日"
                assert shown.get_attribute("title") == "2020年3月1日"
                assert rows.filter(has_text="Posting undated").locator("time").count() == 0
        finally:
            browser.close()
