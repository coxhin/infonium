from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import BrowserContext, Locator, Page, Request, expect, sync_playwright

from infonium import api
from infonium.subscriptions.feed import UnreadableFeed
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import FeedStandin
from tests.service import App
from tests.subscribing import (
    admissions_ended,
    answered,
    listed,
    page_posting,
    served_feed,
    subscribed,
    subscription_path,
    waited_for,
)

# The app laid out for a phone (docs/reference.md, "On a phone"), in Safari's engine as an iPhone
# 15 Pro, against the service with its stand-ins: the tabs at the window's foot and what they tell;
# the layers of a tab, gone into by a press and out of by the back press at a layer's head and by
# Back; a tab's place kept while
# others are shown, and shown again without a request to the service; the tab on show pressed; a
# list, an item and a group of the settings opened cold by their addresses, and reloaded; a jump
# from a subscription's entry to the reading tab, with the back press and Back after it; and two
# subscriptions chosen and paused at once.
APP_PORT = 9071
DEVICE = "iPhone 15 Pro"
# How long a layer takes to ask what it shows the first time and to draw it, and how long after a
# tab comes back no request to the service may be made.
SETTLE_MILLISECONDS = 1000
# The tabs, in their order, by their names.
TABS = ["阅读", "笔记", "订阅", "设置"]
# What a tab's name is followed by, as a screen reader hears what the tab tells: a full-width comma.
HEARD_AFTER = "\uff0c"
READ, NOTES, SUBSCRIPTIONS, SETTINGS = range(len(TABS))
FOLDER = "论文"
PAPERS, BLOG, CHANNEL = "Alpha Papers", "Beta Blog", "Gamma Channel"
# Each subscription by the name of its feed, its title and how many items it reads.
FEEDS = {"alpha": (PAPERS, 3), "beta": (BLOG, 2), "gamma": (CHANNEL, 1)}
ESSAY_TITLE = "An Essay Read on a Phone"
PARAGRAPHS = 40
SCROLLED_PARAGRAPH = 20
ESSAY_PAGE = (
    f"<!DOCTYPE html><html><head><title>{ESSAY_TITLE}</title></head><body><article>"
    f"<h1>{ESSAY_TITLE}</h1>"
    + "".join(
        f"<p>Paragraph {number} of the essay. It runs for a few sentences so that the reader has "
        "lines to scroll past on a phone: the first says where it stands, the second what it is "
        f"about, and the third, again, that it is paragraph {number}.</p>"
        for number in range(1, PARAGRAPHS + 1)
    )
    + "</article></body></html>"
)
# A press on a link leaves the keyboard where it was, as Safari's does.
LAYER = "() => document.querySelector('.app').dataset.layer"
SHOWN = "() => document.querySelector('.app').dataset.space ?? 'settings'"


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


class Asked:
    # The requests the page makes of the service, from the moment it is told to listen.
    def __init__(self, page: Page) -> None:
        self.paths: list[str] = []
        page.on("request", self.heard)

    def heard(self, request: Request) -> None:
        if api.API_PREFIX in request.url:
            self.paths.append(f"{request.method} {request.url.split(api.API_PREFIX, 1)[1]}")

    def since(self, held: int) -> list[str]:
        return self.paths[held:]


def library(app: App, feeds: FeedStandin) -> dict[str, str]:
    # A folder holding a subscription; two subscriptions outside it, the last check of one of
    # which failed; each with its items read and new; and an essay long enough to scroll.
    client = app.client
    folder = answered(client.post("/api/folders", json={"name": FOLDER}), "making a folder")["id"]
    made: dict[str, str] = {}
    for name, (title, count) in FEEDS.items():
        postings = [
            page_posting(app, f"{name}-{number}", title=f"{title} {number}")
            for number in range(1, count + 1)
        ]
        view = subscribed(app, served_feed(feeds, name, postings, title=title), admit=count)
        admissions_ended(app, view["id"])
        made[name] = view["id"]
    placing = {"folder": folder, "subscriptions": [made["alpha"]], "items": []}
    placed = client.put("/api/placements", json=placing)
    assert placed.is_success, f"placing a subscription failed: {placed.status_code}"
    failing = next(view for view in listed(app) if view["id"] == made["gamma"])
    feeds.plan_polls(failing["feed"], UnreadableFeed("the feed answered 500"))
    client.post(f"{subscription_path(made['gamma'])}/poll")
    waited_for(
        lambda: next(view for view in listed(app) if view["id"] == made["gamma"])["poll"],
        lambda poll: poll["kind"] == "failed",
        "the failed check",
    )
    made["essay"] = app.read_page("phone-essay", ESSAY_PAGE.encode())
    return made


