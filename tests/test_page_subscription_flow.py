import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Event
from xml.etree import ElementTree

import pytest
from playwright.sync_api import Browser, Page, sync_playwright

from infonium import api
from infonium.library import LOCAL_OWNER
from infonium.look import Looker
from infonium.medialook import looked_apart
from infonium.subscriptions import pageview, program
from infonium.subscriptions.discovery import Discovered, RoutesAsked
from infonium.subscriptions.feed import Feed
from infonium.subscriptions.subscription import PollUnderway, Subscriptions
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import FeedStandin
from tests.notebook import instant
from tests.service import FILLER, App, as_owner, new_owner
from tests.subscribing import (
    every_posting,
    listed,
    page_address,
    poll_by_hand,
    polled,
    served_feed,
    subscribed,
    viewed,
    waited_for,
)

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
    assert [entry["published"] for entry in look["entries"]] == ["2026-01-01", None]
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
        assert feed.locator(".page-sample time").get_attribute("datetime") == "2026-01-01"
        assert page.locator(".page-missing").is_visible()
        assert not page.locator(".subscribe-options [role=alert]").count()
        feed.locator(".page-tools button").first.click()
        assert feed.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
        feed.locator(".page-picker button", has_text="Spring talk").click()
        feed.locator(".page-sample a", has_text="Autumn talk").wait_for()
        feed.locator(".primary").click()
        page.locator(".panel-head h2", has_text="Field notes").wait_for()
        assert listed(magazine)[0]["postings"] == 2


ROUTE = "rsshub://rsshub/transform/html/" + PAGE.replace("/", "%2F") + "/item=article"


