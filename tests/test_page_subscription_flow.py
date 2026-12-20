from collections.abc import Callable
from pathlib import Path
from threading import Event
from xml.etree import ElementTree

import pytest
from playwright.sync_api import Browser, Page, sync_playwright

from infonium import api
from infonium.look import Looker
from infonium.medialook import looked_apart
from infonium.subscriptions import pageview, program
from infonium.subscriptions.discovery import Discovered, RoutesAsked
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import FeedStandin
from tests.service import App, as_owner, new_owner
from tests.subscribing import every_posting, listed, page_address, waited_for

APP_PORT = 9098
PAGE = page_address("magazine")
LOOK = "/api/look/page"
SUBSCRIPTIONS = "/api/subscriptions"
HTML = b"""
<!doctype html><html><head><title>Field notes</title></head><body>
<header><a href="/">Home</a></header>
<main>
<section id="news"><h2>Latest</h2>
<article><h3><a href="/first">Morning on the ridge</a></h3>
<p>The first report.</p><time datetime="2026-01-01"></time></article>
<article><h3><a href="/second">Beyond the river</a></h3></article>
</section>
<ul id="talks"><li><a href="/third">Spring talk</a></li>
<li><a href="/fourth">Autumn talk</a></li></ul>
<script>window.untrustedScript = true</script>
</main></body></html>
"""


@pytest.fixture
def magazine(
    start_app: Callable[..., App], feeds: FeedStandin, monkeypatch: pytest.MonkeyPatch
) -> App:
    app = start_app(poller=feeds.poller)
    app.site.pages["magazine"] = HTML

    def discover(
        address: str, rsshub: str, *, routes: RoutesAsked, limit: float, given_up: Event
    ) -> Discovered:
        return feeds.discovered(address, rsshub, routes)

    # Keep HTTP in the test process so the page comes from the same stand-in as
    # the look at the article. Use the real extractors, poller and storage.
    def answer(
        operation: program.Operation, *args: object, **kwargs: object
    ) -> program.FetcherAnswer:
        assert isinstance(operation, program.Page)
        return program.carried_out(operation, None)

    looker = Looker(app.store, discover, looked_apart, "https://example.test")
    monkeypatch.setattr(api, "looker", lambda: looker)
    monkeypatch.setattr(program, "answered_apart", answer)
    monkeypatch.setattr(
        program, "static_page", lambda address: (address, app.site.pages["magazine"].decode())
    )
    monkeypatch.setattr(api.poller(), "browser", Path("test-chrome"))
    monkeypatch.setattr(
        pageview,
        "dynamic_page",
        lambda address, *args, **kwargs: (address, app.site.pages["magazine"].decode()),
    )
    return app


def test_page_looks_and_rule_changes_belong_to_the_reader(magazine: App) -> None:
    client = magazine.client
    preview = client.post(LOOK, json={"address": PAGE})
    assert preview.status_code == 200 and "no-store" in preview.headers["cache-control"]
    look = preview.json()
    assert look["subscribed"] is None and look["count"] == 2
    assert look["entries"][0]["summary"] == "The first report."
    assert "untrustedScript" not in preview.text and listed(magazine) == []
    draft = {"address": PAGE, "page": look["rule"], "way": "lists", "admit": 0}
    made = client.post(SUBSCRIPTIONS, json=draft).json()
    sid = made["id"]
    path = f"{SUBSCRIPTIONS}/{sid}"
    assert made["page"] == look["rule"] and made["postings"] == 2
    assert client.post(LOOK, json={"address": PAGE}).json()["subscribed"] == sid
    assert client.post(SUBSCRIPTIONS, json=draft).json() == made
    with as_owner(new_owner()):
        assert client.post(LOOK, json={"address": PAGE}).json()["subscribed"] is None
        assert client.put(f"{path}/page", json=look["rule"]).status_code == 404
        assert listed(magazine) == []
    kept = every_posting(magazine, sid)
    magazine.site.pages["magazine"] = HTML.replace(b"article", b"div")
    assert client.post(f"{path}/poll").is_success
    failed = waited_for(
        lambda: client.get(path).json()["poll"],
        lambda poll: poll["kind"] == "failed",
        "a saved list that no longer matches",
    )
    assert failed["reason"] == pageview.PAGE_CHANGED and every_posting(magazine, sid) == kept
    assert client.put(f"{path}/page", json={"item": "a[href]"}).status_code == 400
    assert client.get(path).json()["page"] == look["rule"]
    assert client.put(f"{path}/paused", json={"paused": True}).is_success
    rule = {"item": "#talks > li", "dynamic": True}
    saved = client.put(f"{path}/page", json=rule).json()
    assert saved["follows"] == "paused" and saved["poll"]["kind"] == "settled"
    assert saved["page"]["dynamic"] and saved["id"] == sid
    postings = every_posting(magazine, sid)
    assert len(postings) == 4 and postings[2:] == kept
    opml = ElementTree.fromstring(client.get(f"{SUBSCRIPTIONS}/opml").content)
    entry = opml.find("./body/outline")
    assert entry is not None and entry.get("xmlUrl") == PAGE and "infoniumPage" in entry.attrib


