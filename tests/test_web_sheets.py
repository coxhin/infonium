import time
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import (
    Browser,
    FloatRect,
    Locator,
    Page,
    Request,
    ViewportSize,
    expect,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from tests.built_app import app_and_service, built_into, listening
from tests.notebook import passage
from tests.service import OVERVIEW, App
from tests.test_notes import note_draft, notes, written
from tests.test_preferences import changed
from tests.translation_standin import translated_whole, translating

# The reader's side column, over the source on hover and as a sheet on a phone. The app is
# built as it is served, against the service with its stand-ins. With a mouse the column's edge
# is its one control: pointed at, it previews the folded column, and pressed, it pins the column
# and folds it again from the same spot, while the keys go on scrolling the reader. On a wide
# touch screen a press in the reader's bar folds it instead. In WebKit simulating an iPhone
# 15 Pro the sheet sits at the foot of the window. Dragging its handle opens it at half height,
# another drag takes it to full height and another collapses it to its handle, and a
# citation pressed in the digest at full height brings it down to half, the passage glowing in view
# above it. Changing the language after scrolling away keeps the reader where they moved. A row's
# ⋯ rises as an action sheet over where the phone's bar of tabs stands, which
# 取消 and Escape close, the keyboard back on the ⋯; deleting a note is asked in an action sheet
# too, with the keyboard on 取消: 取消 and the dimmed page send nothing, a second press made where
# the first asked the question answers nothing while it rises, and 删除 pressed once it has risen
# deletes the note. WebKit takes the drag from a mouse. Chrome also tries a touch on a tab.
APP_PORT = 9072
DEVICE = "iPhone 15 Pro"
# How long after the first press of a double press the second is made, in milliseconds: as a
# finger makes it, long after the question has risen, and before it may be answered.
DOUBLE_PRESS_MS = 250
# Longer than the mouse rests on the edge before the preview opens, and stays away before it closes.
PREVIEW_MS = 400
# An iPad on its side, with no trackpad.
TABLET = ViewportSize(width=1366, height=1024)
PARAGRAPHS = 40
FAR = 30
ESSAY = "".join(
    f"<p>Paragraph {number} of the essay on tides. It runs for a few sentences so that the reader "
    "has lines to scroll past: the first says where it stands, the second what it is about, and "
    f"the third, again, that it is paragraph {number}.</p>"
    + (
        "<p>The far paragraph, the longest of all, which the digest cites: the harbour master "
        "wrote down the hour of every tide for forty years, and the ledgers are kept in the town "
        "library to this day, where anyone may read them.</p>"
        if number == FAR
        else ""
    )
    for number in range(1, PARAGRAPHS + 1)
)
ESSAY_PAGE = (
    "<!DOCTYPE html><html><head><title>An Essay on Tides</title></head><body><article>"
    f"<h1>An Essay on Tides</h1>{ESSAY}</article></body></html>"
)
NOTE_TITLE = "Tide notes"
# A sheet that has settled at the height it says: no change of its height under way, and its height
# the one the stylesheet gives that height, which the sheet measures by.
SETTLED = """(height) => {
  const sheet = document.querySelector('aside.side');
  const measure = sheet?.querySelector(`.sheet-heights > [data-height="${height}"]`);
  return sheet?.dataset.sheet === height && sheet.getAnimations().length === 0 &&
    Math.abs(sheet.getBoundingClientRect().height - measure.getBoundingClientRect().height) < 1;
}"""
# Where the passage the reader's glow lies over is drawn, if it lies over the element's words.
GLOWING_IN = """(element) => {
  for (const [name, highlight] of CSS.highlights) {
    if (!name.startsWith('anchor-')) continue;
    for (const range of highlight) {
      if (element.contains(range.startContainer)) {
        const { top, bottom } = range.getBoundingClientRect();
        return { top, bottom };
      }
    }
  }
  return null;
}"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def read_essay(app: App) -> tuple[str, str]:
    # The essay read, with its digest, which cites the far paragraph, and a note citing it.
    item = app.read_page("sheets-essay", ESSAY_PAGE.encode())
    digest = app.client.post(f"/api/items/{item}/digest", json=OVERVIEW)
    assert digest.status_code == 200, f"the digest was not written: {digest.text}"
    document: dict[str, Any] = app.client.get(f"/api/items/{item}/document").json()
    blocks = [block.get("text", "") for block in document["blocks"]]
    far = next(at for at, text in enumerate(blocks) if text.startswith("The far paragraph"))
    cited = passage(document["id"], blocks, [(far, 0, 40)])
    note = written(app, note_draft(NOTE_TITLE, "See [the ledgers](passage:far).", [("far", cited)]))
    return item, note["id"]


def settled(page: Page, height: str) -> None:
    page.wait_for_function(SETTLED, arg=height)


def box(locator: Locator) -> FloatRect:
    found = locator.bounding_box()
    assert found is not None, f"{locator} is not drawn"
    return found


def window(page: Page) -> ViewportSize:
    size = page.viewport_size
    assert size is not None, "the page has no window of its own"
    return size


def drag(page: Page, from_y: float, to_y: float) -> None:
    # A finger on the handle, moved over a fifth of a second in twelve steps, and let go.
    x = window(page)["width"] / 2
    page.mouse.move(x, from_y)
    page.mouse.down()
    for step in range(1, 13):
        page.mouse.move(x, from_y + (to_y - from_y) * step / 12)
        page.wait_for_timeout(16)
    page.mouse.up()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_the_side_preview_waits_for_the_mouse_to_rest_and_to_stay_away(
    app: App, built: Path, webkit: Browser
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport={"width": 1100, "height": 800}, reduced_motion="reduce")
        page.clock.install()
        page.goto(f"{base}/#/items/{item}")
        edge = page.locator(".side-edge")
        expect(edge).to_have_attribute("aria-expanded", "false")
        # Stop the clock once the reader is up. Even on a busy machine we can now look one
        # millisecond before each change, and again when it is due.
        page.clock.pause_at(time.time() + 60)
        page.mouse.move(1090, 400)
        page.clock.run_for(249)
        expect(edge).to_have_attribute("aria-expanded", "false")
        page.clock.run_for(1)
        expect(edge).to_have_attribute("aria-expanded", "true")
        page.mouse.move(500, 400)
        page.clock.run_for(259)
        expect(edge).to_have_attribute("aria-expanded", "true")
        page.clock.run_for(1)
        expect(edge).to_have_attribute("aria-expanded", "false")


def previews_the_side_column(page: Page, base: str, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    side = page.locator("aside.side")
    edge = side.locator(".side-edge")
    line = page.locator("main p[data-block]", has_text="Paragraph 15 of")
    line.wait_for()
    expect(page.locator(".side-fold")).to_have_count(1)
    expect(side).to_have_css("width", "408px")
    # Its sign stands in line with the tabs, and stays there whatever the column does.
    sign, head = box(edge.locator(".sign")), box(side.locator(".side-head"))
    assert sign["y"] + sign["height"] / 2 == head["y"] + head["height"] / 2
    edge.click()
    expect(side).to_have_css("width", "24px")
    expect(side.get_by_role("tab")).to_have_count(0)
    page.wait_for_function("() => !document.querySelector('.app').getAnimations().length")
    # The mouse is on the edge still. The column does not spring open under it, and the next
    # press there would unfold it.
    page.mouse.move(box(edge)["x"] + 12, 200)
    page.wait_for_timeout(PREVIEW_MS)
    expect(edge).to_have_attribute("aria-expanded", "false")
    assert box(edge.locator(".sign")) == sign
    line.evaluate("line => line.scrollIntoView({block: 'center'})")
    before = box(line)
    reader = box(page.locator("main"))

    def away() -> None:
        page.mouse.move(before["x"], before["y"])

    def preview() -> None:
        edge.hover()
        expect(edge).to_have_attribute("aria-expanded", "true")
        expect(side).to_have_css("width", "408px")

    # Crossing the edge does nothing. Even a full preview leaves the reader where it was.
    edge.hover()
    away()
    page.wait_for_timeout(350)
    expect(edge).to_have_attribute("aria-expanded", "false")
    preview()
    assert box(line) == before and box(page.locator("main")) == reader
    expect(side.get_by_role("tab")).to_have_text(["摘要", "对话", "笔记"])
    # A drag can leave the preview and come back. Where the mouse stops on
    # release decides whether the column stays, even without another move.
    chat = side.get_by_role("tab", name="对话")
    chat.hover()
    page.mouse.down()
    away()
    page.wait_for_timeout(400)
    expect(edge).to_have_attribute("aria-expanded", "true")
    side.hover()
    page.mouse.up()
    page.wait_for_timeout(400)
    expect(edge).to_have_attribute("aria-expanded", "true")
    chat.hover()
    page.mouse.down()
    away()
    page.mouse.up()
    expect(edge).to_have_attribute("aria-expanded", "false")

    preview()
    chat.click()
    away()
    expect(edge).to_have_attribute("aria-expanded", "false")
    expect(side.get_by_role("tab")).to_have_count(0)
    assert box(line) == before

    # The focus of a field or a menu keeps the column in reach even off the edge.
    preview()
    question = side.locator(".composer:visible textarea")
    question.fill("还没有问完")
    away()
    page.wait_for_timeout(400)
    expect(question).to_be_focused()
    expect(edge).to_have_attribute("aria-expanded", "true")
    line.click()
    expect(edge).to_have_attribute("aria-expanded", "false")
    preview()
    expect(question).to_have_value("还没有问完")
    side.locator(".model-choice").click()
    away()
    page.wait_for_timeout(400)
    expect(edge).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(edge).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Escape")
    expect(edge).to_be_focused()
    page.wait_for_timeout(PREVIEW_MS)
    expect(edge).to_have_attribute("aria-expanded", "false")
    # Left on the edge, the keyboard does not hold open what the mouse comes to see.
    preview()
    away()
    expect(edge).to_have_attribute("aria-expanded", "false")

    # The first repeat must find the tools, even before Tab is released.
    page.keyboard.press("Shift+Tab")
    page.keyboard.down("Tab")
    expect(edge).to_be_focused()
    page.keyboard.down("Tab")
    expect(chat).to_be_focused()
    page.keyboard.up("Tab")
    # The keys held down for a while, the preview stays too.
    page.keyboard.down("Shift")
    page.keyboard.down("Tab")
    expect(edge).to_be_focused()
    page.wait_for_timeout(PREVIEW_MS)
    expect(edge).to_have_attribute("aria-expanded", "true")
    # Escape wins even while Tab is still down. Releasing it is not another visit.
    page.keyboard.press("Escape")
    expect(edge).to_have_attribute("aria-expanded", "false")
    page.keyboard.up("Tab")
    page.keyboard.up("Shift")
    page.wait_for_timeout(PREVIEW_MS)
    expect(edge).to_have_attribute("aria-expanded", "false")
    preview()
    away()
    expect(edge).to_have_attribute("aria-expanded", "false")

    # Focus alone leaves the column folded. Another visit by Tab previews it again.
    page.keyboard.press("Shift+Tab")
    edge.focus()
    page.wait_for_timeout(PREVIEW_MS)
    expect(edge).to_have_attribute("aria-expanded", "false")
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    expect(edge).to_be_focused()
    expect(edge).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Enter")
    expect(side).to_have_attribute("data-column", "unfolded")
    page.keyboard.press("Enter")
    expect(side).to_have_attribute("data-column", "folded")
    expect(edge).to_be_focused()
    page.wait_for_timeout(PREVIEW_MS)
    expect(edge).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(edge).to_have_attribute("aria-expanded", "false")
    # Choosing a note removes the menu under a stationary mouse. It is back over
    # the column, and the editor must still be there when the reader reaches it.
    preview()
    side.get_by_role("tab", name="笔记").click()
    side.get_by_role("button", name="换一篇笔记来记").click()
    page.get_by_role("menu").get_by_text(NOTE_TITLE, exact=True).click()
    editor = side.locator(".note-text")
    editor.wait_for()
    page.wait_for_timeout(400)
    expect(editor).to_be_visible()
    side.locator(".model-choice").click()
    away()
    page.wait_for_timeout(400)
    expect(edge).to_have_attribute("aria-expanded", "true")
    line.click()
    expect(edge).to_have_attribute("aria-expanded", "false")

    preview()
    edge.click()
    away()
    expect(side).to_have_attribute("data-column", "unfolded")
    expect(side).to_have_css("width", "408px")
    assert box(edge.locator(".sign")) == sign
    page.reload()
    expect(edge).to_have_attribute("aria-expanded", "true")
    edge.click()
    away()
    preview()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(edge).to_have_count(0)
    expect(side).to_have_attribute("data-sheet", "collapsed")


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_folded_column_opens_over_the_reader(
    app: App, built: Path, chrome: Path
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            previews_the_side_column(browser.new_page(), base, item)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_folded_column_opens_over_the_reader(
    app: App, built: Path, webkit: Browser
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base:
        previews_the_side_column(webkit.new_page(reduced_motion="reduce"), base, item)


def keeps_the_keys_for_the_reader(page: Page, base: str, item: str) -> None:
    # The edge stands outside what the reader scrolls, and the mouse may have left the keyboard in
    # the list or in the column: after a press on the edge, and once the column is put away, the
    # keys scroll the reader all the same. A question half typed in the preview is typed on once
    # that is pinned.
    page.goto(f"{base}/#/items/{item}")
    side = page.locator("aside.side")
    edge = side.locator(".side-edge")
    page.locator("main p[data-block]").first.wait_for()
    chat = side.get_by_role("tab", name="对话")
    question = side.locator(".composer:visible textarea")

    def scrolls(key: str, after: str) -> None:
        top = page.evaluate("() => document.querySelector('main').scrollTop")
        page.keyboard.press(key)
        try:
            page.wait_for_function(
                "top => document.querySelector('main').scrollTop > top", arg=top, timeout=2000
            )
        except PlaywrightTimeout:
            pytest.fail(f"{key} did not scroll the reader {after}")

    def preview() -> None:
        page.mouse.move(500, 400)
        page.wait_for_timeout(PREVIEW_MS)
        edge.hover()
        expect(edge).to_have_attribute("aria-expanded", "true")

    page.locator(".library li[data-item] > a").first.click()
    edge.click()
    expect(side).to_have_attribute("data-column", "folded")
    scrolls("PageDown", "once the column was folded from its edge")
    edge.click()
    expect(side).to_have_attribute("data-column", "unfolded")
    scrolls("ArrowDown", "once the column was pinned")
    edge.click()

    preview()
    chat.click()
    page.mouse.move(500, 400)
    expect(edge).to_have_attribute("aria-expanded", "false")
    scrolls("Space", "once the mouse had left a tab chosen in the preview")

    # Pin directly from a tab, then from the button Escape returned to after a menu.
    page.set_viewport_size({"width": 1170, "height": 810})
    preview()
    chat.click()
    edge.click()
    expect(side).to_have_attribute("data-column", "unfolded")
    page.wait_for_timeout(PREVIEW_MS)
    scrolls("ArrowDown", "after pinning from the chat tab")
    edge.click()

    preview()
    side.locator(".model-choice").click()
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    expect(edge).to_have_attribute("aria-expanded", "true")
    edge.click()
    expect(side).to_have_attribute("data-column", "unfolded")
    page.wait_for_timeout(PREVIEW_MS)
    scrolls("PageDown", "after pinning from the model choice")
    edge.click()

    preview()
    question.fill("half a quest")
    question.press("End")
    edge.click()
    expect(side).to_have_attribute("data-column", "unfolded")
    page.keyboard.type("ion")
    expect(question).to_have_value("half a question")
    edge.click()
    expect(side).to_have_attribute("data-column", "folded")
    scrolls("PageDown", "once the column was folded with the keyboard in it")

    preview()
    question.click()
    page.keyboard.press("Escape")
    expect(edge).to_be_focused()
    scrolls("PageDown", "from the edge, which Escape handed the keyboard to")

    preview()
    side.get_by_role("tab", name="笔记").click()
    side.get_by_role("button", name="换一篇笔记来记").click()
    page.get_by_role("menu").get_by_text(NOTE_TITLE, exact=True).click()
    editor = side.locator(".note-text")
    editor.click()
    expect(editor).to_be_focused()
    edge.click()
    expect(side).to_have_attribute("data-column", "unfolded")
    expect(editor).to_be_focused()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_keys_scroll_the_reader_past_its_column(
    app: App, built: Path, chrome: Path
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            keeps_the_keys_for_the_reader(browser.new_page(), base, item)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_keys_scroll_the_reader_past_its_column(
    app: App, built: Path, webkit: Browser
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base:
        keeps_the_keys_for_the_reader(webkit.new_page(), base, item)


def folds_from_the_bar_under_fingers(browser: Browser, base: str, item: str) -> None:
    page = browser.new_page(viewport=TABLET, has_touch=True, is_mobile=True)
    try:
        page.goto(f"{base}/#/items/{item}")
        page.locator("main p[data-block]").first.wait_for()
        side = page.locator("aside.side")
        control = page.locator(".reading-bar > .side-fold")
        expect(page.locator(".side-edge")).to_have_count(0)
        expect(side).to_have_css("width", "384px")
        control.tap()
        expect(control).to_have_attribute("aria-expanded", "false")
        expect(side).to_have_css("width", "0px")
        control.tap()
        expect(control).to_have_attribute("aria-expanded", "true")
        expect(side).to_have_css("width", "384px")
    finally:
        page.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_wide_touch_screen_folds_the_column_from_the_readers_bar(
    app: App, built: Path, chrome: Path
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            folds_from_the_bar_under_fingers(browser, base, item)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_wide_touch_screen_folds_the_column_from_the_readers_bar(
    app: App, built: Path, webkit: Browser
) -> None:
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base:
        folds_from_the_bar_under_fingers(webkit, base, item)


def opens_and_moves_the_sheet(page: Page, base: str, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    side = page.locator("aside.side")
    page.locator("main p", has_text=f"Paragraph {PARAGRAPHS} of").wait_for()
    assert side.get_attribute("data-sheet") == "collapsed", "the sheet did not start collapsed"
    handle = side.get_by_role("button", name="阅读工具", exact=True)
    digest = side.get_by_role("tab", name="摘要", exact=True)
    expect(handle).to_have_attribute("aria-expanded", "false")
    expect(digest).to_have_attribute("aria-expanded", "false")
    expect(side.get_by_role("tabpanel")).to_have_count(0)
    expect(page.locator(".tab-bar")).to_be_hidden()
    collapsed = box(side)
    assert collapsed["height"] == 44
    tabs = side.get_by_role("tab")
    expect(tabs).to_have_text(["摘要", "对话", "笔记"])
    for tab in tabs.all():
        assert box(tab)["width"] >= 44 and box(tab)["height"] >= 44
    line = page.locator("main p[data-block]", has_text="Paragraph 5 of")
    assert box(line)["x"] == 20 and box(line)["width"] == window(page)["width"] - 40
    expect(line).to_have_css("font-size", "16px")
    expect(line).to_have_css("line-height", "28px")
    # The reader scrolled into the essay, its head held at the top of the window.
    page.locator("main p", has_text="Paragraph 5 of").evaluate(
        "(block) => scrollTo(0, block.getBoundingClientRect().top + scrollY - 200)"
    )
    paragraph = page.locator("main p", has_text="Paragraph 5 of")
    before = box(paragraph)["y"]
    half = box(side.locator('.sheet-heights > [data-height="half"]'))["height"]
    start = collapsed["y"] + collapsed["height"] / 2
    travel = (half - box(side)["height"]) * 0.75
    drag(page, start, start - travel)
    settled(page, "half")
    expect(handle).to_have_attribute("aria-expanded", "true")
    assert abs(box(paragraph)["y"] - before) <= 1, "opening the sheet moved the reader's place"
    assert digest.get_attribute("aria-expanded") == "true", "the bar did not say it is open"
    assert digest.get_attribute("aria-selected") == "true", "the digest was not selected"
    assert side.locator(".sheet-grip .heard").inner_text() == "面板在半高"
    page.locator("#side-panel-digest .citation").first.wait_for()
    # Dragged by its handle to the top of the window, it settles at full height, just under the
    # reader's head; dragged down to the window's foot, it collapses to its bar.
    drag(page, box(side.locator(".sheet-grip"))["y"] + 8, 20)
    settled(page, "full")
    head = box(page.locator(".reading-head"))
    sheet = box(side)
    assert abs(sheet["y"] - (head["y"] + head["height"])) <= 1, (
        f"at full height the sheet's top stands at {sheet['y']}, not under the reader's head"
    )
    assert side.locator(".sheet-grip .heard").inner_text() == "面板在全高"
    drag(page, box(side.locator(".sheet-grip"))["y"] + 8, window(page)["height"] - 4)
    settled(page, "collapsed")
    expect(digest).to_have_attribute("aria-expanded", "false")
    assert abs(box(paragraph)["y"] - before) <= 1, "dragging the sheet moved the reader's place"
    # A tap takes the named tool directly. A drag starting on a name must not choose it.
    chat = side.get_by_role("tab", name="对话", exact=True)
    notes_tab = side.get_by_role("tab", name="笔记", exact=True)
    # Just below the grip the middle label already answers a tap.
    chat.tap(position={"x": box(chat)["width"] / 2, "y": 16})
    settled(page, "half")
    expect(chat).to_have_attribute("aria-selected", "true")
    expect(side.locator(".composer:visible textarea")).not_to_be_focused()
    notes_tab.tap()
    expect(notes_tab).to_have_attribute("aria-selected", "true")
    expect(side.locator(".model-choice")).to_be_hidden()
    notes_tab.tap()
    settled(page, "collapsed")
    digest.tap()
    settled(page, "half")
    expect(digest).to_have_attribute("aria-selected", "true")
    assert abs(box(paragraph)["y"] - before) <= 1
    style = side.locator(".chosen-style")
    style.tap()
    menu = page.get_by_role("menu", name="摘要风格")
    expect(menu.get_by_role("menuitemradio", checked=True)).to_have_count(1)
    sent = sent_by(page)
    menu.get_by_role("menuitemradio", name="导读").tap()
    expect(style).to_have_text("导读")
    expect(side.get_by_role("button", name="生成", exact=True)).to_be_visible()
    style.tap()
    menu.get_by_role("menuitemradio", name="概述与要点").tap()
    expect(menu).to_be_hidden()
    expect(side.get_by_role("button", name="重写", exact=True)).to_be_visible()
    assert not any(path.endswith("/digest") for path in sent)
    drag(page, box(handle)["y"] + 8, window(page)["height"] - 4)
    settled(page, "collapsed")
    # Escape collapses an open sheet and gives the keyboard back to the text.
    handle.tap()
    settled(page, "half")
    digest.focus()
    page.keyboard.press("Escape")
    settled(page, "collapsed")
    assert page.evaluate("document.activeElement.closest('main') !== null"), (
        "Escape did not give the keyboard back to the text"
    )
    # The handle, from the keyboard: ↑ one height up, a press the next height round.
    handle.focus()
    page.keyboard.press("ArrowUp")
    settled(page, "half")
    page.keyboard.press("ArrowUp")
    settled(page, "full")
    page.keyboard.press("Enter")
    settled(page, "collapsed")


def a_citation_brings_the_passage_above_the_sheet(page: Page) -> None:
    side = page.locator("aside.side")
    side.get_by_role("button", name="阅读工具", exact=True).tap()
    settled(page, "half")
    points_at_the_far_paragraph(page, side)


def points_at_the_far_paragraph(page: Page, side: Locator) -> None:
    side.locator(".sheet-handle").focus()
    page.keyboard.press("ArrowUp")
    settled(page, "full")
    page.locator("#side-panel-digest .citation").first.tap()
    settled(page, "half")
    far = page.locator("main p[data-block]", has_text="The far paragraph")
    glowing = far.evaluate(GLOWING_IN)
    assert glowing is not None, "the passage the citation points at does not glow"
    head = box(page.locator(".reading-head"))
    sheet = box(side)
    assert head["y"] + head["height"] <= glowing["top"] and glowing["bottom"] <= sheet["y"], (
        f"the passage glows at {glowing}, not between the reader's head and the sheet at "
        f"{sheet['y']}"
    )
    # Opening other tools over the citation does not take the text back to the start.
    before = box(far)["y"]
    for name in ("对话", "笔记", "摘要"):
        side.get_by_role("tab", name=name, exact=True).tap()
        assert abs(box(far)["y"] - before) <= 1


def changing_language_keeps_the_readers_place(page: Page) -> None:
    # With the sheet still at half height after a citation, scroll elsewhere and keep reading.
    side = page.locator("aside.side")
    paragraph = page.locator("main p[data-block]", has_text="Paragraph 5 of")
    top = page.locator(".reading-head").evaluate("(head) => head.getBoundingClientRect().bottom")
    target = top + 10
    paragraph.evaluate(
        "(block, target) => scrollTo(0, scrollY + block.getBoundingClientRect().top - target)",
        target,
    )
    before = box(paragraph)["y"]
    assert abs(before - target) <= 1

    opener = page.locator(".reading-head .display-control")
    control = box(opener)
    page.touchscreen.tap(control["x"] + control["width"] / 2, control["y"] + control["height"] / 2)
    dialog = page.get_by_role("dialog", name="显示与翻译")
    dialog.get_by_role("button", name="对照", exact=True).tap()
    expect(page.locator("main .status-line")).to_contain_text("已译完")
    expect(page.locator("article.reader")).to_have_css("padding-left", "48px")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(opener).to_be_focused()
    settled(page, "half")
    assert abs(box(paragraph)["y"] - before) <= 1, "changing language returned to the old citation"
    points_at_the_far_paragraph(page, side)


def the_reader_header_holds_the_display_choices(page: Page, base: str, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    head = page.locator(".reading-head")
    modes = head.locator(".display-control")
    back = head.locator(".layer-back")
    more = head.locator(".reader-more")
    expect(modes).to_have_text("原文")
    centres = [bounds["y"] + bounds["height"] / 2 for bounds in map(box, (back, modes, more))]
    assert max(centres) - min(centres) <= 1, "the reader's controls sit in different rows"
    expect(head.get_by_role("tab", name="原件")).to_be_hidden()

    modes.click()
    dialog = page.get_by_role("dialog", name="显示与翻译")
    expect(dialog.get_by_role("tab", name="原件")).to_be_visible()
    expect(dialog.get_by_role("tab", name="文本")).to_have_attribute("aria-selected", "true")
    dialog.get_by_role("button", name="译文", exact=True).click()
    expect(modes).to_have_text("译文")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(modes).to_be_focused()
    modes.click()
    expect(dialog.get_by_role("button", name="译文", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    dialog.get_by_role("button", name="原文", exact=True).click()
    page.keyboard.press("Escape")
    expect(modes).to_have_text("原文")

    # Leaving the confirmation returns to the menu item that asked it.
    more.focus()
    page.keyboard.press("Enter")
    read_again = page.get_by_role("menuitem", name="重新读取", exact=True)
    question = page.get_by_role("dialog", name="确认重新读取")
    read_again.focus()
    page.keyboard.press("Enter")
    expect(question).to_be_visible()
    page.keyboard.press("Escape")
    expect(read_again).to_be_focused()
    read_again.tap()
    question.get_by_role("button", name="取消", exact=True).tap()
    expect(read_again).to_be_focused()
    page.keyboard.press("Escape")
    expect(more).to_be_focused()


def rises_over_the_tabs(page: Page) -> Locator:
    # The action sheet on show: over the strip at the window's foot where the bar of tabs stands,
    # with the keyboard in it.
    sheet = page.locator("body > .popup.action-sheet")
    sheet.wait_for()
    page.wait_for_function("document.querySelector('.action-body').getAnimations().length === 0")
    foot = window(page)["height"]
    tabs = box(page.locator(".tab-bar"))
    covering = page.evaluate(
        "(y) => document.elementFromPoint(innerWidth / 2, y)?.closest('.popup') !== null",
        tabs["y"] + tabs["height"] / 2,
    )
    assert covering, "the action sheet does not cover the bar of tabs"
    cancel = box(sheet.locator(".action-cancel"))
    assert tabs["y"] <= cancel["y"] + cancel["height"] <= foot, (
        f"取消 stands at {cancel}, not over the bar of tabs"
    )
    assert page.evaluate("document.querySelector('.popup').contains(document.activeElement)"), (
        "the keyboard is not in the action sheet"
    )
    return sheet


def a_rows_menu_rises(page: Page, base: str) -> None:
    page.goto(f"{base}/#/read/all")
    opener = page.locator(".library li[data-item] .row-menu").first
    opener.tap()
    sheet = rises_over_the_tabs(page)
    assert sheet.get_attribute("role") == "menu"
    sheet.get_by_role("menuitem", name="取消", exact=True).tap()
    sheet.wait_for(state="detached")
    assert opener.evaluate("(element) => element === document.activeElement"), (
        "取消 did not give the keyboard back to the ⋯"
    )
    opener.tap()
    rises_over_the_tabs(page)
    page.keyboard.press("Escape")
    sheet.wait_for(state="detached")
    assert opener.evaluate("(element) => element === document.activeElement"), (
        "Escape did not give the keyboard back to the ⋯"
    )


def sent_by(page: Page) -> list[str]:
    # What the page asks of the service that changes the library, from now on.
    sent: list[str] = []

    def heard(request: Request) -> None:
        if request.method != "GET" and "/api/" in request.url:
            sent.append(f"{request.method} {request.url.split('/api/', 1)[1]}")

    page.on("request", heard)
    return sent


def asked_to_delete(page: Page) -> Locator:
    # The note's ⋯ pressed, and 删除… in the menu that rises: the question that rises in its place,
    # with the keyboard on 取消.
    page.locator(".note-more").tap()
    rises_over_the_tabs(page).get_by_role("menuitem", name="删除…").tap()
    question = page.locator("body > .popup.question.action-sheet")
    question.wait_for()
    assert question.get_attribute("role") == "dialog"
    assert question.get_attribute("aria-modal") == "true"
    rises_over_the_tabs(page)
    assert question.locator(".action-cancel").evaluate(
        "(cancel) => cancel === document.activeElement"
    ), "the question did not give the keyboard to 取消"
    return question


def answerable(question: Locator) -> None:
    # The presses that answer a question are heard a moment after it has risen; 取消 and the
    # dimmed page are heard at once.
    question.locator(".action-group:not([data-unheard])").wait_for()


def deleting_a_note_rises(page: Page, base: str, app: App, note: str) -> None:
    page.goto(f"{base}/#/notes/{note}")
    page.locator(".notes-middle .note-text").wait_for()
    sent = sent_by(page)
    question = asked_to_delete(page)
    assert question.get_by_role("button", name="保留").count() == 0 or not (
        question.get_by_role("button", name="保留").is_visible()
    ), "the question offers 保留 beside 取消"
    question.locator(".action-cancel").tap()
    question.wait_for(state="detached")
    asked_to_delete(page)
    page.touchscreen.tap(window(page)["width"] / 2, 40)
    question.wait_for(state="detached")
    assert sent == [], f"取消 or the dimmed page sent {sent}"
    # Pressed twice where 删除… stands, the second press falling on the question's 删除 in the
    # same place.
    page.locator(".note-more").tap()
    menu = rises_over_the_tabs(page).get_by_role("menuitem", name="删除…")
    place = box(menu)
    x, y = place["x"] + place["width"] / 2, place["y"] + place["height"] / 2
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(DOUBLE_PRESS_MS)
    assert page.evaluate(
        "([x, y]) => document.elementFromPoint(x, y)?.closest('.choices > button.danger') != null",
        [x, y],
    ), "the second press does not fall on the question's 删除"
    page.touchscreen.tap(x, y)
    answerable(question)
    assert question.is_visible(), "the second press answered the question"
    assert sent == [], f"the second press sent {sent}"
    question.get_by_role("button", name="删除", exact=True).tap()
    question.wait_for(state="detached")
    page.wait_for_function("() => location.hash === '#/notes/all'")
    assert sent == [f"DELETE notes/{note}"], f"删除 sent {sent}"
    assert all(listed["id"] != note for listed in notes(app)), "the note was not deleted"


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_on_a_phone_the_sheet_moves_and_menus_and_questions_rise(
    app: App, built: Path
) -> None:
    item, note = read_essay(app)
    app.model.reset(translating())
    translated_whole(app, item)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        engine = playwright.webkit
        if not Path(engine.executable_path).exists():
            pytest.skip("Playwright's WebKit not found: run uv run playwright install webkit")
        browser = engine.launch()
        try:
            page = browser.new_context(**playwright.devices[DEVICE]).new_page()
            opens_and_moves_the_sheet(page, base, item)
            a_citation_brings_the_passage_above_the_sheet(page)
            changing_language_keeps_the_readers_place(page)
            page.locator(".reading-head .display-control").press("Enter")
            page.get_by_role("dialog", name="显示与翻译").get_by_role("button", name="原文").tap()
            the_reader_header_holds_the_display_choices(page, base, item)
            a_rows_menu_rises(page, base)
            deleting_a_note_rises(page, base, app, note)
        finally:
            browser.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_a_touch_drag_on_a_tools_name_keeps_the_tool_on_show(
    app: App, built: Path, chrome: Path
) -> None:
    changed(app, {"interface_language": "en"})
    item, _ = read_essay(app)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(
                viewport={"width": 320, "height": 568},
                is_mobile=True,
                has_touch=True,
                color_scheme="dark",
                reduced_motion="reduce",
            )
            page.goto(f"{base}/#/items/{item}")
            side = page.locator("aside.side")
            chat = side.get_by_role("tab", name="Chat", exact=True)
            expect(side.get_by_role("tab")).to_have_text(["Digest", "Chat", "Notes"])
            expect(side).to_have_css("transition-property", "none")
            page.locator("main p[data-block]").first.wait_for()
            start = box(chat)
            x = start["x"] + start["width"] / 2
            y = start["y"] + start["height"] / 2
            touch = page.context.new_cdp_session(page)
            for step in range(11):
                touch.send(
                    "Input.dispatchTouchEvent",
                    {
                        "type": "touchStart" if step == 0 else "touchMove",
                        "touchPoints": [{"x": x, "y": y - 17 * step}],
                    },
                )
            # Chrome delivers the final move on its next frame, before the finger lifts.
            expect(side).to_have_css("height", "214px")
            # Hold the sheet still before letting go. Chrome takes a tap immediately
            # after a fling to stop the fling and sends no click for it.
            page.wait_for_timeout(150)
            touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            settled(page, "half")
            expect(side.get_by_role("tab", name="Digest")).to_have_attribute(
                "aria-selected", "true"
            )
            expect(side.get_by_role("button", name="Rewrite")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") == 320
            chat.tap()
            expect(chat).to_have_attribute("aria-selected", "true")
            expect(side.locator(".composer:visible textarea")).not_to_be_focused()
            assert page.evaluate("scrollY") == 0
        finally:
            browser.close()