@pytest.mark.parametrize("first", ["page", "route", "discovered", "concurrent"])
def test_one_page_through_different_subscription_paths(
    magazine: App, feeds: FeedStandin, first: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    feeds.serve(ROUTE, Feed(title="Route", site=PAGE, postings=[]))
    alias = page_address("alias")
    feeds.lead(alias, ROUTE)
    drafts: dict[str, dict[str, object]] = {
        "page": {"address": PAGE, "page": {"item": "article"}},
        "route": {"address": ROUTE},
        "discovered": {"address": alias},
    }

    def add(source: str) -> str:
        made = magazine.client.post(SUBSCRIPTIONS, json={**drafts[source], "admit": 0})
        assert made.is_success, made.text
        return str(made.json()["id"])

    if first == "concurrent":
        both = Barrier(2, timeout=5)

        def together(address: str) -> tuple[str, str]:
            both.wait()
            return address, magazine.site.pages["magazine"].decode()

        with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
            patch.setattr(program, "static_page", together)
            ids = list(pool.map(add, ["page", "route"]))
    else:
        ids = [add(first)]
    for endpoint, asked in [("/api/look", ROUTE), ("/api/look/following", alias)]:
        look = magazine.client.post(endpoint, json={"address": asked}).json()
        assert look["address"] == ROUTE and look["subscribed"] == ids[0]
        assert look["name"] == "Field notes" and len(look["entries"]) == 2
    ids.extend(add(source) for source in drafts)
    assert len(set(ids)) == 1
    (saved,) = listed(magazine)
    assert saved["page"]["item"] == "article" and saved["postings"] == 2
    assert magazine.client.post(LOOK, json={"address": PAGE}).json()["subscribed"] == saved["id"]


def test_different_lists_of_a_legacy_page_survive_opml(magazine: App) -> None:
    endpoint = SUBSCRIPTIONS + "/opml"
    for name, route in [("News", ROUTE), ("Events", ROUTE.replace("=article", "=li"))]:
        assert magazine.client.post(endpoint, json={"address": route, "group": name}).json() is True
    xml = magazine.client.get(endpoint).content
    groups = ElementTree.fromstring(xml).findall("./body/outline")
    assert len(groups) == 2
    with as_owner(new_owner()):
        for expected in [True, False]:
            for group in groups:
                entry = group[0]
                data = {
                    "address": entry.attrib["xmlUrl"],
                    "group": group.attrib["text"],
                    "page": json.loads(entry.attrib["infoniumPage"]),
                }
                assert magazine.client.post(endpoint, json=data).json() is expected
        saved = listed(magazine)
        assert {s["page"]["item"] for s in saved} == {"article", "li"}
        assert len({s["folder"] for s in saved}) == 2
        assert all(s["postings"] == 2 and s["follows"] == "lists" for s in saved)


def test_export_also_cleans_titles_stored_before_xml_filtering(
    magazine: App, feeds: FeedStandin
) -> None:
    subscribed(magazine, served_feed(feeds, "plain", [], title="Plain"), admit=0)
    data = {"address": PAGE, "page": {"item": "article"}, "admit": 0}
    sid = magazine.client.post(SUBSCRIPTIONS, json=data).json()["id"]
    with magazine.store.write_transaction(LOCAL_OWNER) as transaction:
        subscriptions = Subscriptions(transaction)
        kept = subscriptions.subscription(sid)
        subscriptions.keep(kept.model_copy(update={"title": "News\x01desk"}))
    root = ElementTree.fromstring(magazine.client.get(SUBSCRIPTIONS + "/opml").content)
    entries = root.findall("./body/outline")
    assert {e.attrib["text"] for e in entries} == {"News desk", "Plain"}
    assert len([e for e in entries if "infoniumPage" in e.attrib]) == 1


@pytest.mark.parametrize("failed", [False, True])
def test_busy_renderer_defers_the_check_without_a_new_site_failure(
    magazine: App, feeds: FeedStandin, failed: bool
) -> None:
    rule = {"item": "article", "dynamic": True}
    data = {"address": PAGE, "page": rule, "admit": 0}
    sid = magazine.client.post(SUBSCRIPTIONS, json=data).json()["id"]
    if failed:
        magazine.site.pages["magazine"] = b"<p>No matches</p>"
        at = feeds.clock.advance(timedelta(seconds=1))
        poll_by_hand(magazine, sid)
        assert polled(magazine, sid, at)["poll"]["failures"] == 1
        magazine.site.pages["magazine"] = HTML
    last = viewed(magazine, sid)["poll"]
    at = feeds.clock.advance(timedelta(seconds=2))
    with program.BROWSER_SLOTS, program.BROWSER_SLOTS:
        poll_by_hand(magazine, sid)
        later = waited_for(
            lambda: viewed(magazine, sid)["poll"],
            lambda p: p["kind"] != "underway",
            "deferred check",
        )
        assert {**later, "due": last["due"]} == last
        assert at < instant(later["due"]) <= at + timedelta(minutes=1)
    retry = feeds.clock.advance(instant(later["due"]) - at)
    assert polled(magazine, sid, retry)["poll"]["kind"] == "settled"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_read_then_subscribe_preserves_the_choice(magazine: App, built: Path, chrome: Path) -> None:
    magazine.site.pages["magazine"] = HTML.replace(b"</main>", FILLER.encode() + b"</main>")
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"{base}/#/subscriptions")
            page.locator(".rail-add").click()
            panel = page.locator("dialog.add-panel")
            field = panel.locator(".add-field input")
            field.fill(PAGE)
            field.press("Enter")
            panel.locator(".page-sample a").first.wait_for()
            panel.locator(".page-tools button").first.click()
            panel.locator(".page-picker button", has_text="Spring talk").click()
            panel.locator(".page-sample a", has_text="Autumn talk").wait_for()
            panel.locator(".page-render input").check()
            panel.locator(".page-sample a", has_text="Autumn talk").wait_for()
            panel.locator(".add-actions button.primary").click()
            panel.wait_for(state="hidden")
            page.locator(".rail-add").click()
            assert field.input_value() == PAGE
            panel.locator(".page-sample a", has_text="Autumn talk").wait_for()
            assert panel.locator(".page-render input").is_checked()
            panel.locator(".page-feed .add-choices .seg button").last.click()
            panel.locator(".page-feed .primary").click()
            page.wait_for_url("**/#/read/subscriptions/*")
            (made,) = listed(magazine)
            assert made["page"]["item"] == "#talks > li" and made["page"]["dynamic"]
            assert made["page"]["picked"]
            page.locator(".rail-add").click()
            assert field.input_value() == ""
        finally:
            browser.close()


