import re
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Frame,
    Page,
    Route,
    ViewportSize,
    expect,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from infonium import api
from tests.built_app import app_and_service, built_into, listening
from tests.service import App

# The kept page (原件) in a browser, in the app as it is built, against the service with its
# stand-ins: the page in its sealed frame, and the reader's side of their talk (pagetalk.ts).
APP_PORT = 9058
WINDOW = ViewportSize(width=1600, height=1000)
ORIGINAL = re.compile("^(原件|Original)$")
TEXT = re.compile("^(文本|Text)$")
SHOWN_MILLISECONDS = 15_000
PARAGRAPHS = 30
ARTICLE = "".join(
    f"<p>Paragraph {number} of the kept article. It runs for a few sentences, so that the column "
    "beside the reader, folded and unfolded, breaks its lines elsewhere each time, and the page "
    f"has a place to keep: this is paragraph {number}.</p>"
    for number in range(1, PARAGRAPHS + 1)
)
ARTICLE_PAGE = (
    "<!DOCTYPE html><html><head><title>A Kept Article</title></head><body><article>"
    f"<h1>A Kept Article</h1>{ARTICLE}</article></body></html>"
)
OTHER_PAGE = (
    "<!DOCTYPE html><html><head><title>Another Article</title></head><body><article>"
    f"<h1>Another Article</h1>{ARTICLE.replace('kept article', 'other article')}</article>"
    "</body></html>"
)
# Whether the kept page is on show: its frame shown, and the line that says it is being opened
# gone.
SHOWN = """() => {
  const frame = document.querySelector("iframe.webpage-frame");
  return frame !== null && getComputedStyle(frame).visibility === "visible"
    && document.querySelector(".webpage-waiting") === null;
}"""
# A kept page slow to say where the reader stands: in every frame but the window's, a script the
# browser runs before the page's own takes the port the reader gives the agent, and holds the
# page's thread for the milliseconds given each time the reader asks, before the agent hears it.
SLOW_TO_STAND = """(() => {
  if (window.top === window) return;
  addEventListener("message", ({ ports }) => {
    ports[0]?.addEventListener("message", ({ data }) => {
      const asked = performance.now();
      while (data?.kind === "stand" && performance.now() - asked < %d);
    });
  }, true);
})();"""
SLOW_MILLISECONDS = (0, 150, 300)
# Presses of the control that folds the column beside the reader, one after another at this
# many milliseconds, closer than a slow page answers; and how long the presses' changes take to
# be made, the longest wait for the page's answer among them.
PRESS_GAP_MILLISECONDS = 80
FOLDED_MILLISECONDS = 1000
FOLD_CONTROL = ".side-fold"
PRESSED = """([times, gap]) => new Promise((done) => {
  const control = document.querySelector(".side-fold");
  for (let press = 0; press < times; press += 1) {
    setTimeout(() => control.click(), press * gap);
  }
  setTimeout(done, times * gap);
})"""
# A script that keeps, in every frame but the window's, the port the reader gives the agent, so
# that a test can tell the reader what the agent would not.
PORT_KEPT = """(() => {
  if (window.top === window) return;
  addEventListener("message", ({ ports }) => {
    if (ports[0] !== undefined) window.readersPort = ports[0];
  }, true);
})();"""
TOLD = "(told) => window.readersPort.postMessage(told)"
# Counts, in the reader's window, each time one of the texts given is taken apart into its
# characters.
TEXTS_COUNTED = """(texts) => {
  const known = new Set(texts);
  const characters = String.prototype[Symbol.iterator];
  window.textsRead = 0;
  String.prototype[Symbol.iterator] = function () {
    if (known.has(String(this))) window.textsRead += 1;
    return characters.call(this);
  };
}"""
TEXTS_READ = "() => window.textsRead"
# What the frame's visibility comes to, each time the reader sets it, kept in the reader's window.
VISIBILITY_KEPT = """() => {
  const frame = document.querySelector("iframe.webpage-frame");
  window.visibilities = [];
  new MutationObserver(() => window.visibilities.push(frame.style.visibility))
    .observe(frame, { attributes: true, attributeFilter: ["style"] });
}"""
# The page in the frame is loaded again from within, as Chrome's "Reload frame" does; or the frame
# is sent to another address, which only a script that ran in the page past its policy could do.
RELOADED = "() => setTimeout(() => location.reload(), 0)"
SENT = "(address) => setTimeout(() => { location.href = address; }, 0)"
FAILED = ".webpage-failed"
SHOWN_AGAIN_OR_FAILED = (
    "() => window.visibilities.length >= 2 || document.querySelector('.webpage-failed') !== null"
)
# A kept page's address, which the frame asks for; the service's refusal of a pass that has ended,
# and a page of a gateway's, which says no hello.
PAGE_ADDRESS = re.compile(r".*/api/items/[0-9a-f]{64}/page\?pass=.*")


