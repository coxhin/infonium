import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import ElementHandle, Page, ViewportSize, sync_playwright
from starlette.types import ASGIApp, Receive, Scope, Send

from infonium.library import LOCAL_OWNER
from tests.built_app import app_and_service, built_into, listening
from tests.service import App, Source, keep_sources
from tests.test_notes import note_draft, written
from tests.translation_standin import (
    Ledgered,
    Passage,
    kept,
    long_paragraphs,
    plain,
    translated_whole,
    translating,
)

# The search in a browser (docs/reference.md, "Searching the library"): the app, built as it is
# served, against the service with its stand-ins, in Chrome at 1600 pixels. / takes the keyboard
# to the box at the head of the sidebar, and two Chinese characters typed find the source and the
# note that hold them side by side; the chips choose among them by the counts they say, and Escape
# leaves the space as it was, with the keyboard where it was. Enter opens the source marked at the
# passage found, glowing as an opened citation does, and Back returns; a hit in a translation
# opens the source in its translation, glowing there, for that opening alone, so that the next
# source opened is shown in the reader's own setting and, with 打开时自动翻译 on, not sent to be
# translated; a translation that arrives after the passage is shown glows there without taking
# the reader back to it; a note opens in the notes space with the words found marked, until a
# press in it. Below 1600 pixels the rail's press, and /, bring the box over the rail for one
# search.
APP_PORT = 9074
WINDOW = ViewportSize(width=1600, height=1000)
RAIL_WINDOW = ViewportSize(width=1280, height=900)
# How long the service may take to index what a test kept before the page searches it.
INDEXED_SECONDS = 10.0
LOOK_SECONDS = 0.1
# How long the page may take to show what it is asked for, in milliseconds.
SHOWN_MS = 10_000
LEDGER_TITLE = "码头的账簿"
LEDGER = [
    "码头每天早上开门。",
    "港口的检索系统很快。记录都在账簿里。",
    "傍晚的时候船都回来了。",
]
TIDES_TITLE = "Tide table"
TIDES = ["The tide rose over the harbour wall.", "Boats waited for the morning."]
# How the stand-in translates each block of the tide table.
TIDES_TRANSLATED = {TIDES[0]: "潮汐漫过了港口的墙。", TIDES[1]: "船只等着天亮。"}
OTHER_TITLE = "Another source"
OTHER = ["A second source that nobody has translated yet.", "It has two paragraphs."]
# A long source whose translation of one paragraph, far down, alone holds the words sought.
LONG_PARAGRAPHS = 80
FAR_BLOCK = 40
FAR_TRANSLATED = "灯塔照亮了这一段。"
NEAR_TRANSLATED = "译文的一段。"
LIGHTHOUSE = "灯塔"
NOTE_TITLE = "账簿笔记"
NOTE = "这篇笔记写到检索的办法。\n\n另一段说的是别的事。"
# Two characters that the ledger and the note hold side by side, and two that only the
# translation of the tide table's first block holds.
SOUGHT = "检索"
TRANSLATED_ONLY = "潮汐"
BOX = '.sidebar-tools input[role="combobox"]'
FLOAT_BOX = '.search-float input[role="combobox"]'
PANEL = ".search-results"
ANSWERED = f'{PANEL} [role="listbox"][aria-busy="false"]'
ROW_TITLES = f'{PANEL} [role="option"] .found-title'
MARKED_ROW = f'{PANEL} [role="option"][aria-selected="true"]'
CHIPS = f"{PANEL} .search-kinds .chip"
SHOWN_SPACE = '.space[data-shown="true"]'
TREE_ROW = '.sidebar-space[data-shown="true"] .sidebar-tree [tabindex="0"]'
SETTING_ON = '.setting-switch button[aria-pressed="true"]'
# What the chips say, by name, with the count each holds.
CHIP_COUNTS = """() => Object.fromEntries(
  [...document.querySelectorAll('.search-results .chip')].map((chip) =>
    [chip.firstChild.textContent, Number(chip.querySelector('.search-count').textContent)]))"""
# Whether the reader's glow lies over the words: it is drawn in highlights named anchor-1 to
# anchor-24 (glowing.ts), one at a time, as it fades.
GLOWING = """(words) => [...CSS.highlights].some(([name, highlight]) =>
  name.startsWith('anchor-') && [...highlight].some((range) => range.toString().includes(words)))"""