def tab(page: Page, which: int) -> Locator:
    return page.get_by_role("navigation", name="标签").get_by_role("link").nth(which)


def layer(page: Page) -> str:
    shown: str = page.evaluate(LAYER)
    return shown


def where(page: Page) -> tuple[str, int]:
    shown: tuple[str, int] = tuple(page.evaluate("[location.hash, history.length]"))
    return shown


def arrived(page: Page, link: str) -> None:
    page.wait_for_function("(link) => location.hash === link", arg=link)
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def back_press(page: Page) -> Locator:
    # The press at the head of the layer on show that leads to the layer above: the one in sight.
    return page.locator(".layer-back:visible")


def new_items(app: App, made: dict[str, str]) -> int:
    return sum(
        len(answered(app.client.get(f"{subscription_path(made[name])}/unseen"), "new items"))
        for name in FEEDS
    )


def tells_from_its_tabs(page: Page, base: str, app: App, made: dict[str, str]) -> None:
    # Each tab a link with its sign and name, the one on show marked; 订阅 tells of the failed
    # check, and 阅读 its count of new items while it is not on show, also to a screen reader.
    page.goto(f"{base}/#/read")
    expect(tab(page, SETTINGS)).to_be_visible()
    shown = [tab(page, which).inner_text().split("\n")[-1] for which in range(len(TABS))]
    assert shown == TABS, f"the tabs read {shown}"
    expect(tab(page, READ)).to_have_attribute("aria-current", "page")
    expect(tab(page, SUBSCRIPTIONS)).to_have_accessible_name(f"订阅{HEARD_AFTER}有订阅检查失败")
    expect(tab(page, SUBSCRIPTIONS).locator(".space-dot")).to_be_visible()
    expect(tab(page, READ)).to_have_accessible_name("阅读")
    tab(page, NOTES).click()
    arrived(page, "#/notes")
    count = new_items(app, made)
    assert count > 0, "the library holds no new item: a test's fault"
    expect(tab(page, NOTES)).to_have_attribute("aria-current", "page")
    expect(tab(page, READ)).not_to_have_attribute("aria-current", "page")
    expect(tab(page, READ).locator(".space-count")).to_have_text(str(count))
    expect(tab(page, READ)).to_have_accessible_name(f"阅读{HEARD_AFTER}{count} 篇新来源")


def goes_in_and_out(page: Page, base: str) -> None:
    # Into the reading tab's list of a subscription and an item of it, out by the back press,
    # which goes back where the step before is the layer above, and by Back; and into the import
    # and out again.
    page.goto(f"{base}/#/read")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "1"
    expect(page.get_by_role("heading", name="阅读", exact=True)).to_be_visible()
    page.locator(".reading-home [role=treeitem]", has_text=PAPERS).first.click()
    list_link = page.evaluate("location.hash")
    assert list_link.startswith("#/read/subscriptions/"), f"the row opened {list_link}"
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "2"
    expect(back_press(page)).to_have_accessible_name("返回“阅读”")
    expect(page.locator(".library .list-head h2")).to_contain_text(PAPERS)
    _, steps = where(page)
    page.locator(".library li[data-item] a").first.click()
    page.wait_for_function("() => location.hash.startsWith('#/items/')")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    item_link, _ = where(page)
    assert layer(page) == "3"
    expect(back_press(page)).to_have_accessible_name(f"返回“{PAPERS}”")
    back_press(page).click()
    arrived(page, list_link)
    assert layer(page) == "2"
    assert where(page) == (list_link, steps + 1), "the back press did not go back to the list"
    page.go_back()
    arrived(page, "#/read")
    assert layer(page) == "1", "Back from the list did not show the first layer"
    page.go_forward()
    arrived(page, list_link)
    page.go_forward()
    arrived(page, item_link)
    assert layer(page) == "3", "Forward did not show the item again"

    # The press that adds, on the first layer: the import, a step of its own at the same address.
    page.goto(f"{base}/#/read")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    _, steps = where(page)
    page.locator(".phone-home").get_by_role("button", name="导入一篇").click()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "add" and where(page) == ("#/read", steps + 1), "the import took no step"
    expect(page.get_by_role("heading", name="导入", exact=True)).to_be_visible()
    back_press(page).click()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "1", "the back press did not leave the import"
    page.go_forward()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "add", "Forward did not show the import again"
    page.go_back()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "1", "Back did not leave the import"