class Answered(NamedTuple):
    status: int
    content_type: str
    body: str


REFUSED_PASS = Answered(403, "application/json", '{"detail": "the page\'s pass has ended"}')
GATEWAYS_PAGE = Answered(
    502, "text/html", "<!DOCTYPE html><title>502 Bad Gateway</title><h1>Bad Gateway</h1>"
)
# What is told then, which says no more than that the page did not arrive: the reader cannot tell
# a connection refused from a gateway's page or a blank one.
NOT_ARRIVED = re.compile(
    "原件打不开\uff1a没有取到原件的页面。|"
    r"The original could not be opened: The original page did not arrive\."
)
# How long the reader takes to hear what the page tells and to do what it does about it.
HEARD_MILLISECONDS = 300
SELECTION_MENU = ".selection-actions"
# Where a selection the page tells of ends, in the page's window.
SELECTION_END = {"x": 40, "y": 40, "width": 1, "height": 16}


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


@contextmanager
def chrome_browser(chrome: Path) -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            yield browser
        finally:
            browser.close()


def opened_original(page: Page, base: str, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    size = page.viewport_size
    if size is not None and size["width"] <= 1024:
        page.locator(".reading-head .display-control").click()
        dialog = page.get_by_role(
            "dialog", name=re.compile("^(显示与翻译|Display and translation)$")
        )
        dialog.get_by_role("tab", name=ORIGINAL).click()
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
    else:
        page.get_by_role("tab", name=ORIGINAL).click()
    page.wait_for_function(SHOWN, timeout=SHOWN_MILLISECONDS)


def came_to(page: Page, state: str) -> bool:
    try:
        page.wait_for_function(state, timeout=SHOWN_MILLISECONDS)
    except PlaywrightTimeout:
        return False
    return True


def kept_frame(page: Page) -> Frame:
    [frame] = [frame for frame in page.frames if urlsplit(frame.url).path.endswith("/page")]
    return frame


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_page_down_scrolls_the_kept_page_when_the_frame_takes_the_press(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        page = browser.new_page(viewport={"width": 1400, "height": 800})
        opened_original(page, base, item)
        frame = kept_frame(page)
        box = page.locator("iframe.webpage-frame").bounding_box()
        assert box is not None
        heading = frame.locator("h1")
        expect(heading).to_be_in_viewport()
        # Just as the page appears, Chrome can send a press in its middle to the iframe
        # element. Its border gets the same press reliably, even after the page has settled.
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + 0.5)
        page.keyboard.press("PageDown")
        assert frame.evaluate("document.hasFocus()"), "the frame took the key from its page"
        expect(heading).not_to_be_in_viewport()
        page.keyboard.press("PageUp")
        expect(heading).to_be_in_viewport()


@pytest.mark.chrome
@pytest.mark.enable_socket
@pytest.mark.parametrize("source", ["touch", "mouse"])
def test_in_chrome_a_pinch_zooms_the_kept_page_inside_its_frame(
    app: App, built: Path, chrome: Path, source: Literal["touch", "mouse"]
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        mobile = source == "touch"
        viewport = ViewportSize(width=393, height=852) if mobile else WINDOW
        page = browser.new_page(
            viewport=viewport,
            is_mobile=mobile,
            has_touch=mobile,
        )
        opened_original(page, base, item)
        frame = kept_frame(page)
        inner = page.locator("iframe.webpage-frame")
        box = inner.bounding_box()
        assert box is not None
        x = int(box["x"] + box["width"] / 2)
        y = int(box["y"] + min(box["height"], viewport["height"]) / 3)
        size = frame.locator("article p").first.evaluate("p => p.getBoundingClientRect().height")
        page.mouse.move(x, y)
        session = page.context.new_cdp_session(page)

        def pinch(scale: float) -> None:
            session.send(
                "Input.synthesizePinchGesture",
                {
                    "x": x,
                    "y": y,
                    "scaleFactor": scale,
                    "gestureSourceType": source,
                },
            )

        pinch(1.6)
        frame.wait_for_function("() => Number(getComputedStyle(document.body).zoom) > 1.2")
        assert (
            frame.locator("article p").first.evaluate("p => p.getBoundingClientRect().height")
            > size
        )
        assert page.evaluate("() => visualViewport.scale") == 1
        assert inner.bounding_box() == box
        pinch(0.5)
        frame.wait_for_function("() => Number(getComputedStyle(document.body).zoom) < 1")
        assert page.evaluate("() => visualViewport.scale") == 1
        frame.evaluate("() => scrollTo(0, 0)")
        if mobile:
            for offset in range(0, 126, 25):
                session.send(
                    "Input.dispatchTouchEvent",
                    {
                        "type": "touchStart" if offset == 0 else "touchMove",
                        "touchPoints": [{"x": x, "y": y - offset}],
                    },
                )
            session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        else:
            page.mouse.wheel(0, 250)
        frame.wait_for_function("() => scrollY > 0")


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_gesture_zooms_the_kept_page_inside_its_frame(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport=WINDOW)
        opened_original(page, base, item)
        frame = kept_frame(page)
        cancelled = frame.evaluate("""() => {
          const target = document.querySelector('article p');
          return [['gesturestart', 1], ['gesturechange', 1.5], ['gestureend', 1.5]]
            .every(([type, scale]) => {
              const event = new MouseEvent(type, {
                bubbles: true, cancelable: true, clientX: 100, clientY: 100,
              });
              Object.defineProperty(event, 'scale', { value: scale });
              return !target.dispatchEvent(event);
            });
        }""")
        assert cancelled
        assert frame.evaluate("() => Number(getComputedStyle(document.body).zoom)") == 1.5
        assert page.evaluate("() => visualViewport.scale") == 1


def block_texts(app: App, item: str) -> list[str]:
    document = app.client.get(f"/api/items/{item}/document").json()
    return [str(block["text"]) for block in document["blocks"]]


def unfolded_after_presses(context: BrowserContext, base: str, item: str, times: int) -> bool:
    page = context.new_page()
    opened_original(page, base, item)
    control = page.locator(FOLD_CONTROL)
    assert control.get_attribute("aria-expanded") == "true", "the column is not unfolded at first"
    page.evaluate(PRESSED, [times, PRESS_GAP_MILLISECONDS])
    page.wait_for_timeout(FOLDED_MILLISECONDS)
    unfolded = control.get_attribute("aria-expanded") == "true"
    page.close()
    return unfolded


def each_press_turns_the_folding_from_the_last(browser: Browser, base: str, item: str) -> None:
    # Two presses end where they began, and three where one would, however slow the page is to
    # say where the reader stands, which each change of the column's width waits for.
    for slow in SLOW_MILLISECONDS:
        context = browser.new_context(viewport=WINDOW)
        context.add_init_script(SLOW_TO_STAND % slow)
        try:
            for times in (2, 3):
                unfolded = unfolded_after_presses(context, base, item, times)
                assert unfolded == (times % 2 == 0), (
                    f"{times} presses {PRESS_GAP_MILLISECONDS} ms apart, with a page that answers "
                    f"after {slow} ms, left the column {'unfolded' if unfolded else 'folded'}"
                )
        finally:
            context.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_each_press_of_the_fold_turns_from_the_last_however_slow_the_page(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        each_press_turns_the_folding_from_the_last(browser, base, item)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_each_press_of_the_fold_turns_from_the_last_however_slow_the_page(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base:
        each_press_turns_the_folding_from_the_last(webkit, base, item)


def closes_the_side_preview_over_the_kept_page(browser: Browser, base: str, item: str) -> None:
    # The frame can receive the pointer without a pointerleave in the outer document.
    page = browser.new_page(viewport={"width": 1100, "height": 800})
    try:
        opened_original(page, base, item)
        frame = kept_frame(page)
        frame.evaluate("scrollTo(0, 540)")
        place = "[scrollY, innerWidth, innerHeight]"
        before = frame.evaluate(place)
        assert before[0] > 0
        edge = page.locator(".side-edge")
        side = page.locator("aside.side")
        for _ in range(2):
            edge.hover()
            expect(side).to_have_css("width", "408px")
            assert frame.evaluate(place) == before
            page.mouse.move(500, 400, steps=10)
            expect(side).to_have_css("width", "24px")
            assert frame.evaluate(place) == before

        # Pinned, the page read for a while, and folded by a press on its edge, the column waits
        # for the mouse's next visit, though only the frame may hear the mouse leave the edge.
        edge.click()
        expect(side).to_have_attribute("data-column", "unfolded")
        page.mouse.move(500, 400, steps=10)
        page.wait_for_timeout(HEARD_MILLISECONDS)
        edge.click()
        expect(side).to_have_attribute("data-column", "folded")
        page.wait_for_timeout(400)
        expect(edge).to_have_attribute("aria-expanded", "false")
        page.mouse.move(500, 400, steps=10)
        page.wait_for_timeout(HEARD_MILLISECONDS)
        edge.hover()
        expect(side).to_have_css("width", "408px")
        page.mouse.move(500, 400, steps=10)
        expect(side).to_have_css("width", "24px")
        frame.evaluate("scrollTo(0, 540)")

        # A drag stays in the column's care until the button is released in the frame.
        edge.hover()
        expect(side).to_have_css("width", "408px")
        side.get_by_role("tab", name="对话").hover()
        page.mouse.down()
        page.mouse.move(510, 370, steps=10)
        page.wait_for_timeout(400)
        expect(edge).to_have_attribute("aria-expanded", "true")
        page.mouse.up()
        expect(side).to_have_css("width", "24px")

        # Hover leaves the keyboard in the frame. Escape belongs to the input method
        # while composing, and can dismiss the preview afterwards.
        page.mouse.click(510, 370)
        expect(page.locator("iframe.webpage-frame")).to_be_focused()
        edge.hover()
        expect(side).to_have_css("width", "408px")
        frame.evaluate("""document.dispatchEvent(new KeyboardEvent("keydown", {
          key: "Escape", isComposing: true, bubbles: true
        }))""")
        page.wait_for_timeout(HEARD_MILLISECONDS)
        expect(edge).to_have_attribute("aria-expanded", "true")
        page.keyboard.press("Escape")
        expect(side).to_have_css("width", "24px")
        assert frame.evaluate(place) == before

        # The key is pressed in the frame, but the next press goes to the tools.
        page.mouse.move(510, 370)
        page.keyboard.down("Tab")
        expect(edge).to_be_focused()
        expect(edge).to_have_attribute("aria-expanded", "true")
        page.keyboard.up("Tab")
        page.keyboard.press("Tab")
        expect(side.get_by_role("tab", selected=True)).to_be_focused()
        page.keyboard.press("Escape")
        expect(edge).to_be_focused()
        expect(side).to_have_css("width", "24px")
    finally:
        page.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_returning_to_the_kept_page_closes_the_side_preview(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        closes_the_side_preview_over_the_kept_page(browser, base, item)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_returning_to_the_kept_page_closes_the_side_preview(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base:
        closes_the_side_preview_over_the_kept_page(webkit, base, item)


def lets_go_of_a_selection_of_more_stretches_than_blocks(
    browser: Browser, base: str, item: str, texts: list[str]
) -> None:
    # A page that tells of a selection with more stretches than the document has blocks, each in
    # the first block, is let go of before the reader takes a block's text apart; one stretch in
    # one block is handed over, and its block's text is taken apart.
    context = browser.new_context(viewport=WINDOW)
    context.add_init_script(PORT_KEPT)
    page = context.new_page()
    try:
        opened_original(page, base, item)
        frame = kept_frame(page)
        page.evaluate(TEXTS_COUNTED, texts)
        forged = [{"block": 0, "start": 0, "end": 1}] * (len(texts) + 1)
        frame.evaluate(TOLD, {"kind": "selected", "spans": forged, "end": SELECTION_END})
        page.wait_for_timeout(HEARD_MILLISECONDS)
        read_of_forged = page.evaluate(TEXTS_READ)
        menus_of_forged = page.locator(SELECTION_MENU).count()
        honest = [{"block": 1, "start": 0, "end": 9}]
        frame.evaluate(TOLD, {"kind": "selected", "spans": honest, "end": SELECTION_END})
        page.locator(SELECTION_MENU).wait_for(timeout=SHOWN_MILLISECONDS)
        read_of_honest = page.evaluate(TEXTS_READ)
    finally:
        context.close()
    assert (read_of_forged, menus_of_forged) == (0, 0), (
        f"a selection of {len(forged)} stretches in a document of {len(texts)} blocks had texts "
        f"taken apart {read_of_forged} times and showed {menus_of_forged} menus"
    )
    assert read_of_honest > 0, "a selection handed over took no text apart, so 0 proves nothing"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_selection_told_with_more_stretches_than_blocks_is_let_go_unread(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    texts = block_texts(app, item)
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        lets_go_of_a_selection_of_more_stretches_than_blocks(browser, base, item, texts)


def shows_its_page_again_when_the_frame_is_loaded_again(
    browser: Browser, base: str, item: str
) -> None:
    page = browser.new_page(viewport=WINDOW)
    try:
        opened_original(page, base, item)
        page.evaluate(VISIBILITY_KEPT)
        kept_frame(page).evaluate(RELOADED)
        page.wait_for_function(SHOWN_AGAIN_OR_FAILED, timeout=SHOWN_MILLISECONDS)
        failures = page.locator(FAILED).count()
        shown = came_to(page, SHOWN)
        visibilities = page.evaluate("() => window.visibilities")
        words = kept_frame(page).evaluate("() => document.body.innerText") if shown else ""
    finally:
        page.close()
    assert failures == 0, "the frame loaded again was told as a failure"
    assert shown and visibilities == ["hidden", ""], (
        f"the frame loaded again was not hidden until its page showed: {visibilities}"
    )
    assert "Paragraph 1 of the kept article" in words, "the frame loaded again shows another page"


def asks_afresh_for_a_page_that_failed(browser: Browser, base: str, item: str, other: str) -> None:
    # The frame sent to another item's page tells a failure, which 文本 and 原件 again take away.
    page = browser.new_page(viewport=WINDOW)
    try:
        opened_original(page, base, item)
        kept_frame(page).evaluate(SENT, other)
        page.locator(FAILED).wait_for(timeout=SHOWN_MILLISECONDS)
        told = page.locator(FAILED).inner_text()
        page.get_by_role("tab", name=TEXT).click()
        page.get_by_role("tab", name=ORIGINAL).click()
        shown = came_to(page, SHOWN)
        failures = page.locator(FAILED).count()
        words = kept_frame(page).evaluate("() => document.body.innerText") if shown else ""
    finally:
        page.close()
    assert "取回的不是这一篇" in told or "not this item's" in told, f"the failure told is {told!r}"
    assert failures == 0, "the failure was kept when 原件 was shown again"
    assert "Paragraph 1 of the kept article" in words, "原件 shown again shows another page"


def other_items_address(app: App, base: str) -> str:
    # Whole, as the page's own base address, its site's, would lead a path elsewhere.
    other = app.read_page("another-article", OTHER_PAGE.encode())
    placing = app.client.get(f"/api/items/{other}/page/blocks", params={"origin": base}).json()
    return f"{base}{placing['address']}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_page_loaded_again_is_shown_again_and_a_failure_is_not_kept(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        shows_its_page_again_when_the_frame_is_loaded_again(browser, base, item)
        asks_afresh_for_a_page_that_failed(browser, base, item, other_items_address(app, base))


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_page_loaded_again_is_shown_again_and_a_failure_is_not_kept(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base:
        shows_its_page_again_when_the_frame_is_loaded_again(webkit, base, item)
        asks_afresh_for_a_page_that_failed(webkit, base, item, other_items_address(app, base))


def answered_instead(page: Page, answer: Answered, times: int) -> list[str]:
    # The first `times` requests of the page are answered so, the rest by the service; the
    # addresses asked for are kept.
    asked: list[str] = []

    def instead(route: Route) -> None:
        asked.append(route.request.url)
        if len(asked) <= times:
            route.fulfill(status=answer.status, content_type=answer.content_type, body=answer.body)
        else:
            route.continue_()

    page.route(PAGE_ADDRESS, instead)
    return asked


def is_asked_again_once_and_then_told_it_did_not_arrive(
    browser: Browser, base: str, item: str
) -> None:
    for answer, times, shown in (
        (REFUSED_PASS, 1, True),
        (REFUSED_PASS, 2, False),
        (GATEWAYS_PAGE, 2, False),
    ):
        page = browser.new_page(viewport=WINDOW)
        try:
            asked = answered_instead(page, answer, times)
            page.goto(f"{base}/#/items/{item}")
            page.get_by_role("tab", name=ORIGINAL).click()
            settled = f"() => ({SHOWN})() || document.querySelector('{FAILED}') !== null"
            page.wait_for_function(settled, timeout=SHOWN_MILLISECONDS)
            told = page.locator(FAILED).all_inner_texts()
        finally:
            page.close()
        what = f"a page answered {answer.status} {times} times"
        assert len(asked) == 2, f"{what} was asked for {len(asked)} times"
        if shown:
            assert told == [], f"{what} was not shown when asked again: {told}"
        else:
            assert len(told) == 1 and NOT_ARRIVED.search(told[0]), f"{what} was told as {told}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_page_refused_or_unanswered_is_asked_again_once_then_told_not_arrived(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        is_asked_again_once_and_then_told_it_did_not_arrive(browser, base, item)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_page_refused_or_unanswered_is_asked_again_once_then_told_not_arrived(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base:
        is_asked_again_once_and_then_told_it_did_not_arrive(webkit, base, item)


# The page host set apart on another host name of this machine, as orig.example.com stands
# beside example.com: the app is opened at localhost, and its kept pages come from 127.0.0.1. The
# app's files are the test's own server's, beside the service, which alone tells the hosts apart.
APP_HOST = f"http://localhost:{APP_PORT}"
PAGE_HOST = f"http://127.0.0.1:{APP_PORT}"
NOT_FOUND = 404
REFUSED = 403
# A picture of the app's own address of its session, asked for by the kept page.
PICTURE_OF_THE_APP = """(address) => new Promise((done) => {
  const picture = new Image();
  picture.onload = picture.onerror = done;
  picture.src = address;
})"""


@pytest.fixture(scope="module")
def built_apart(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built-apart"), APP_PORT, PAGE_HOST)


SESSION = "/api/session"
# What a browser says of a request a page of another site makes.
OTHER_SITE = "cross-site"


def answers_kept(served: ASGIApp, answered: list[tuple[str, str, int]]) -> ASGIApp:
    # What is served, with the path of each request, the site the browser says it comes from,
    # and the status it was answered with, kept as it is answered.
    async def keeping(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await served(scope, receive, send)
            return
        site = dict(scope["headers"]).get(b"sec-fetch-site", b"").decode()

        async def answering(message: Message) -> None:
            if message["type"] == "http.response.start":
                answered.append((scope["path"], site, message["status"]))
            await send(message)

        await served(scope, receive, answering)

    return keeping


def shown_from_the_page_host_alone(
    browser: Browser, item: str, answered: list[tuple[str, str, int]]
) -> None:
    page = browser.new_page(viewport=WINDOW)
    try:
        opened_original(page, APP_HOST, item)
        frame = kept_frame(page)
        address = urlsplit(frame.url)
        session_of_the_app = f"{APP_HOST}/api/session"
        frame.evaluate(PICTURE_OF_THE_APP, session_of_the_app)
        page.wait_for_timeout(HEARD_MILLISECONDS)
        asked = {
            "the page on the app's host": f"{APP_HOST}{address.path}?{address.query}",
            "the app's session on the page host": f"{PAGE_HOST}/api/session",
            "the app's items on the page host": f"{PAGE_HOST}/api/items",
        }
        statuses = {what: page.request.get(where).status for what, where in asked.items()}
    finally:
        page.close()
    assert f"{address.scheme}://{address.netloc}" == PAGE_HOST, f"the page came from {address}"
    assert statuses == dict.fromkeys(asked, NOT_FOUND), f"answered {statuses}"
    pictured = [status for path, site, status in answered if (path, site) == (SESSION, OTHER_SITE)]
    assert pictured == [REFUSED], f"the page's picture of the app's session was answered {pictured}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_kept_page_comes_from_the_page_host_alone(
    app: App, built_apart: Path, chrome: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api.settings, "page_origin", PAGE_HOST)
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    answered: list[tuple[str, str, int]] = []
    served = answers_kept(app_and_service(built_apart), answered)
    with listening(served, APP_PORT), chrome_browser(chrome) as browser:
        shown_from_the_page_host_alone(browser, item, answered)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_kept_page_comes_from_the_page_host_alone(
    app: App, built_apart: Path, webkit: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api.settings, "page_origin", PAGE_HOST)
    item = app.read_page("kept-article", ARTICLE_PAGE.encode())
    answered: list[tuple[str, str, int]] = []
    with listening(answers_kept(app_and_service(built_apart), answered), APP_PORT):
        shown_from_the_page_host_alone(webkit, item, answered)


# Pages that paint no background of their own as they are first shown: one that asks for the dark
# colour scheme, one whose root is dark in the dark scheme alone, and one whose body is dark in a
# frame 800 px wide or narrower. Where neither the page's root nor its body paints a background,
# infonium paints the root in the canvas colour of the page's own scheme; wherever the page's own
# rules paint either, as they turn, it leaves the root as the page has it.
def coloured_page(title: str, style: str) -> bytes:
    return (
        f"<!DOCTYPE html><html><head><title>{title}</title><style>{style}</style></head>"
        f"<body><article><h1>{title}</h1>{ARTICLE}</article></body></html>"
    ).encode()


DARK_SCHEME_PAGE = coloured_page("A Dark Article", ":root { color-scheme: dark; }")
DARK_IN_THE_DARK_PAGE = coloured_page(
    "A Twilight Article",
    "@media (prefers-color-scheme: dark) { html { background: #101820; color: #dde; } }",
)
DARK_WHEN_NARROW_PAGE = coloured_page(
    "A Narrow Article",
    "@media (max-width: 800px) { body { background: #1b2a41; color: #f1f1f1; } }",
)
COLOURS = """() => ({
  root: getComputedStyle(document.documentElement).backgroundColor,
  words: getComputedStyle(document.body).color,
})"""
ROOT_COLOUR = "() => getComputedStyle(document.documentElement).backgroundColor"
ROOT_COLOURED = "(colour) => getComputedStyle(document.documentElement).backgroundColor === colour"
COLOUR = re.compile(r"rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)")
# A colour each of whose channels is below the first is dark, and one each of whose channels is
# above the second is light.
DARK_BELOW = 64
LIGHT_ABOVE = 191
WHITE = "rgb(255, 255, 255)"
CLEAR = "rgba(0, 0, 0, 0)"
TWILIGHT = "rgb(16, 24, 32)"
TURNED_MILLISECONDS = 2_000
WIDE = ViewportSize(width=1024, height=1000)
NARROW = ViewportSize(width=780, height=1000)


def channels(colour: str) -> tuple[int, int, int, float]:
    found = COLOUR.fullmatch(colour)
    assert found is not None, f"{colour!r} is no colour"
    red, green, blue, alpha = found.groups()
    return int(red), int(green), int(blue), float(alpha or 1)


def shown_dark_with_light_words(browser: Browser, base: str, item: str) -> None:
    page = browser.new_page(viewport=WINDOW, color_scheme="light")
    try:
        opened_original(page, base, item)
        colours = kept_frame(page).evaluate(COLOURS)
    finally:
        page.close()
    *root, opaque = channels(colours["root"])
    *words, _ = channels(colours["words"])
    assert opaque == 1 and max(root) < DARK_BELOW and min(words) > LIGHT_ABOVE, (
        f"a page that asks for the dark scheme is shown in {colours}"
    )


def root_comes_to(frame: Frame, colour: str) -> str:
    # The colour the page's root comes to, given a moment to turn, which is the one expected
    # where it turns as it should.
    with suppress(PlaywrightTimeout):
        frame.wait_for_function(ROOT_COLOURED, arg=colour, timeout=TURNED_MILLISECONDS)
    return str(frame.evaluate(ROOT_COLOUR))


def roots_as_the_scheme_turns(browser: Browser, base: str, item: str, dark: str) -> list[str]:
    # The colour expected of the root in the dark scheme is given.
    page = browser.new_page(viewport=WINDOW, color_scheme="light")
    try:
        opened_original(page, base, item)
        frame = kept_frame(page)
        roots = [root_comes_to(frame, WHITE)]
        turns: list[tuple[Literal["dark", "light"], str]] = [("dark", dark), ("light", WHITE)]
        for scheme, colour in turns:
            page.emulate_media(color_scheme=scheme)
            roots.append(root_comes_to(frame, colour))
    finally:
        page.close()
    return roots


def roots_as_the_frame_narrows(browser: Browser, base: str, item: str) -> list[str]:
    page = browser.new_page(viewport=WIDE, color_scheme="light")
    try:
        opened_original(page, base, item)
        frame = kept_frame(page)
        roots = [root_comes_to(frame, WHITE)]
        for size, colour in ((NARROW, CLEAR), (WIDE, WHITE)):
            page.set_viewport_size(size)
            roots.append(root_comes_to(frame, colour))
    finally:
        page.close()
    return roots


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_page_that_asks_for_the_dark_scheme_is_shown_dark_with_light_words(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("dark-article", DARK_SCHEME_PAGE)
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        shown_dark_with_light_words(browser, base, item)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_page_that_asks_for_the_dark_scheme_is_shown_dark_with_light_words(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("dark-article", DARK_SCHEME_PAGE)
    with listening(app_and_service(built), APP_PORT) as base:
        shown_dark_with_light_words(webkit, base, item)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_root_is_painted_as_the_pages_own_rules_turn(
    app: App, built: Path, chrome: Path
) -> None:
    # The scheme turned to dark and back, and the frame narrowed and widened again. A page with
    # no rules of its own for either scheme is shown in the light one in both.
    plain = app.read_page("kept-article", ARTICLE_PAGE.encode())
    twilight = app.read_page("twilight-article", DARK_IN_THE_DARK_PAGE)
    narrow = app.read_page("narrow-article", DARK_WHEN_NARROW_PAGE)
    with listening(app_and_service(built), APP_PORT) as base, chrome_browser(chrome) as browser:
        schemed = {
            "plain": roots_as_the_scheme_turns(browser, base, plain, WHITE),
            "twilight": roots_as_the_scheme_turns(browser, base, twilight, TWILIGHT),
        }
        narrowed = roots_as_the_frame_narrows(browser, base, narrow)
    assert schemed == {"plain": [WHITE] * 3, "twilight": [WHITE, TWILIGHT, WHITE]}, (
        f"as the scheme turned, the roots were {schemed}"
    )
    assert narrowed == [WHITE, CLEAR, WHITE], f"as the frame narrowed, the root was {narrowed}"
