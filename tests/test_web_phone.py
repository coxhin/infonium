from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import BrowserContext, Locator, Page, Request, expect, sync_playwright

from infonium import api
from infonium.accounts.account import AccountStore
from infonium.accounts.throttle import Throttle
from infonium.subscriptions.feed import UnreadableFeed
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import Clock, FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER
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
from tests.test_notes import note_draft, written

# The app laid out for a phone (docs/reference.md, "On a phone"), in Safari's engine as an iPhone
# 15 Pro, against the service with its stand-ins: the tabs at the window's foot and what they tell;
# the layers of a tab, gone into by a press and out of by the back press at a layer's head and by
# Back, from the bare address too; a tab's place kept while others are shown, and shown again
# without a request to the service; the tab on show pressed, on a layer with an address and on
# one without; a list, an item and a group of the settings opened cold by their addresses, and
# reloaded; a jump from a subscription's entry to the reading tab, with the back press and Back
# after it; where the keyboard lands as an item or a note is opened and left; no blank under a
# short list after every tab was shown; two subscriptions chosen and paused at once, the keyboard
# and Escape in the choosing, and the choosing ended as the list empties. And with accounts, a
# note being written as the session ends, left, and shown again by the notice.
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
# How far the page reaches below the window: nothing where all it shows fits in the window.
BELOW = "() => document.documentElement.scrollHeight - innerHeight"
BELOW_READ_HOME = """() => {
    const home = document.querySelector('.space[data-space="read"] .phone-home');
    const tabs = document.querySelector('.tab-bar');
    const contentEnd = home.getBoundingClientRect().bottom + scrollY + tabs.offsetHeight;
    return document.documentElement.scrollHeight - Math.ceil(Math.max(innerHeight, contentEnd));
}"""
NOTE_TITLE = "A Note Kept on a Phone"
ADMIN = "admin"
PASSWORD = "a ferry at nine"
# What is typed in a new note while the session that keeps it ends, and what the list says of it.
WORDS = "Words typed as the session ended"
NOT_KEPT = "新笔记\uff0c还没有保存"
# How long the editor takes to try to keep what was typed, and to be refused.
REFUSED_MILLISECONDS = 10_000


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
    expect(page.locator(".tab-bar")).to_be_hidden()
    back_press(page).click()
    arrived(page, list_link)
    assert layer(page) == "2"
    expect(tab(page, READ)).to_be_visible()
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


def keeps_each_tabs_place(page: Page, base: str, made: dict[str, str]) -> None:
    # The essay scrolled in the reader, then a jump to the notes tab and a switch to subscriptions.
    # The notes list and the essay each come back where they were left, asking nothing.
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
    page.evaluate("location.hash = '#/notes'")
    arrived(page, "#/notes")
    page.locator(".phone-home a.notes-scope").first.click()
    arrived(page, "#/notes/all")
    tab(page, SUBSCRIPTIONS).click()
    arrived(page, "#/subscriptions")
    held = len(asked.paths)
    tab(page, NOTES).click()
    arrived(page, "#/notes/all")
    assert asked.since(held) == [], "coming back to the notes list asked for more"
    assert layer(page) == "2", "the notes tab came back at another layer"

    # The tab on show pressed: its first layer, a step of its own; pressed there, nothing more.
    _, steps = where(page)
    tab(page, NOTES).click()
    arrived(page, "#/notes")
    assert layer(page) == "1" and where(page) == ("#/notes", steps + 1)
    tab(page, NOTES).click()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert where(page) == ("#/notes", steps + 1), "the tab pressed at its first layer moved"

    held = len(asked.paths)
    tab(page, READ).click()
    arrived(page, item_link)
    assert asked.since(held) == [], "coming back to the essay asked for more"
    assert layer(page) == "3", "the reading tab came back at another layer"
    assert abs(page.evaluate("scrollY") - top) <= 1, "the essay came back elsewhere"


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
        expect(page.locator(".tab-bar")).to_be_hidden()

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
    expect(page.locator(".tab-bar")).to_be_hidden()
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


