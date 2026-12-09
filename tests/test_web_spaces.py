import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Request, ViewportSize, sync_playwright

from infonium import api
from tests.built_app import app_and_service, built_into, listening
from tests.service import App

# The spaces in a browser (docs/reference.md, "Spaces and addresses"): the app, built as it is
# served, against the service with its stand-ins. Beside the sidebar, at 1600 pixels, a switch
# between spaces shows the reading space again where it was left, adds one step to the tab's
# history, which Back and Forward walk, and asks nothing of the service once a space was shown;
# the settings page leads back to the reading space as it was left too. On the phone's layout, where
# the window scrolls, the reading tab does so as it comes back from the settings tab, and Back past
# them.
APP_PORT = 9054
# How long a space takes to ask what it shows the first time and to draw it.
SETTLE_MILLISECONDS = 1000
WINDOW = ViewportSize(width=1600, height=1000)
# The widest window the phone's layout takes.
ONE_COLUMN = ViewportSize(width=1024, height=768)
MODELS_GROUP = "#/settings/models"
# The press at the sidebar's foot that opens the settings page, by its name in either language.
SETTINGS_PRESS = re.compile("^(设置|Settings)$")
PARAGRAPHS = 40
TOP_PARAGRAPH = 12
ESSAY = "".join(
    f"<p>Paragraph {number} of the essay on spaces. It runs for a few sentences so that the "
    "reader has lines to scroll past: the first says where it stands, the second what it is "
    f"about, and the third, again, that it is paragraph {number}, which tells it from the "
    "others when the place is measured.</p>"
    for number in range(1, PARAGRAPHS + 1)
)
ESSAY_PAGE = (
    "<!DOCTYPE html><html><head><title>An Essay on Spaces</title></head><body><article>"
    f"<h1>An Essay on Spaces</h1>{ESSAY}</article></body></html>"
)
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES, SUBSCRIPTIONS = range(3)
SPACE_HEADS = {READ: "#/items/", NOTES: "#/notes", SUBSCRIPTIONS: "#/subscriptions"}
# The first words of the reader's top line and how far below the reader's head it stands: the
# block under a point just below the head.
TOP_LINE = """() => {
  const main = document.querySelector('main');
  const head = document.querySelector('.reading-head');
  const box = main.getBoundingClientRect();
  const top = Math.max(box.top, head ? head.getBoundingClientRect().bottom : 0, 0);
  const hit = document.elementFromPoint(box.left + box.width / 2, top + 8);
  const block = hit && hit.closest('p, h1, h2, h3, li, figure, pre, blockquote, table');
  return block && {
    words: block.textContent.trim().slice(0, 40),
    below: +(block.getBoundingClientRect().top - top).toFixed(1),
  };
}"""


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


def where(page: Page) -> tuple[str, int]:
    shown: tuple[str, int] = tuple(page.evaluate("[location.hash, history.length]"))
    return shown


def top_line(page: Page) -> dict[str, Any]:
    line: dict[str, Any] = page.evaluate(TOP_LINE)
    return line


def switched(page: Page, asked: Asked, space: int) -> list[str]:
    # Presses a space's segment of the switch; what it asked of the service.
    held = len(asked.paths)
    page.locator(".space-switch a").nth(space).click()
    page.wait_for_function("(head) => location.hash.startsWith(head)", arg=SPACE_HEADS[space])
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    return asked.since(held)


def walked(page: Page, asked: Asked, back: bool) -> list[str]:
    held = len(asked.paths)
    if back:
        page.go_back()
    else:
        page.go_forward()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    return asked.since(held)


