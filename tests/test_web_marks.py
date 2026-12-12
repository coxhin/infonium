import time
from collections.abc import Callable
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, ViewportSize, expect, sync_playwright

from infonium.document import PDF_MEDIA_TYPE, Paragraph, document_of
from infonium.library import LOCAL_OWNER, Item, Link, Read, Settled, item_identity
from tests.built_app import app_and_service, built_into, listening
from tests.feed_standin import FeedStandin
from tests.foldering import made_folder, placed
from tests.notebook import passage
from tests.service import SITE, App, article, keep_sources
from tests.subscribing import admissions_ended, page_posting, served_feed, subscribed
from tests.test_notes import note_draft, note_of, written

# Reading marks and the trash in a browser (docs/reference.md, "Marks and the trash"): the app,
# built as it is served, against the service with its stand-ins, in Chrome at 1600 pixels. An
# item marked 稍后读 by its row's ⋯ leaves 新来源 and is listed under 稍后读; one archived by the
# press at the reader's head is pressed there, a press again clears it, and 撤销 and Ctrl+Z each
# put back exactly what was before, when the item was seen included; one moved to the trash by its
# row's ⋯ leaves every list it was in for 回收站's alone, and restored from there comes back as it
# was; and one moved there by the reader's ⋯ is deleted for good by the trash's bar after a
# question that names the note citing it, which still opens, its citation said to be of a deleted
# source. With the type 网页 chosen, the trash's press deletes the web pages its list shows and
# asked of, once the notes citing them are found, and neither its PDF nor a page moved to the trash
# from another window meanwhile.
APP_PORT = 9073
WINDOW = ViewportSize(width=1600, height=1000)
# How long the page and the service may take to show and keep what a press changed.
SETTLE_SECONDS = 10.0
LOOK_SECONDS = 0.1
# How long a list takes to be drawn once its address is the page's.
DRAWN_MILLISECONDS = 400
POSTINGS = 3
FEED = "marks"
FOLDER = "Harbour papers"
SOURCE = "Harbour log"
BLOCKS = [
    "The ferry left at a quarter past nine, and the harbour master wrote it down.",
    "Gulls followed the wake as far as the lighthouse.",
]
NOTE = "Harbour notes"
# The rows of items the list column shows, by their items.
LISTED_ITEMS = (
    "() => [...document.querySelectorAll('.library li[data-item]')].map((row) => row.dataset.item)"
)
TRASH_LIST = "#/read/trash"
SHOWN = ("Quay log", "Pier log")
UNSHOWN = "Tide tables"
LATER_TRASHED = "Breakwater log"


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def within[Seen](seconds: float, look: Callable[[], Seen], done: Callable[[Seen], bool]) -> Seen:
    # What is looked at, once it is done or the time is over.
    deadline = time.monotonic() + seconds
    seen = look()
    while not done(seen) and time.monotonic() < deadline:
        time.sleep(LOOK_SECONDS)
        seen = look()
    return seen


def entry_of(app: App, item: str) -> dict[str, Any]:
    response = app.client.get(f"/api/items/{item}")
    assert response.status_code == HTTPStatus.OK, f"an item was not served: {response.text}"
    entry: dict[str, Any] = response.json()
    return entry


def kept_as(app: App, item: str) -> dict[str, Any]:
    # What marking, the trash and restoring change of an item, as the service keeps it.
    entry = entry_of(app, item)
    return {field: entry[field] for field in ("mark", "folder", "seen", "trash")}


def listed_at(page: Page, link: str, expected: set[str]) -> set[str]:
    # The items the list at the link shows, once they are those expected or the time is over.
    page.evaluate("(link) => { location.hash = link; }", link)
    page.wait_for_function("(link) => location.hash === link", arg=link)
    page.locator(".library h2").first.wait_for()
    page.wait_for_timeout(DRAWN_MILLISECONDS)
    shown: set[str] = within(
        SETTLE_SECONDS, lambda: set(page.evaluate(LISTED_ITEMS)), lambda now: now == expected
    )
    return shown


def row_menu(page: Page, item: str) -> None:
    # Opens the menu of the item's row in the list on show by the row's ⋯.
    row = page.locator(f'.library li[data-item="{item}"]')
    row.locator("a").hover()
    row.locator(".row-menu").click()
    page.get_by_role("menu").wait_for()