# Whether the words found, and nothing else, are marked in the note's editor.
MARKED = """(words) => {
  const marked = CSS.highlights.get('found-words');
  return marked !== undefined && marked.size > 0
    && [...marked].every((range) => range.toString() === words);
}"""
FOCUSED = "(element) => document.activeElement === element"
STORED_SETTING = "() => localStorage.getItem('infonium.setting')"
# What scrolls the reader, and how far it is scrolled.
READER_SCROLLER = """() => {
  const main = document.querySelector('main');
  return ['auto', 'scroll'].includes(getComputedStyle(main).overflowY)
    ? main : document.scrollingElement;
}"""
READER_TOP = f"() => ({READER_SCROLLER})().scrollTop"
SCROLL_READER = f"(top) => {{ ({READER_SCROLLER})().scrollTop = top; }}"
# How far the reader is scrolled once it stops moving, as a passage brought into view ends its
# scroll.
SETTLED_TOP = f"""async () => {{
  let before;
  let now = ({READER_TOP})();
  while (now !== before) {{
    before = now;
    await new Promise((settled) => setTimeout(settled, 200));
    now = ({READER_TOP})();
  }}
  return now;
}}"""
GLOWS = "() => [...CSS.highlights.keys()].some((name) => name.startsWith('anchor-'))"
# How long the page is watched for a request it should not make, or a scroll it should not
# make, in milliseconds; and how far a reader that stays may be found from where it was, in
# pixels.
SETTLE_MS = 1500
STAYED_PX = 10


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def searched_by_service(app: App, query: str) -> dict[str, Any]:
    answer = app.client.get("/api/search", params={"query": query})
    assert answer.status_code == 200, f"a search failed: {answer.text}"
    found: dict[str, Any] = answer.json()
    return found


def indexed(app: App, query: str, items: int, notes: int) -> dict[str, Any]:
    # The service's answer once its index holds what the test kept.
    deadline = time.monotonic() + INDEXED_SECONDS
    while True:
        found = searched_by_service(app, query)
        if not found["building"] and (found["items"], found["notes"]) == (items, notes):
            return found
        if time.monotonic() > deadline:
            pytest.fail(f"the index did not take in what the test kept in time: {found}")
        time.sleep(LOOK_SECONDS)


def opened(page: Page, base: str) -> str:
    # The reading space as the page opens it, and where the window is.
    page.goto(f"{base}/")
    page.locator(BOX).wait_for()
    hash_now: str = page.evaluate("() => location.hash")
    return hash_now


def typed(page: Page, words: str) -> None:
    # The words typed into the box that has the keyboard, and the page's answer to them.
    page.keyboard.type(words)
    page.wait_for_function(
        "(words) => document.activeElement.value === words", arg=words, timeout=SHOWN_MS
    )
    page.locator(ANSWERED).wait_for(timeout=SHOWN_MS)


def chosen(page: Page, name: str) -> None:
    page.locator(CHIPS, has_text=name).click()
    page.locator(f'{CHIPS}[aria-pressed="true"]', has_text=name).wait_for(timeout=SHOWN_MS)
    page.locator(ANSWERED).wait_for(timeout=SHOWN_MS)


def shown_space(page: Page) -> str | None:
    return page.locator(SHOWN_SPACE).get_attribute("data-space")


def leaves_the_space_as_it_was(page: Page, base: str) -> None:
    before = opened(page, base)
    tools = page.locator(".sidebar-tools")
    assert tools.locator(":scope > :first-child").locator("input[role=combobox]").count() == 1
    assert tools.locator(":scope > :nth-child(2).sidebar-add").count() == 1
    row = page.locator(TREE_ROW).first
    row.focus()
    came_from: ElementHandle = row.element_handle()
    page.keyboard.press("/")
    assert page.evaluate(FOCUSED, page.locator(BOX).element_handle()), (
        "/ did not take the keyboard to the search's box"
    )
    typed(page, SOUGHT)
    assert page.evaluate(CHIP_COUNTS) == {"全部": 2, "来源": 1, "笔记": 1}, (
        f"the chips do not count the source and the note: {page.evaluate(CHIP_COUNTS)}"
    )
    assert page.locator(ROW_TITLES).all_inner_texts() == [LEDGER_TITLE, NOTE_TITLE]
    for chip, titles in [("笔记", [NOTE_TITLE]), ("来源", [LEDGER_TITLE])]:
        chosen(page, chip)
        assert page.locator(ROW_TITLES).all_inner_texts() == titles, (
            f"the chip {chip} did not choose what it names"
        )
    chosen(page, "全部")
    page.keyboard.press("Escape")
    page.locator(PANEL).wait_for(state="detached", timeout=SHOWN_MS)
    assert page.evaluate(FOCUSED, came_from), "Escape did not give the keyboard back where it was"
    assert (page.evaluate("() => location.hash"), shown_space(page)) == (before, "read"), (
        "Escape did not leave the space as it was"
    )