def lands_the_keyboard(page: Page, base: str, made: dict[str, str], note: str) -> None:
    # Enter on an item's row: the keyboard on the item's heading, and still there once the reader
    # has drawn it; the back press: on the item's row. Enter on a note's row: on the back press
    # at the note's head, once the editor has drawn it.
    page.goto(f"{base}/#/read/all")
    row = page.locator(f".library li[data-item='{made['essay']}'] > a")
    row.focus()
    page.keyboard.press("Enter")
    heading = page.locator("main").get_by_role("heading", name=ESSAY_TITLE)
    expect(heading).to_be_focused()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    expect(heading).to_be_focused()
    back_press(page).click()
    expect(row).to_be_focused()
    page.goto(f"{base}/#/notes/all")
    note_row = page.locator(f".notes-list a[href='#/notes/{note}']")
    note_row.focus()
    page.keyboard.press("Enter")
    expect(back_press(page)).to_have_accessible_name("返回“全部笔记”")
    expect(back_press(page)).to_be_focused()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    expect(back_press(page)).to_be_focused()


def leaves_no_blank_under_a_short_list(page: Page, base: str, made: dict[str, str]) -> None:
    # Every tab shown in turn, a list of each, and then a short one again: the page ends where
    # what it shows does, with nothing of the layers out of sight stretching it.
    short = f"#/read/subscriptions/{made['gamma']}"
    page.goto(f"{base}/#/read")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    tour = ("#/read", short, "#/notes", "#/notes/all", "#/subscriptions", "#/subscriptions/all")
    for link in (*tour, "#/settings", "#/read", short):
        page.evaluate("(link) => { location.hash = link; }", link)
        arrived(page, link)
        # The reading home now includes the reading-mark and trash scopes and can scroll.
        # The short lists still fit, and hidden layers must not extend any page.
        below = BELOW_READ_HOME if link == "#/read" else BELOW
        assert page.evaluate(below) <= 0, f"the page runs on below what {link} shows"


def pauses_two(page: Page, base: str, app: App, made: dict[str, str]) -> None:
    # 选择 in the list of every subscription, which hands the keyboard to 取消; two ticked; 暂停
    # in the bar that stands in the tab bar's place; 取消, which hands it back to 选择; and
    # Escape, which ends the choosing as 取消 does.
    page.goto(f"{base}/#/subscriptions/all")
    page.locator(".subscription-rows li").nth(len(FEEDS) - 1).wait_for()
    select = page.get_by_role("button", name="选择", exact=True)
    cancel = page.get_by_role("button", name="取消", exact=True)
    select.click()
    expect(cancel).to_be_focused()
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
    cancel.click()
    expect(bar).to_be_hidden()
    expect(page.locator(".tab-bar")).to_be_visible()
    expect(select).to_be_focused()
    select.click()
    expect(bar).to_be_visible()
    page.keyboard.press("Escape")
    expect(bar).to_be_hidden()
    expect(select).to_be_focused()


def chooses_until_none_is_left(page: Page, base: str, app: App) -> None:
    # The paused two chosen in the list of the paused, and resumed: the list is left empty, and
    # the choosing ends, with what was done said under it.
    page.goto(f"{base}/#/subscriptions/paused")
    page.locator(".subscription-rows li").nth(1).wait_for()
    page.get_by_role("button", name="选择", exact=True).click()
    for title in (PAPERS, BLOG):
        page.get_by_role("checkbox", name=f"选中“{title}”").check()
    bar = page.locator(".select-bar")
    bar.get_by_role("button", name="继续", exact=True).click()
    waited_for(
        lambda: [view for view in listed(app) if view["follows"] == "paused"],
        lambda views: views == [],
        "the subscriptions resumed",
    )
    expect(bar).to_be_hidden()
    expect(page.locator(".tab-bar")).to_be_visible()
    expect(page.locator(".feeds-main > .feeds-said")).to_have_text("已继续 2 个订阅。")


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_phone_has_tabs_with_layers_that_keep_their_place(
    start_app: Callable[..., App], feeds: FeedStandin, built: Path
) -> None:
    app = start_app(poller=feeds.poller)
    made = library(app, feeds)
    note = written(app, note_draft(NOTE_TITLE, "The words of the note.", []))["id"]
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        if not Path(playwright.webkit.executable_path).exists():
            pytest.skip("Playwright's WebKit not found: run uv run playwright install webkit")
        browser = playwright.webkit.launch()
        try:
            device: dict[str, Any] = playwright.devices[DEVICE]
            context = browser.new_context(**device)
            tells_from_its_tabs(context.new_page(), base, app, made)
            goes_in_and_out(context.new_page(), base)
            steps_from_the_bare_address(context.new_page(), base)
            keeps_each_tabs_place(context.new_page(), base, made)
            opens_cold(context, base, made)
            jumps_from_an_entry(context.new_page(), base, made)
            lands_the_keyboard(context.new_page(), base, made, note)
            leaves_no_blank_under_a_short_list(context.new_page(), base, made)
            pauses_two(context.new_page(), base, app, made)
            chooses_until_none_is_left(context.new_page(), base, app)
        finally:
            browser.close()