@pytest.mark.parametrize("dynamic", [True, False])
def test_page_look_refuses_non_web_and_local_addresses(magazine: App, dynamic: bool) -> None:
    for address in ("file:///private", "rsshub://test/x", "http://127.0.0.1/", "http://[::1]/"):
        response = magazine.client.post(LOOK, json={"address": address, "dynamic": dynamic})
        assert response.status_code == 400, (address, response.text)
    assert not magazine.site.hits


def test_invalid_rules_never_start_a_browser(
    magazine: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("an invalid rule started a browser")

    monkeypatch.setattr(pageview, "dynamic_page", unexpected)
    rule = {"item": "article", "title": "a[href]", "dynamic": True}
    assert magazine.client.post(LOOK, json={"address": PAGE, "rule": rule}).status_code == 400
    assert (
        magazine.client.post(SUBSCRIPTIONS, json={"address": PAGE, "page": rule}).status_code == 400
    )
    assert listed(magazine) == []


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("page-feed-ui"), APP_PORT)


def pick_list(page: Page, address: str) -> None:
    field = page.locator("dialog.add-panel .add-field input")
    field.fill(address)
    field.press("Enter")
    feed = page.locator("dialog.add-panel .page-feed")
    feed.locator(".page-sample a", has_text="Morning on the ridge").wait_for()
    assert not page.evaluate("window.untrustedScript")
    feed.locator(".page-tools button").first.click()
    feed.locator(".page-picker button", has_text="Spring talk").click()
    feed.locator(".page-sample a", has_text="Autumn talk").wait_for()
    feed.locator(".page-tools button").last.click()
    item = feed.locator(".page-fields input").first
    item.fill("#missing")
    assert not feed.locator(".primary").count()
    item.press("Enter")
    feed.get_by_role("alert").wait_for()
    item.fill("#talks > li")
    item.press("Enter")
    feed.locator(".page-sample a", has_text="Spring talk").wait_for()
    feed.locator(".page-tools button").last.click()
    feed.locator(".page-render input").check()
    feed.locator(".page-sample a", has_text="Autumn talk").wait_for()
    assert feed.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
    feed.locator(".add-choices .seg button").last.click()
    feed.locator(".primary").click()
    page.wait_for_url("**/#/read/subscriptions/*")


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_add_pick_and_repair_the_same_page_in_chrome(
    magazine: App, built: Path, chrome: Path
) -> None:
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"{base}/#/subscriptions")
            page.locator(".rail-add").click()
            pick_list(page, PAGE)
            (feed,) = listed(magazine)
            assert feed["follows"] == "lists" and feed["page"]["dynamic"]
            assert feed["page"]["item"] == "#talks > li"
            page.goto(f"{base}/#/subscriptions/{feed['id']}")
            panel = page.locator(".subscription-panel")
            panel.locator(".panel-setting button[aria-expanded]").last.click()
            panel.locator(".page-tools button").first.click()
            panel.locator(".page-picker button", has_text="Morning on the ridge").click()
            panel.locator(".page-sample a", has_text="Beyond the river").wait_for()
            panel.locator(".page-feed .primary").click()
            panel.locator(".page-feed").wait_for(state="detached")
            (edited,) = listed(magazine)
            assert edited["id"] == feed["id"] and edited["postings"] == 4
            assert edited["page"]["dynamic"]
            # Export from the management screen. A re-import should follow the
            # selected list and keep the browser preference without back-reading.
            page.goto(f"{base}/#/subscriptions")
            with page.expect_download() as downloaded:
                page.locator(".feeds-opml button").last.click()
            path = downloaded.value.path()
            assert path and magazine.client.delete(f"{SUBSCRIPTIONS}/{feed['id']}").is_success
            page.locator(".feeds-opml input[type=file]").set_input_files(
                {"name": "pages.opml", "mimeType": "text/xml", "buffer": path.read_bytes()}
            )
            page.wait_for_function(
                "() => /1.*0.*0/.test("
                "document.querySelector('.feeds-opml [role=status]').textContent)"
            )
            (restored,) = listed(magazine)
            assert restored["page"] == edited["page"] and restored["postings"] == 2
            assert restored["follows"] == "lists"
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_page_list_fits_a_phone_in_webkit(magazine: App, built: Path, webkit: Browser) -> None:
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(
            viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True
        )
        page.goto(f"{base}/#/subscriptions")
        page.locator(".home-add:visible").click()
        page.locator("form.subscribe input").fill(PAGE)
        page.locator("form.subscribe select").select_option("0")
        page.locator("form.subscribe .primary").click()
        feed = page.locator(".page-feed")
        feed.locator(".page-sample a", has_text="Morning on the ridge").wait_for()
        assert page.locator(".page-missing").is_visible()
        assert not page.locator(".subscribe-options [role=alert]").count()
        feed.locator(".page-tools button").first.click()
        assert feed.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
        feed.locator(".page-picker button", has_text="Spring talk").click()
        feed.locator(".page-sample a", has_text="Autumn talk").wait_for()
        feed.locator(".primary").click()
        page.locator(".panel-head h2", has_text="Field notes").wait_for()
        assert listed(magazine)[0]["postings"] == 2