def opens_a_source_at_the_passage(page: Page, base: str, ledger: Source) -> None:
    before = opened(page, base)
    page.mouse.click(WINDOW["width"] / 2, WINDOW["height"] / 2)
    page.keyboard.press("/")
    typed(page, SOUGHT)
    assert page.locator(MARKED_ROW).locator(".found-title").inner_text() == LEDGER_TITLE
    page.keyboard.press("Enter")
    page.wait_for_function(
        "(link) => location.hash === link", arg=f"#/items/{ledger.item}", timeout=SHOWN_MS
    )
    page.wait_for_function(GLOWING, arg=SOUGHT, timeout=SHOWN_MS)
    page.go_back()
    page.wait_for_function("(link) => location.hash === link", arg=before, timeout=SHOWN_MS)
    assert shown_space(page) == "read", "Back after an opening did not return where it was"


def holding_translations_of(served: ASGIApp, item_id: str, holding: threading.Event) -> ASGIApp:
    # The service, with the item's translation held back from the page while the event is set.
    path = f"/items/{item_id}/translation"

    async def held(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].endswith(path):
            while holding.is_set():
                await asyncio.sleep(LOOK_SECONDS)
        await served(scope, receive, send)

    return held


def opens_a_translation_hit_in_the_translation_for_that_opening(
    page: Page, base: str, app: App, tides: Source, other: Source
) -> None:
    on_opening = app.client.patch("/api/preferences", json={"translate_on_opening": True})
    assert on_opening.status_code == 200, f"the preference was not taken: {on_opening.text}"
    opened(page, base)
    page.mouse.click(WINDOW["width"] / 2, WINDOW["height"] / 2)
    page.keyboard.press("/")
    typed(page, TRANSLATED_ONLY)
    assert page.locator(ROW_TITLES).all_inner_texts() == [TIDES_TITLE]
    assert "译文" in page.locator(f"{MARKED_ROW} .found-told").inner_text(), (
        "a hit in a translation is not said to be one"
    )
    page.keyboard.press("Enter")
    page.wait_for_function(
        "(link) => location.hash === link", arg=f"#/items/{tides.item}", timeout=SHOWN_MS
    )
    page.locator(SETTING_ON, has_text="译文").wait_for(timeout=SHOWN_MS)
    page.wait_for_function(GLOWING, arg=TRANSLATED_ONLY, timeout=SHOWN_MS)
    sent: list[str] = []
    translation = f"/items/{other.item}/translation"
    page.on(
        "request", lambda request: sent.append(request.url) if translation in request.url else None
    )
    page.evaluate("(link) => { location.hash = link; }", f"#/items/{other.item}")
    page.locator('[data-block="0"]', has_text=OTHER[0]).wait_for(timeout=SHOWN_MS)
    page.wait_for_timeout(SETTLE_MS)
    assert sent == [], f"the source opened after a hit in a translation was translated: {sent}"
    shown_in = page.locator(SETTING_ON).inner_text()
    assert (shown_in, page.evaluate(STORED_SETTING)) == ("原文", None), (
        f"a hit in a translation set the reader's switch: the next source shows {shown_in}"
    )
    app.client.patch("/api/preferences", json={"translate_on_opening": False})


def glows_a_late_translation_where_the_reader_is(
    page: Page, base: str, far: Ledgered, holding: threading.Event
) -> None:
    opened(page, base)
    page.mouse.click(WINDOW["width"] / 2, WINDOW["height"] / 2)
    page.keyboard.press("/")
    typed(page, LIGHTHOUSE)
    holding.set()
    page.keyboard.press("Enter")
    page.wait_for_function(
        "(link) => location.hash === link", arg=f"#/items/{far.item_id}", timeout=SHOWN_MS
    )
    page.locator(SETTING_ON, has_text="译文").wait_for(timeout=SHOWN_MS)
    page.wait_for_function(GLOWS, timeout=SHOWN_MS)
    assert page.evaluate(SETTLED_TOP) > STAYED_PX, "the passage far down was not brought into view"
    page.evaluate(SCROLL_READER, 0)
    assert page.evaluate(SETTLED_TOP) == 0, "the reader did not stay where it was scrolled to"
    holding.clear()
    page.wait_for_function(GLOWING, arg=LIGHTHOUSE, timeout=SHOWN_MS)
    top = page.evaluate(SETTLED_TOP)
    assert top <= STAYED_PX, f"the translation's arrival took the reader back to the passage: {top}"