def keeps_each_tabs_place(page: Page, base: str, made: dict[str, str]) -> None:
    # The essay scrolled in the reading tab, the notes tab's list opened, the subscriptions tab
    # shown; then the reading tab again, and the notes tab: each as it was left, asking nothing.
    item_link = f"#/items/{made['essay']}"
    page.goto(f"{base}/{item_link}")
    page.locator("main p", has_text=f"Paragraph {PARAGRAPHS} of").wait_for()
    page.locator("main p", has_text=f"Paragraph {SCROLLED_PARAGRAPH} of").evaluate(
        "(block) => scrollTo(0, block.getBoundingClientRect().top + scrollY - 200)"
    )
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    top = page.evaluate("scrollY")
    assert top > 0, "the essay did not scroll"
    asked = Asked(page)
    tab(page, NOTES).click()
    arrived(page, "#/notes")
    page.locator(".phone-home a.notes-scope").first.click()
    arrived(page, "#/notes/all")
    tab(page, SUBSCRIPTIONS).click()
def steps_from_the_bare_address(page: Page, base: str) -> None:
    # Opened at the bare address, which shows the reading tab's first layer as #/read does: the
    # back press on a list gone into goes back, as Back does; the tab on show takes no step there;
    # and the import, a layer without an address of its own, is closed by the back press and by
    # the tab on show alike, each going back.
    page.goto(f"{base}/")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "1"
    _, steps = where(page)
    page.locator(".reading-home [role=treeitem]", has_text=PAPERS).first.click()
    page.wait_for_function("() => location.hash.startsWith('#/read/subscriptions/')")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    list_link, _ = where(page)
    back_press(page).click()
    arrived(page, "")
    assert layer(page) == "1" and where(page) == ("", steps + 1), "the back press took a step"
    page.go_forward()
    arrived(page, list_link)
    page.go_back()
    arrived(page, "")
    tab(page, READ).click()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert where(page) == ("", steps + 1), "the tab on show took a step at the bare address"
    for leave in (back_press(page), tab(page, READ)):
        page.locator(".phone-home").get_by_role("button", name="导入一篇").click()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert layer(page) == "add" and where(page) == ("", steps + 1), "the import took no step"
        leave.click()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert layer(page) == "1" and where(page) == ("", steps + 1), "the import was not left"
        page.go_forward()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert layer(page) == "add", "leaving the import did not go back"
        page.go_back()
        page.wait_for_timeout(SETTLE_MILLISECONDS)


    arrived(page, "#/subscriptions")
    for which, link, at in ((READ, item_link, "3"), (NOTES, "#/notes/all", "2")):
        held = len(asked.paths)
        tab(page, which).click()
        arrived(page, link)
        assert asked.since(held) == [], f"the tab {TABS[which]} shown again asked for more"
        assert layer(page) == at, f"the tab {TABS[which]} came back at another layer"
        if which == READ:
            assert abs(page.evaluate("scrollY") - top) <= 1, "the essay came back elsewhere"

    # The tab on show pressed: its first layer, a step of its own; pressed there, nothing more.
    _, steps = where(page)
    tab(page, NOTES).click()
    arrived(page, "#/notes")
    assert layer(page) == "1" and where(page) == ("#/notes", steps + 1)
    tab(page, NOTES).click()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert where(page) == ("#/notes", steps + 1), "the tab pressed at its first layer moved"