def test_picked_list_and_background_checks_skip_the_same_navigation(
    magazine: App, feeds: FeedStandin
) -> None:
    stories = b"""
    <section><ul><li><a href="/a">First</a></li><li><a href="/b">Second</a></li></ul></section>
    """
    menu = b"""
    <section role="navigation"><ul>
      <li><a href="/previous">Previous</a></li><li><a href="/next">Next</a></li>
    </ul></section>
    """
    magazine.site.pages["magazine"] = b"<main>" + stories + menu + b"</main>"
    preview = magazine.client.post(LOOK, json={"address": PAGE}).json()
    (group,) = preview["groups"]
    expected = {entry["address"] for entry in group["items"]}
    assert group["count"] == len(expected) == 2
    rule = {"item": group["items"][0]["selector"], "picked": True}
    picked = magazine.client.post(LOOK, json={"address": PAGE, "rule": rule}).json()
    assert {entry["address"] for entry in picked["entries"]} == expected
    data = {"address": PAGE, "page": picked["rule"], "admit": 0}
    sid = magazine.client.post(SUBSCRIPTIONS, json=data).json()["id"]
    before = every_posting(magazine, sid)
    assert {p["address"] for p in before} == expected
    for articles, state in [(stories, "settled"), (b"", "failed")]:
        magazine.site.pages["magazine"] = b"<main>" + articles + menu + b"</main>"
        at = feeds.clock.advance(timedelta(seconds=1))
        poll_by_hand(magazine, sid)
        assert polled(magazine, sid, at)["poll"]["kind"] == state
        assert every_posting(magazine, sid) == before


def test_an_interrupted_page_check_can_wait_for_a_slot_after_restart(
    magazine: App, feeds: FeedStandin
) -> None:
    data = {"address": PAGE, "page": {"item": "article", "dynamic": True}, "admit": 0}
    sid = magazine.client.post(SUBSCRIPTIONS, json=data).json()["id"]
    poller = api.poller()
    with magazine.store.write_transaction(LOCAL_OWNER) as transaction:
        subscriptions = Subscriptions(transaction)
        held = subscriptions.subscription(sid)
        cut_off = held.model_copy(update={"poll": PollUnderway(failures=2)})
        subscriptions.keep(cut_off)
    with program.BROWSER_SLOTS, program.BROWSER_SLOTS:
        poller.poll_in_background(LOCAL_OWNER, cut_off)
        waited_for(lambda: bool(poller.interrupted), bool, "retry after restart")
        assert viewed(magazine, sid)["poll"] == {"kind": "underway", "failures": 2}
    at = feeds.clock.advance(timedelta(minutes=1))
    assert polled(magazine, sid, at)["poll"]["kind"] == "settled"


def test_restoring_a_rule_after_editing_the_imported_list(magazine: App) -> None:
    endpoint = SUBSCRIPTIONS + "/opml"
    data = {"address": PAGE, "page": {"item": "article"}, "group": "News"}
    assert magazine.client.post(endpoint, json=data).json() is True
    (first,) = listed(magazine)
    path = f"{SUBSCRIPTIONS}/{first['id']}/page"
    edited = magazine.client.put(path, json={"item": "li"}).json()
    assert edited["id"] == first["id"] and edited["page"]["item"] == "li"
    assert magazine.client.post(endpoint, json=data).json() is True
    assert magazine.client.post(endpoint, json=data).json() is False
    restored = {s["page"]["item"]: s for s in listed(magazine)}
    assert restored["li"] == edited
    assert restored["article"]["id"] != edited["id"]
    assert restored["article"]["folder"] == first["folder"]