def opens_a_note_with_the_words_marked(page: Page, base: str, tides: Source) -> None:
    page.goto(f"{base}/#/items/{tides.item}")
    page.locator(BOX).wait_for()
    page.mouse.click(WINDOW["width"] / 2, WINDOW["height"] / 2)
    page.keyboard.press("/")
    typed(page, SOUGHT)
    chosen(page, "笔记")
    page.keyboard.press("Enter")
    page.wait_for_function(
        "() => document.querySelector('.space[data-shown=\"true\"]').dataset.space === 'notes'",
        timeout=SHOWN_MS,
    )
    page.wait_for_function(MARKED, arg=SOUGHT, timeout=SHOWN_MS)
    page.locator('.note-editor[data-place="space"] .ProseMirror').click()
    page.wait_for_function("() => !CSS.highlights.has('found-words')", timeout=SHOWN_MS)
    page.go_back()
    page.wait_for_function(
        "(link) => location.hash === link", arg=f"#/items/{tides.item}", timeout=SHOWN_MS
    )
    assert shown_space(page) == "read", "Back after opening a note did not return to the source"


def brings_the_box_over_the_rail(page: Page, base: str) -> None:
    page.set_viewport_size(RAIL_WINDOW)
    page.goto(f"{base}/")
    press = page.locator(".rail-search")
    press.wait_for()
    press.click()
    page.locator(FLOAT_BOX).wait_for(timeout=SHOWN_MS)
    assert page.evaluate(FOCUSED, page.locator(FLOAT_BOX).element_handle()), (
        "the rail's press did not take the keyboard to the box it brings"
    )
    page.keyboard.press("Escape")
    page.locator(FLOAT_BOX).wait_for(state="detached", timeout=SHOWN_MS)
    assert page.evaluate(FOCUSED, press.element_handle()), (
        "Escape did not give the keyboard back to the rail's press"
    )
    add = page.locator(".rail-search + .rail-add")
    add.click()
    panel = page.locator("dialog.add-panel[open]")
    panel.wait_for(timeout=SHOWN_MS)
    assert page.evaluate(FOCUSED, panel.locator("input[type=text]").element_handle())
    page.keyboard.press("Escape")
    panel.wait_for(state="detached", timeout=SHOWN_MS)
    assert page.evaluate(FOCUSED, add.element_handle())
    page.mouse.click(RAIL_WINDOW["width"] / 2, RAIL_WINDOW["height"] / 2)
    page.keyboard.press("/")
    page.locator(FLOAT_BOX).wait_for(timeout=SHOWN_MS)
    typed(page, SOUGHT)
    assert page.locator(ROW_TITLES).all_inner_texts() == [LEDGER_TITLE, NOTE_TITLE]


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_search_finds_chooses_opens_where_found_and_leaves_the_space_as_it_was(
    app: App, built: Path, chrome: Path
) -> None:
    [ledger, tides, other] = keep_sources(
        app.store,
        LOCAL_OWNER,
        [(LEDGER_TITLE, LEDGER), (TIDES_TITLE, TIDES), (OTHER_TITLE, OTHER)],
    )
    far = kept(app, long_paragraphs(LONG_PARAGRAPHS))

    def translated(passage: Passage) -> str:
        text = plain(passage.text)
        if text in TIDES_TRANSLATED:
            return TIDES_TRANSLATED[text]
        return FAR_TRANSLATED if text.startswith(f"Paragraph {FAR_BLOCK} ") else NEAR_TRANSLATED

    app.model.reset(translating(translated))
    translated_whole(app, tides.item)
    translated_whole(app, far.item_id)
    written(app, note_draft(NOTE_TITLE, NOTE, []))
    indexed(app, SOUGHT, items=1, notes=1)
    indexed(app, LIGHTHOUSE, items=1, notes=0)
    hit = indexed(app, TRANSLATED_ONLY, items=1, notes=0)["found"][0]
    assert hit["passage"]["translation"] is not None, f"the hit is not in the translation: {hit}"
    holding = threading.Event()
    served = holding_translations_of(app_and_service(built), far.item_id, holding)
    with listening(served, APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            leaves_the_space_as_it_was(browser.new_page(viewport=WINDOW), base)
            opens_a_source_at_the_passage(browser.new_page(viewport=WINDOW), base, ledger)
            opens_a_translation_hit_in_the_translation_for_that_opening(
                browser.new_page(viewport=WINDOW), base, app, tides, other
            )
            glows_a_late_translation_where_the_reader_is(
                browser.new_page(viewport=WINDOW), base, far, holding
            )
            opens_a_note_with_the_words_marked(browser.new_page(viewport=WINDOW), base, tides)
            brings_the_box_over_the_rail(browser.new_page(viewport=WINDOW), base)
        finally:
            holding.clear()
            browser.close()