def opens_cold(context: BrowserContext, base: str, made: dict[str, str]) -> None:
    # A list, an item and a group of the settings, each by its address in a tab of its own, and
    # each reloaded.
    def subscriptions_list(page: Page) -> None:
        assert layer(page) == "2"
        expect(page.locator(".library .list-head h2")).to_contain_text(PAPERS)

    def item(page: Page) -> None:
        assert layer(page) == "3"
        expect(page.locator("main").get_by_role("heading", name=ESSAY_TITLE)).to_be_visible()
        expect(back_press(page)).to_have_accessible_name("返回“全部”")

    def models(page: Page) -> None:
        assert page.evaluate(SHOWN) == "settings" and layer(page) == "2"
        expect(page.get_by_role("heading", name="模型", exact=True, level=2)).to_be_visible()
        expect(back_press(page)).to_have_accessible_name("返回“设置”")

    checks: dict[str, Callable[[Page], None]] = {
        f"#/read/subscriptions/{made['alpha']}": subscriptions_list,
        f"#/items/{made['essay']}": item,
        "#/settings/models": models,
    }
    for link, check in checks.items():
        page = context.new_page()
        page.goto(f"{base}/{link}")
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        check(page)
        page.reload()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert page.evaluate("location.hash") == link
        check(page)
        page.close()


def jumps_from_an_entry(page: Page, base: str, made: dict[str, str]) -> None:
    # Jump ③: an entry of a subscription's panel opens its item in the reading tab, above the
    # subscription's list; the back press goes to that list, and Back to the item and the panel.
    panel_link = f"#/subscriptions/{made['alpha']}"
    page.goto(f"{base}/{panel_link}")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert layer(page) == "3"
    page.locator(".subscription-panel .panel-entries li a").first.click()
    page.wait_for_function("() => location.hash.startsWith('#/items/')")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    item_link, _ = where(page)
    assert page.evaluate(SHOWN) == "read" and layer(page) == "3", "the jump did not open the item"
    expect(tab(page, READ)).to_have_attribute("aria-current", "page")
    expect(back_press(page)).to_have_accessible_name(f"返回“{PAPERS}”")
    back_press(page).click()
    arrived(page, f"#/read/subscriptions/{made['alpha']}")
    assert layer(page) == "2"
    page.go_back()
    arrived(page, item_link)
    page.go_back()
    arrived(page, panel_link)
    assert page.evaluate(SHOWN) == "subscriptions" and layer(page) == "3", (
        "Back did not go to where the jump started"
    )


def pauses_two(page: Page, base: str, app: App, made: dict[str, str]) -> None:
    # 选择 in the list of every subscription; two ticked; 暂停 in the bar that stands in the tab
    # bar's place.
    page.goto(f"{base}/#/subscriptions/all")
    page.locator(".subscription-rows li").nth(len(FEEDS) - 1).wait_for()
    page.get_by_role("button", name="选择", exact=True).click()
    bar = page.locator(".select-bar")
    expect(bar).to_be_visible()
    expect(page.locator(".tab-bar")).to_be_hidden()
    for title in (PAPERS, BLOG):
        page.get_by_role("checkbox", name=f"选中“{title}”").check()
    expect(page.locator(".select-count")).to_have_text("已选 2 个")
    bar.get_by_role("button", name="暂停", exact=True).click()
    paused = waited_for(
        lambda: {view["id"] for view in listed(app) if view["follows"] == "paused"},
        lambda ids: len(ids) == 2,
        "the subscriptions paused",
    )
    assert paused == {made["alpha"], made["beta"]}, f"{paused} were paused"
    page.get_by_role("button", name="取消", exact=True).click()
    expect(bar).to_be_hidden()
    expect(page.locator(".tab-bar")).to_be_visible()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_phone_has_tabs_with_layers_that_keep_their_place(
    start_app: Callable[..., App], feeds: FeedStandin, built: Path
) -> None:
    app = start_app(poller=feeds.poller)
    made = library(app, feeds)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        if not Path(playwright.webkit.executable_path).exists():
            pytest.skip("Playwright's WebKit not found: run uv run playwright install webkit")
        browser = playwright.webkit.launch()
        try:
            device: dict[str, Any] = playwright.devices[DEVICE]
            context = browser.new_context(**device)
            tells_from_its_tabs(context.new_page(), base, app, made)
            goes_in_and_out(context.new_page(), base)
            keeps_each_tabs_place(context.new_page(), base, made)
            opens_cold(context, base, made)
            jumps_from_an_entry(context.new_page(), base, made)
            pauses_two(context.new_page(), base, app, made)
        finally:
            browser.close()
            steps_from_the_bare_address(context.new_page(), base)