def signs_in(page: Page, base: str, first: bool) -> None:
    # Through the entrance, and the first time past the welcome an account sees once.
    page.goto(f"{base}/")
    page.get_by_label("名字").fill(ADMIN)
    page.get_by_label("密码", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    if first:
        start = page.get_by_role("button", name="开始使用")
        expect(start).to_be_visible()
        start.click()
    expect(tab(page, READ)).to_be_visible()


def writes_as_the_session_ends(page: Page, context: BrowserContext) -> None:
    # A new note begun in the notes tab, and words typed in it, as the session ends: the editor
    # tries to keep them, is refused, and the notice that the session ended comes.
    page.get_by_role("button", name="新建笔记").locator("visible=true").click()
    editor = page.locator(".notes-middle [contenteditable=true]")
    editor.click()
    context.clear_cookies()
    page.keyboard.type(WORDS)
    expect(page.locator(".ended-notice")).to_be_visible(timeout=REFUSED_MILLISECONDS)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_phone_shows_again_the_note_being_written_as_the_session_ended(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    built: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The note left by another tab while an item is open in the reading tab, and by Back:
    # 显示这篇笔记 in the notice shows it in the notes tab with the words typed, which the list
    # shows as a note not yet kept meanwhile.
    monkeypatch.setattr(api.settings, "accounts", True)
    store = AccountStore(tmp_path / DATA_FOLDER)
    monkeypatch.setattr(api, "account_store", lambda: store)
    throttle = Throttle(clock=Clock(datetime.now(UTC)))
    monkeypatch.setattr(api, "throttle", lambda: throttle)
    store.add(ADMIN, PASSWORD, datetime.now(UTC))
    app = start_app(poller=feeds.poller)
    signed = app.client.post("/api/session", json={"name": ADMIN, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    essay = app.read_page("phone-essay", ESSAY_PAGE.encode())
    try:
        with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
            if not Path(playwright.webkit.executable_path).exists():
                pytest.skip("Playwright's WebKit not found: run uv run playwright install webkit")
            browser = playwright.webkit.launch()
            try:
                device: dict[str, Any] = playwright.devices[DEVICE]
                for by_a_tab in (True, False):
                    context = browser.new_context(**device)
                    page = context.new_page()
                    signs_in(page, base, first=by_a_tab)
                    if by_a_tab:
                        page.evaluate("(link) => { location.hash = link; }", f"#/items/{essay}")
                        page.locator("main").get_by_role("heading", name=ESSAY_TITLE).wait_for()
                        page.evaluate("location.hash = '#/notes'")
                    else:
                        tab(page, NOTES).click()
                    arrived(page, "#/notes")
                    writes_as_the_session_ends(page, context)
                    if by_a_tab:
                        tab(page, READ).click()
                        arrived(page, f"#/items/{essay}")
                    else:
                        page.go_back()
                        arrived(page, "#/notes")
                        assert layer(page) == "1", "Back did not leave the note"
                        # The notice stands over the first layer's head on a phone.
                        page.evaluate("location.hash = '#/notes/all'")
                        arrived(page, "#/notes/all")
                        expect(page.locator(".notes-list")).to_contain_text(NOT_KEPT)
                    expect(page.get_by_text(WORDS)).to_be_hidden()
                    page.get_by_role("button", name="显示这篇笔记").click()
                    page.wait_for_timeout(SETTLE_MILLISECONDS)
                    assert page.evaluate(SHOWN) == "notes" and layer(page) == "3", (
                        "the notice did not show the note"
                    )
                    expect(page.locator(".notes-middle [contenteditable=true]")).to_contain_text(
                        WORDS
                    )
                    expect(page.get_by_text(WORDS)).to_be_visible()
                    context.close()
            finally:
                browser.close()
    finally:
        store.close()