def said(page: Page) -> str:
    line = page.locator(".undo-line .undo-said")
    line.wait_for()
    return line.inner_text()


def marks_later_from_a_row(page: Page, base: str, app: App, items: list[str]) -> None:
    first = items[0]
    page.goto(f"{base}/#/read/new")
    page.locator(f'.library li[data-item="{first}"]').wait_for()
    new_count = page.locator('.sidebar-tree li[data-key="new"] .new-count')
    expect(new_count, "新来源 does not count the new items").to_have_text(str(POSTINGS))
    row_menu(page, first)
    page.get_by_role("menuitemcheckbox", name="稍后读").click()
    page.locator(f'.library li[data-item="{first}"]').wait_for(state="detached")
    assert "稍后读" in said(page), "the line at the window's foot does not say what was done"
    expect(new_count, "新来源's count did not fall").to_have_text(str(POSTINGS - 1))
    later_count = page.locator('.sidebar-tree li[data-key="later"] small.marked-count')
    expect(later_count, "稍后读 does not count the item marked").to_have_text("1")
    page.locator('.sidebar-tree li[data-key="later"] > .row').click()
    page.wait_for_function("() => location.hash === '#/read/later'")
    page.locator(f'.library li[data-item="{first}"]').wait_for()
    kept = kept_as(app, first)
    assert kept["mark"] is not None and kept["mark"]["kind"] == "later", (
        f"the service does not keep the mark given by the row's menu: {kept}"
    )
    assert kept["seen"] is not None, "marking an item did not see it"