def test_a_manual_check_on_a_paused_page_waits_for_a_free_browser(
    magazine: App, feeds: FeedStandin
) -> None:
    data = {"address": PAGE, "page": {"item": "article", "dynamic": True}, "admit": 0}
    sid = magazine.client.post(SUBSCRIPTIONS, json=data).json()["id"]
    assert magazine.client.put(f"{SUBSCRIPTIONS}/{sid}/paused", json={"paused": True}).is_success
    feeds.clock.advance(timedelta(seconds=1))
    with program.BROWSER_SLOTS, program.BROWSER_SLOTS:
        poll_by_hand(magazine, sid)
        waited_for(
            lambda: bool(api.poller().interrupted),
            bool,
            "slot reservation",
        )
        assert viewed(magazine, sid)["poll"]["kind"] == "underway"
    at = feeds.clock.advance(timedelta(seconds=30))
    checked = polled(magazine, sid, at)
    assert checked["poll"]["kind"] == "settled" and checked["follows"] == "paused"
    feeds.clock.advance(timedelta(days=1))
    api.poller().begin_due_polls()
    assert viewed(magazine, sid) == checked


@pytest.mark.parametrize("encoded_first", [True, False])
def test_equivalent_page_addresses_and_old_routes_share_one_id(
    magazine: App, encoded_first: bool
) -> None:
    encoded, plain = page_address("%e7%ac%ac"), page_address("第")
    first, other = (encoded, plain) if encoded_first else (plain, encoded)
    rule = {"item": "article"}
    data = {"address": first, "page": rule, "admit": 0}
    saved = magazine.client.post(SUBSCRIPTIONS, json=data).json()
    assert magazine.client.post(LOOK, json={"address": other}).json()["subscribed"] == saved["id"]
    target = other.replace("%", "%25").replace("/", "%2F")
    route = f"rsshub://rsshub/transform/html/{target}/item=article"
    again = magazine.client.post(SUBSCRIPTIONS, json={"address": route, "admit": 0}).json()
    assert again["id"] == saved["id"]
    restored = magazine.client.post(SUBSCRIPTIONS + "/opml", json={"address": other, "page": rule})
    assert restored.json() is False
    assert listed(magazine) == [saved]


def test_preview_and_add_pick_the_matching_list_and_edits_cannot_duplicate_it(
    magazine: App,
) -> None:
    for tag in ["article", "li"]:
        backup = {"address": PAGE, "page": {"item": tag}}
        assert magazine.client.post(SUBSCRIPTIONS + "/opml", json=backup).json() is True
    before = listed(magazine)
    for item in before:
        sid = item["id"]
        rule = item["page"]
        look = magazine.client.post(LOOK, json={"address": PAGE, "rule": rule}).json()
        assert look["subscribed"] == sid
        data = {"address": PAGE, "page": rule, "admit": 0}
        assert magazine.client.post(SUBSCRIPTIONS, json=data).json()["id"] == sid
        route = ROUTE.replace("=article", "=" + rule["item"])
        assert (
            magazine.client.post("/api/look", json={"address": route}).json()["subscribed"] == sid
        )
    conflict = magazine.client.put(
        f"{SUBSCRIPTIONS}/{before[0]['id']}/page", json=before[1]["page"]
    )
    assert conflict.status_code == 400 and "already" in conflict.text
    unknown = {"item": "#talks > li"}
    preview = magazine.client.post(LOOK, json={"address": PAGE, "rule": unknown}).json()
    assert preview["subscribed"] is None
    ambiguous = magazine.client.post(SUBSCRIPTIONS, json={"address": PAGE, "page": unknown})
    assert ambiguous.status_code == 400
    assert listed(magazine) == before