def keeps_the_reading_space(page: Page, base: str, item: str) -> None:
    item_link = f"#/items/{item}"
    page.set_viewport_size(WINDOW)
    page.goto(f"{base}/{item_link}")
    page.locator("main p", has_text=f"Paragraph {PARAGRAPHS} of").wait_for()
    page.locator("main p", has_text=f"Paragraph {TOP_PARAGRAPH} of").evaluate(
        "(block) => block.scrollIntoView({ block: 'center' })"
    )
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    line = top_line(page)
    _, steps = where(page)
    asked = Asked(page)

    first_showings = [switched(page, asked, NOTES), switched(page, asked, SUBSCRIPTIONS)]
    for made in first_showings:
        assert not [path for path in made if item in path], f"the item was asked for: {made}"
    assert switched(page, asked, READ) == [], "going back to the reading space asked for more"
    assert where(page) == (item_link, steps + 3), "a switch did not add one step to the history"
    assert top_line(page) == line, "the reader's top line moved across the switches"

    again = [switched(page, asked, space) for space in (NOTES, SUBSCRIPTIONS, READ)]
    assert again == [[], [], []], f"a space shown again asked for more: {again}"
    assert where(page) == (item_link, steps + 6)

    for head in (SPACE_HEADS[SUBSCRIPTIONS], SPACE_HEADS[NOTES], item_link):
        assert walked(page, asked, back=True) == [], f"Back to {head} asked for more"
        shown, length = where(page)
        assert shown.startswith(head) and length == steps + 6, f"Back went to {shown}"
    assert top_line(page) == line, "the reader's top line moved after Back"
    assert walked(page, asked, back=False) == []
    assert where(page)[0].startswith(SPACE_HEADS[NOTES]), "Forward did not go again"
    assert switched(page, asked, READ) == []

    # The settings page, opened from the sidebar's foot, leads back to the reading space by
    # 「← 回到阅读」 as it was left, without reading the item again.
    _, steps = where(page)
    held = len(asked.paths)
    page.locator(".sidebar-foot").get_by_role("button", name=SETTINGS_PRESS).click()
    page.wait_for_function("() => location.hash.startsWith('#/settings')")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert not [path for path in asked.since(held) if item in path]
    held = len(asked.paths)
    page.locator(".settings-back").click()
    page.wait_for_function("(link) => location.hash === link", arg=item_link)
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert asked.since(held) == [], "coming back from the settings page asked for more"
    assert where(page) == (item_link, steps + 2), "the settings page did not add one step each way"
    assert top_line(page) == line, "the reader's top line moved across the settings page"


def keeps_the_reading_space_in_one_column(page: Page, base: str, item: str) -> None:
    # The settings tab reached as 去设置 reaches it, from the reader's place, and left by the
    # reading tab, the phone's way back; then Back to it and Back again.
    item_link = f"#/items/{item}"
    page.set_viewport_size(ONE_COLUMN)
    page.goto(f"{base}/{item_link}")
    page.locator("main p", has_text=f"Paragraph {PARAGRAPHS} of").wait_for()
    page.locator("main p", has_text=f"Paragraph {TOP_PARAGRAPH} of").evaluate(
        "(block) => scrollTo(0, block.getBoundingClientRect().top + scrollY - 200)"
    )
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    line = top_line(page)
    asked = Asked(page)
    page.evaluate("(link) => { location.hash = link; }", MODELS_GROUP)
    page.wait_for_function("(link) => location.hash === link", arg=MODELS_GROUP)
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    page.locator(".tab-bar a").nth(READ).click()
    page.wait_for_function("(link) => location.hash === link", arg=item_link)
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert top_line(page) == line, "the reading tab did not find the reader where it was"
    for link in (MODELS_GROUP, item_link):
        page.go_back()
        page.wait_for_function("(link) => location.hash === link", arg=link)
        page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert top_line(page) == line, "Back past the settings page did not find the reader there"
    assert not [path for path in asked.paths if item in path], "the item was read again"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_switch_keeps_the_readers_place_adds_a_step_and_asks_nothing_again(
    app: App, built: Path, chrome: Path
) -> None:
    item = app.read_page("spaces-essay", ESSAY_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            keeps_the_reading_space(browser.new_page(), base, item)
            keeps_the_reading_space_in_one_column(browser.new_page(), base, item)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_switch_keeps_the_readers_place_adds_a_step_and_asks_nothing_again(
    app: App, built: Path, webkit: Browser
) -> None:
    item = app.read_page("spaces-essay", ESSAY_PAGE.encode())
    with listening(app_and_service(built), APP_PORT) as base:
        keeps_the_reading_space(webkit.new_page(), base, item)
        keeps_the_reading_space_in_one_column(webkit.new_page(), base, item)
