import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, ViewportSize, sync_playwright

from tests.built_app import app_and_service, built_into, listening
from tests.service import App

# The kept page (原件) in a browser, in the app as it is built, against the service with its
# stand-ins: the page in its sealed frame, and the reader's side of their talk (pagetalk.ts).
APP_PORT = 9058
WINDOW = ViewportSize(width=1600, height=1000)
ORIGINAL = re.compile("^(原件|Original)$")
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
    page.get_by_role("tab", name=ORIGINAL).click()
    page.wait_for_function(SHOWN, timeout=SHOWN_MILLISECONDS)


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