def archives_from_the_head_and_undoes(page: Page, base: str, app: App, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    archive = page.locator(".reading-head .reader-mark", has_text="归档")
    archive.wait_for()
    seen_at = within(SETTLE_SECONDS, lambda: kept_as(app, item)["seen"], bool)
    assert seen_at, "the reader did not see the item it showed"
    before = kept_as(app, item)

    def pressed(value: str) -> None:
        expect(archive, "归档 at the head is not pressed as the mark is").to_have_attribute(
            "aria-pressed", value
        )

    def mark_now() -> dict[str, Any] | None:
        mark: dict[str, Any] | None = kept_as(app, item)["mark"]
        return mark

    archive.click()
    pressed("true")
    archived = within(SETTLE_SECONDS, mark_now, lambda mark: mark is not None)
    assert archived is not None and archived["kind"] == "archive", "归档 at the head kept no mark"
    assert "归档" in said(page), "the line at the window's foot does not say what was done"
    page.locator(".undo-line button", has_text="撤销").click()
    pressed("false")
    assert within(SETTLE_SECONDS, lambda: kept_as(app, item), lambda kept: kept == before) == (
        before
    ), "撤销 did not put back the item's mark and when it was seen as they were"

    archive.click()
    pressed("true")
    archived = within(SETTLE_SECONDS, mark_now, lambda mark: mark is not None)
    archive.click()
    pressed("false")
    assert within(SETTLE_SECONDS, mark_now, lambda mark: mark is None) is None, (
        "pressing 归档 again did not clear the mark"
    )
    assert "移出归档" in said(page), "the line does not say the mark was cleared"
    page.keyboard.press("Control+z")
    pressed("true")
    assert within(SETTLE_SECONDS, mark_now, lambda mark: mark == archived) == archived, (
        "Ctrl+Z did not put back the mark with the time it was given"
    )
    assert kept_as(app, item)["seen"] == seen_at, "putting a mark back changed when it was seen"
    # Beside the item open, the sidebar selects the list and leaves the address the reader's.
    page.locator('.sidebar-tree li[data-key="archive"] > .row').click()
    page.locator(".library .list-head h2", has_text="归档").wait_for()
    page.locator(f'.library li[data-item="{item}"]').wait_for()


def trashes_and_restores(
    page: Page, base: str, app: App, items: list[str], hand_added: str, lists: dict[str, str]
) -> None:
    later, archived, trashed = items
    page.goto(f"{base}/{lists['subscription']}")
    page.locator(f'.library li[data-item="{trashed}"]').wait_for()
    before = kept_as(app, trashed)
    assert before["seen"] is None and before["mark"] is None, f"the item is not new: {before}"
    row_menu(page, trashed)
    page.get_by_role("menuitem", name="移到回收站").click()
    page.locator(f'.library li[data-item="{trashed}"]').wait_for(state="detached")
    assert "回收站" in said(page), "the line at the window's foot does not say what was done"
    rest = {later, archived}
    expected = {
        "#/read/all": {*rest, hand_added},
        "#/read/new": set(),
        "#/read/later": {later},
        "#/read/archive": {archived},
        "#/read/unfiled": {hand_added},
        lists["folder"]: rest,
        lists["subscription"]: rest,
        TRASH_LIST: {trashed},
    }
    shown = {link: listed_at(page, link, held) for link, held in expected.items()}
    assert shown == expected, f"an item moved to the trash did not leave every list: {shown}"
    row = page.locator(f'.library li[data-item="{trashed}"]')
    assert "还剩 30 天" in row.inner_text(), "the trash's row does not say the days left"
    assert kept_as(app, trashed)["trash"] is not None, "the service does not keep it in the trash"

    row_menu(page, trashed)
    page.get_by_role("menuitem", name="恢复").click()
    row.wait_for(state="detached")
    assert "已恢复" in said(page), "the line at the window's foot does not say what was done"
    assert within(SETTLE_SECONDS, lambda: kept_as(app, trashed), lambda kept: kept == before) == (
        before
    ), "an item restored did not come back as it was"
    back = {
        "#/read/new": {trashed},
        lists["folder"]: {*rest, trashed},
        lists["subscription"]: {*rest, trashed},
        TRASH_LIST: set(),
    }
    shown = {link: listed_at(page, link, held) for link, held in back.items()}
    assert shown == back, f"an item restored is not listed where it was: {shown}"


def deletes_for_good_and_the_note_opens(
    page: Page, base: str, app: App, item: str, note: str
) -> None:
    page.goto(f"{base}/#/items/{item}")
    page.locator(".reading-head .reader-more").click()
    page.get_by_role("menuitem", name="移到回收站").click()
    bar = page.locator(".trash-bar")
    bar.wait_for()
    assert "还剩 30 天" in bar.inner_text(), "the trash's bar does not say the days left"
    bar.locator(f'a[href="#/notes/{note}"]').wait_for()
    bar.get_by_role("button", name="永久删除").click()
    question = page.get_by_role("dialog")
    question.locator(".losing").wait_for()
    assert f"《{NOTE}》" in question.locator(".losing").inner_text(), (
        "the question does not name the note that loses citations"
    )
    question.locator("button.danger").click()
    page.wait_for_function("(link) => location.hash === link", arg=TRASH_LIST)
    gone = within(
        SETTLE_SECONDS,
        lambda: app.client.get(f"/api/items/{item}").status_code,
        lambda status: status == HTTPStatus.NOT_FOUND,
    )
    assert gone == HTTPStatus.NOT_FOUND, "the item deleted for good is still served"
    assert "已永久删除" in said(page), "the line at the window's foot does not say what was done"
    assert note_of(app, note)["deleted"], "the note does not say its passage's item was deleted"

    page.goto(f"{base}/#/notes/{note}")
    chip = page.locator('.notes-middle .note-text .passage-link.chip[data-standing="deleted"]')
    chip.wait_for()
    assert chip.get_attribute("data-revision") == "来源已删除", (
        "the citation of a deleted item does not say its source was deleted"
    )
    chip.click()
    page.wait_for_timeout(DRAWN_MILLISECONDS)
    assert page.evaluate("location.hash") == f"#/notes/{note}", (
        "the citation of a deleted item led somewhere"
    )


def kept_pdf(app: App, title: str) -> str:
    # An item kept as a PDF's would be once read, made in the library itself, as no PDF is read.
    now = datetime.now(UTC)
    url = f"{SITE}/source/{title.replace(' ', '-')}.pdf"
    item_id = item_identity(LOCAL_OWNER, url)
    document = document_of(
        item_id=item_id,
        extractor="test",
        snapshot="1" * 64,
        media_type=PDF_MEDIA_TYPE,
        blocks=[Paragraph(text=f"{title}: the tides of the week.", marks=[])],
    )
    reading = Read(title=title, document=document.id, attempt=Settled())
    with app.store.library(LOCAL_OWNER) as library:
        library.keep_item(Item(id=item_id, origin=Link(url=url), added=now, reading=reading))
        library.keep_document(document, now)
    return item_id


def trashed_now(app: App, item: str) -> None:
    response = app.client.put(f"/api/items/{item}/trash")
    assert response.status_code == HTTPStatus.OK, f"an item was not trashed: {response.text}"


def deletes_only_the_pages_shown_and_asked_of(page: Page, base: str, app: App) -> None:
    kept = keep_sources(app.store, LOCAL_OWNER, [(title, BLOCKS) for title in SHOWN])
    shown = [source.item for source in kept]
    [later] = [
        source.item for source in keep_sources(app.store, LOCAL_OWNER, [(LATER_TRASHED, BLOCKS)])
    ]
    unshown = kept_pdf(app, UNSHOWN)
    for item in (*shown, unshown):
        trashed_now(app, item)
    page.goto(f"{base}/{TRASH_LIST}")
    page.locator(f'.library li[data-item="{unshown}"]').wait_for()
    page.locator(".media-choice label", has=page.locator('input[value="web"]')).click()
    page.locator(f'.library li[data-item="{unshown}"]').wait_for(state="detached")
    press = page.locator(".list-head .trash-empty")
    expect(press, "the trash's press does not say what it deletes").to_have_text("删除这 2 个网页")
    held: list[Route] = []

    def notes_listed(url: str) -> bool:
        return url.endswith("/api/notes")

    def hold(route: Route) -> None:
        held.append(route)

    page.route(notes_listed, hold)
    press.click()
    question = page.get_by_role("dialog")
    confirm = question.locator("button.danger")
    expect(question, "the question does not wait for the notes").to_contain_text("正在查看")
    expect(confirm, "the press deletes before the notes are found").to_have_attribute(
        "aria-disabled", "true"
    )
    confirm.click(force=True)
    page.wait_for_timeout(DRAWN_MILLISECONDS)
    assert all(entry_of(app, item)["trash"] is not None for item in shown), (
        "items were deleted before the notes citing them were found"
    )
    # Meanwhile, another window moves another page to the trash.
    trashed_now(app, later)
    for route in held:
        route.continue_()
    page.unroute(notes_listed)
    expect(confirm, "the press stays still once the notes are found").to_have_attribute(
        "aria-disabled", "false"
    )
    text = question.inner_text()
    assert "这 2 个网页" in text and "清空" not in text, (
        f"the question does not say what it deletes, or says the trash is emptied: {text}"
    )
    expect(confirm).to_have_text("删除这 2 个网页")
    confirm.click()
    assert "已永久删除 2 篇" in said(page), "the line does not say how many were deleted"

    def statuses() -> set[int]:
        return {app.client.get(f"/api/items/{item}").status_code for item in shown}

    gone = within(SETTLE_SECONDS, statuses, lambda now: now == {HTTPStatus.NOT_FOUND})
    assert gone == {HTTPStatus.NOT_FOUND}, f"a page shown and asked of was not deleted: {gone}"
    assert entry_of(app, unshown)["trash"] is not None, "the PDF the list did not show was deleted"
    assert entry_of(app, later)["trash"] is not None, (
        "a page moved to the trash after the question was asked was deleted"
    )


def opened(browser: Browser, errors: list[str]) -> Page:
    page = browser.new_page(viewport=WINDOW)
    page.on("pageerror", lambda error: errors.append(str(error)))
    return page


def keeps_a_later_visit_to_the_trash(browser: Browser, built: Path, app: App) -> None:
    item = app.read_page("edition", article("First edition"))
    other = app.read_page("other", article("Other item"))
    for named in (item, other):
        trashed_now(app, named)
    errors: list[str] = []
    page = opened(browser, errors)
    page.clock.install()
    row = page.locator(f'.library li[data-item="{item}"]')
    question = page.get_by_role("dialog")
    confirm = question.locator("button.danger")
    notice = page.locator(".undo-line .undo-said")

    def another_edition(title: str) -> None:
        assert app.client.delete(f"/api/items/{item}/trash").status_code == HTTPStatus.OK
        assert app.read_page("edition", article(title)) == item
        trashed_now(app, item)

    def refresh_list(title: str) -> None:
        page.clock.fast_forward(61_000)
        expect(row).to_contain_text(title)

    with listening(app_and_service(built), APP_PORT) as base:
        page.goto(f"{base}/{TRASH_LIST}")
        row_menu(page, item)
        page.get_by_role("menuitem", name="永久删除…").click()
        # A retry of this question must still be about the first edition, even though the
        # list meanwhile reads the second from the service.
        page.route(
            lambda url: url.partition("?")[0] == f"{base}/api/items/{item}",
            lambda route: route.fulfill(status=503),
            times=1,
        )
        confirm.click()
        expect(question.get_by_role("alert")).to_contain_text("没有删除")
        another_edition("Second edition")
        refresh_list("Second edition")
        expect(question).to_contain_text("First edition")
        confirm.click()
        expect(question).to_be_hidden()
        expect(notice).to_contain_text("请重新确认")
        assert entry_of(app, item)["trash"] is not None

        row.locator("a").click()
        delete = page.locator(".trash-bar").get_by_role("button", name="永久删除")
        expect(delete).to_be_visible()
        page.locator(".list-head .trash-empty").click()
        another_edition("Third edition")
        refresh_list("Third edition")
        confirm.click()
        expect(notice).to_contain_text("已永久删除 1 篇")
        expect(notice).to_contain_text("请重新确认")
        assert app.client.get(f"/api/items/{other}").status_code == HTTPStatus.NOT_FOUND
        assert entry_of(app, item)["trash"] is not None

        # The open reader takes up the item left by emptying the trash. A stale question
        # of its own must also refresh the entry without waiting for the next poll.
        delete.click()
        expect(question).to_contain_text("Third edition")
        another_edition("Fourth edition")
        confirm.click()
        expect(question).to_be_hidden()
        expect(row).to_contain_text("Fourth edition")
        delete.click()
        expect(question).to_contain_text("Fourth edition")
        confirm.click()
        expect(row).to_have_count(0)
        assert app.client.get(f"/api/items/{item}").status_code == HTTPStatus.NOT_FOUND
    assert errors == []


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_deletion_keeps_a_later_visit_to_the_trash(
    app: App, built: Path, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            keeps_a_later_visit_to_the_trash(browser, built, app)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_webkit_a_deletion_keeps_a_later_visit_to_the_trash(
    app: App, built: Path, webkit: Browser
) -> None:
    keeps_a_later_visit_to_the_trash(webkit, built, app)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_items_are_marked_undone_trashed_restored_and_deleted_for_good(
    subscribing_app: App, feeds: FeedStandin, built: Path, chrome: Path
) -> None:
    app = subscribing_app
    postings = [page_posting(app, f"{FEED}-{number}") for number in range(POSTINGS)]
    view = subscribed(app, served_feed(feeds, FEED, postings), admit=POSTINGS)
    items = [posting["admission"]["item"]["id"] for posting in admissions_ended(app, view["id"])]
    assert len(items) == POSTINGS, f"the subscription did not read its postings: {items}"
    folder = made_folder(app, FOLDER)["id"]
    placed(app, folder, [view["id"]], [])
    [source] = keep_sources(app.store, LOCAL_OWNER, [(SOURCE, BLOCKS)])
    cited = passage(source.document, BLOCKS, [(0, 0, len(BLOCKS[0]))])
    note = written(app, note_draft(NOTE, "See [the ferry](passage:ferry).", [("ferry", cited)]))
    lists = {
        "folder": f"#/read/folders/{folder}",
        "subscription": f"#/read/subscriptions/{view['id']}",
    }
    errors: list[str] = []
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            marks_later_from_a_row(opened(browser, errors), base, app, items)
            archives_from_the_head_and_undoes(opened(browser, errors), base, app, items[1])
            trashes_and_restores(opened(browser, errors), base, app, items, source.item, lists)
            deletes_for_good_and_the_note_opens(
                opened(browser, errors), base, app, source.item, note["id"]
            )
            deletes_only_the_pages_shown_and_asked_of(opened(browser, errors), base, app)
        finally:
            browser.close()
    assert errors == [], f"the page failed: {errors}"
