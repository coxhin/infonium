import json
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from playwright.sync_api import Browser, Frame, Locator, Page, ViewportSize, expect, sync_playwright
from pydantic import BaseModel

from infonium.library import LOCAL_OWNER
from infonium.pdf_collection import assessment_table
from tests.built_app import app_and_service, built_into, listening
from tests.model_standin import Asked, Reply
from tests.notebook import marked_view, passage
from tests.pdf_engine_standin import PDF_DATA
from tests.service import OVERVIEW, App, digest_reply, keep_sources, stand
from tests.test_arrival import ARRIVAL, arrived_entry, held_until
from tests.test_arrival import PDF as ARRIVING_PDF
from tests.test_preferences import changed
from tests.test_web_sheets import box, drag, settled
from tests.translation_standin import kept, long_paragraphs, translated_whole, translating

pytestmark = pytest.mark.usefixtures("pdf_flash")

# The views of an item in a browser (docs/reference.md, "What it reads"): the app, built as it is
# served, against the service with its stand-ins. 文本 and 原件 share what scrolls the reader, the
# pane at 1600 pixels and the window in one column, and each comes back where the reader left it:
# 文本 at the same scroll, and 原件 with its page where it was in the frame and, in one column, the
# window where it was. A passage pointed at while a view is away is shown when it comes back, in
# place of where it was left. A PDF's pages and its text each keep their place too. On a phone,
# the line 原件 says in place of a PDF's pages or a web page, while it opens and where it cannot be
# opened, stands in from the window's edges, as the reader's other notes do, and so does the line
# said in place of the pages a PDF read for the first time shows, where they cannot be opened.
# In 对照 a PDF's page stands beside its translation from the same window widths on whether or not
# the column beside the reader has an edge of its own.
APP_PORT = 9862
WINDOW = ViewportSize(width=1600, height=1000)
# The narrowest windows with room for a PDF's page beside its translation, by how the column beside
# the reader stands, the sidebar unfolded.
NARROWEST_PAIRS = {"folded": 1722, "unfolded": 2106}
# An iPhone 15 Pro's window.
PHONE = ViewportSize(width=393, height=852)
# How long a view takes to come on show and settle, its frame or its pages laid out.
SETTLE_MILLISECONDS = 800
TEXT, ORIGINAL = "文本", "原件"
PARAGRAPHS = 60
POINTED_PARAGRAPH = 55
ESSAY = "".join(
    f"<p>Paragraph {number} of the essay on views. It runs for a few sentences so that the "
    "reader has lines to scroll past: the first says where it stands, the second what it is "
    f"about, and the third, again, that it is paragraph {number}.</p>"
    for number in range(1, PARAGRAPHS + 1)
)
ESSAY_PAGE = (
    "<!DOCTYPE html><html><head><title>An Essay on Views</title></head><body><article>"
    f"<h1>An Essay on Views</h1>{ESSAY}</article></body></html>"
)
# Where the kept page is scrolled in its frame, in pixels.
FRAME_PLACE = 900
# A scroll this many pixels from another is the same place.
SAME = 1
# A PDF of four pages with a text layer, which the engine's stand-in reads as it was once read.
PDF_SAMPLE = "mixed_layers"
# What scrolls the reader: the pane, or in one column, where the pane does not, the window.
SCROLLER = """() => {
  const main = document.querySelector('main');
  return ['auto', 'scroll'].includes(getComputedStyle(main).overflowY)
    ? main
    : document.scrollingElement;
}"""
READER_TOP = f"() => ({SCROLLER})().scrollTop"
READER_FURTHEST = f"() => {{ const s = ({SCROLLER})(); return s.scrollHeight - s.clientHeight; }}"
SCROLL_READER = f"(top) => {{ ({SCROLLER})().scrollTop = top; }}"
# The kept page's scroll and a scroll of it, read and made in its own frame, as the seal leaves
# the app no way into it.
FRAME_TOP = "() => scrollY"
SCROLL_FRAME = "(top) => scrollTo(0, top)"
# Whether an element stands whole in what the pane shows between the reader's head and its status
# line.
UNCOVERED = """(element) => {
  const place = element.getBoundingClientRect();
  const head = document.querySelector('.reading-head').getBoundingClientRect().bottom;
  const foot = document.querySelector('main > .status-line').getBoundingClientRect().top;
  return place.top >= head && place.bottom <= foot;
}"""
# What 原件 says while it opens, and where it cannot be opened.
OPENING, UNOPENED = "正在打开原件", "原件打不开"
# How far a line's words stand from either edge of the window, and the pad the reader's notes are
# set in by.
FROM_THE_EDGES = """(line) => {
  const probe = document.createElement('div');
  probe.style.width = 'var(--pad)';
  document.body.append(probe);
  const pad = probe.getBoundingClientRect().width;
  probe.remove();
  const words = document.createRange();
  words.selectNodeContents(line);
  const boxes = [...words.getClientRects()];
  return {
    pad,
    left: Math.min(...boxes.map((box) => box.left)),
    right: document.documentElement.clientWidth - Math.max(...boxes.map((box) => box.right)),
  };
}"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


@pytest.fixture
def gate(tmp_path: Path) -> Iterator[Path]:
    # Where a held engine waits; opened at the end, so that no engine is left waiting.
    opened = tmp_path / "gate"
    yield opened
    opened.touch()


def reader_top(page: Page) -> float:
    top: float = page.evaluate(READER_TOP)
    return top


def scrolled_to_the_middle(page: Page) -> float:
    page.evaluate(SCROLL_READER, page.evaluate(READER_FURTHEST) // 2)
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    return reader_top(page)


def open_phone_display(page: Page, press: Callable[[float, float], None]) -> Locator:
    # Press the sticky control where it stands. A locator click can scroll the reader to
    # bring the control below its own scroll padding before pressing it.
    opener = page.locator(".reading-head .display-control")
    opener.wait_for()
    box = opener.bounding_box()
    assert box is not None, "the display control is not on show"
    press(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    return page.get_by_role("dialog", name="显示与翻译")


def show(page: Page, view: str) -> None:
    size = page.viewport_size
    if size is not None and size["width"] <= 1024:
        dialog = open_phone_display(page, page.mouse.click)
        tab = dialog.get_by_role("tab", name=view, exact=True)
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true")
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        return
    # The wide reader's tab is pressed where it stands. Playwright's click would first scroll
    # the tab into view, past the room the pane sets aside for the head it stands in.
    tab = page.get_by_role("tab", name=view, exact=True)
    box = tab.bounding_box()
    assert box is not None, f"the tab {view} is not on show"
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_function(
        "(tab) => tab.getAttribute('aria-selected') === 'true'", arg=tab.element_handle()
    )
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def opened(page: Page, base: str, item: str, size: ViewportSize) -> None:
    page.set_viewport_size(size)
    page.goto(f"{base}/#/items/{item}")
    page.locator("main p", has_text=f"Paragraph {PARAGRAPHS} of").wait_for()
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def original_on_show(page: Page) -> None:
    show(page, ORIGINAL)
    page.wait_for_function(
        "() => { const frame = document.querySelector('.webpage-frame');"
        " return frame !== null && frame.style.visibility !== 'hidden'; }"
    )
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def kept_frame(page: Page) -> Frame:
    [frame] = [frame for frame in page.frames if urlparse(frame.url).path.endswith("/page")]
    return frame


def same(first: float, second: float) -> bool:
    return abs(first - second) <= SAME


def keeps_the_texts_place(page: Page, base: str, item: str, size: ViewportSize) -> None:
    # 文本 scrolled to its middle, 原件 shown, and 文本 again.
    opened(page, base, item, size)
    left = scrolled_to_the_middle(page)
    original_on_show(page)
    show(page, TEXT)
    assert same(reader_top(page), left), (
        f"at {size}, 文本 left at {left} came back at {reader_top(page)}"
    )


def keeps_the_originals_place(page: Page, base: str, item: str, size: ViewportSize) -> None:
    # 原件 shown, its page scrolled in the frame and, in one column, the window halfway along the
    # room 原件 leaves it; 文本 shown, and 原件 again.
    opened(page, base, item, size)
    original_on_show(page)
    kept_frame(page).evaluate(SCROLL_FRAME, FRAME_PLACE)
    scrolled_to_the_middle(page)
    left = (reader_top(page), kept_frame(page).evaluate(FRAME_TOP))
    assert left[1] == FRAME_PLACE, "the kept page did not scroll in its frame"
    show(page, TEXT)
    show(page, ORIGINAL)
    back = (reader_top(page), kept_frame(page).evaluate(FRAME_TOP))
    assert same(back[0], left[0]) and same(back[1], left[1]), (
        f"at {size}, 原件 left with the reader and its page at {left} came back at {back}"
    )


def shows_a_passage_pointed_at_while_away(page: Page, base: str, item: str) -> None:
    # 文本 left in its middle; on 原件 the highlight of a paragraph near the end is pressed in the
    # column beside the reader, which points at its passage.
    opened(page, base, item, WINDOW)
    text_place = scrolled_to_the_middle(page)
    original_on_show(page)
    page.locator("aside.side").get_by_role("tab", name="笔记", exact=True).click()
    page.locator("aside.side .marked-words").click()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    show(page, TEXT)
    pointed = page.locator("main p", has_text=f"Paragraph {POINTED_PARAGRAPH} of")
    assert pointed.evaluate(UNCOVERED), (
        f"the passage pointed at while 原件 was on show is not shown in 文本, which stands at "
        f"{reader_top(page)} where it was left at {text_place}"
    )
    assert not same(reader_top(page), text_place), "文本 came back where it was left"


def keeps_a_pdfs_places(page: Page, base: str, item: str) -> None:
    # A PDF opens on its pages; they are scrolled to their middle, and its text, shown, to its
    # own.
    page.set_viewport_size(WINDOW)
    page.goto(f"{base}/#/items/{item}")
    page.locator("main .page:not([hidden]) canvas").first.wait_for()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    pages_place = scrolled_to_the_middle(page)
    show(page, TEXT)
    text_place = scrolled_to_the_middle(page)
    assert not same(pages_place, text_place), "the PDF's text is scrolled as its pages are"
    show(page, ORIGINAL)
    assert same(reader_top(page), pages_place), (
        f"the pages left at {pages_place} came back at {reader_top(page)}"
    )
    show(page, TEXT)
    assert same(reader_top(page), text_place), (
        f"the text left at {text_place} came back at {reader_top(page)}"
    )


def essay_with_a_highlight(app: App) -> str:
    # The essay read, with its kept page, and a highlight of the start of a paragraph near its end.
    item = app.read_page("views-essay", ESSAY_PAGE.encode())
    document: dict[str, Any] = app.client.get(f"/api/items/{item}/document").json()
    blocks = [block["text"] for block in document["blocks"]]
    [number] = [
        number
        for number, text in enumerate(blocks)
        if text.startswith(f"Paragraph {POINTED_PARAGRAPH} of")
    ]
    marked_view(app, item, passage(document["id"], blocks, [(number, 0, len(blocks[number]))]))
    return item


def read_as_one_pdf(app: App, standin_pdf_engine: Callable[..., Path]) -> str:
    # Navigation tests without a directory still use the four-page mixed sample.
    app.model.reset(lambda _: Reply(pieces=['{"works": []}']))
    return read_pdf(app, standin_pdf_engine)


def read_pdf(app: App, standin_pdf_engine: Callable[..., Path]) -> str:
    standin_pdf_engine("trap").write_text(standin_pdf_engine(PDF_SAMPLE).read_text())
    content = (PDF_DATA / "samples" / f"{PDF_SAMPLE}.pdf").read_bytes()
    entry = app.settled(app.upload(f"{PDF_SAMPLE}.pdf", content).json()["id"])
    if stand(entry) != "read/settled":
        pytest.fail(f"the PDF sample was not read: {entry['reading']}")
    return str(entry["id"])


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_phone_pinch_zooms_the_pdf_without_zooming_the_reader(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path]
) -> None:
    item = read_as_one_pdf(app, standin_pdf_engine)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        page = browser.new_page(viewport=PHONE, is_mobile=True, has_touch=True)
        page.goto(f"{base}/#/items/{item}")
        canvas = page.locator("main .page:not([hidden]) canvas").first
        canvas.wait_for()
        box = canvas.bounding_box()
        assert box is not None
        session = page.context.new_cdp_session(page)
        session.send(
            "Input.synthesizePinchGesture",
            {
                "x": int(box["x"] + box["width"] / 2),
                "y": int(box["y"] + min(box["height"], PHONE["height"] - box["y"]) / 2),
                "scaleFactor": 1.6,
                "gestureSourceType": "touch",
            },
        )
        page.wait_for_function(
            "() => Number(document.querySelector('.pages').style.getPropertyValue('--zoom')) > 1.2"
        )
        assert page.evaluate("() => visualViewport.scale") == 1
        browser.close()


def keeps_every_place(browser: Browser, base: str, essay: str, pdf: str) -> None:
    for size in (WINDOW, PHONE):
        keeps_the_texts_place(browser.new_page(), base, essay, size)
        keeps_the_originals_place(browser.new_page(), base, essay, size)
    shows_a_passage_pointed_at_while_away(browser.new_page(), base, essay)
    keeps_a_pdfs_places(browser.new_page(), base, pdf)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_each_view_comes_back_where_it_was_left(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path]
) -> None:
    essay, pdf = essay_with_a_highlight(app), read_as_one_pdf(app, standin_pdf_engine)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            keeps_every_place(browser, base, essay, pdf)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_each_view_comes_back_where_it_was_left(
    app: App, built: Path, webkit: Browser, standin_pdf_engine: Callable[..., Path]
) -> None:
    essay, pdf = essay_with_a_highlight(app), read_as_one_pdf(app, standin_pdf_engine)
    with listening(app_and_service(built), APP_PORT) as base:
        keeps_every_place(webkit, base, essay, pdf)


def back_and_forth_through_a_shorter_translation(page: Page, base: str, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    source = page.locator('[data-block="32"]')
    translated = page.locator('[data-translation="32"]')
    source.wait_for()
    offset = """(block) => block.getBoundingClientRect().top
      - document.querySelector('.reading-head').getBoundingClientRect().bottom"""
    page.evaluate(SCROLL_READER, reader_top(page) + source.evaluate(offset) - 10)
    left = source.evaluate(offset)
    assert same(left, 10), "the reader did not start at the chosen paragraph"
    opener = page.locator(".reading-head .display-control")
    for mode, block in (("译文", translated), ("原文", source)):
        dialog = open_phone_display(page, page.touchscreen.tap)
        dialog.get_by_role("button", name=mode, exact=True).tap()
        block.wait_for()
        expect(opener).to_have_text(mode)
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(opener).to_be_focused()
        assert abs(block.evaluate(offset) - left) <= 2, f"{mode} moved the chosen paragraph"


@pytest.fixture
def essay_with_a_shorter_translation(app: App) -> str:
    item = kept(app, long_paragraphs(64)).item_id
    app.model.reset(translating(lambda passage: "短一些的译文。"))
    translated_whole(app, item)
    return item


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_phone_keeps_its_place_through_a_shorter_translation(
    built: Path, chrome: Path, essay_with_a_shorter_translation: str
) -> None:
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport=PHONE, is_mobile=True, has_touch=True)
            back_and_forth_through_a_shorter_translation(
                page, base, essay_with_a_shorter_translation
            )
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_phone_keeps_its_place_through_a_shorter_translation(
    built: Path, webkit: Browser, essay_with_a_shorter_translation: str
) -> None:
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport=PHONE, is_mobile=True, has_touch=True)
        back_and_forth_through_a_shorter_translation(page, base, essay_with_a_shorter_translation)
        page.close()


def at(path: str) -> Callable[[str], bool]:
    return lambda url: urlparse(url).path == path


def held(page: Page, path: str) -> None:
    # What the page asks for at the path waits for its answer as long as the page is open.
    page.route(at(path), lambda route: None)


class Items(BaseModel):
    # What the lines are said of: an article read with its kept page, a PDF read, and a PDF being
    # read for the first time.
    essay: str
    pdf: str
    arriving: str


def arriving_pdf(app: App, standin_pdf_engine: Callable[..., Path], gate: Path) -> str:
    # A PDF uploaded while the app's engine waits for the gate: until the test ends, it is being
    # read for the first time and shows its file as it arrived.
    held_until(standin_pdf_engine("trap"), gate)
    entry = arrived_entry(app, app.upload("arriving.pdf", ARRIVING_PDF).json()["id"], ARRIVAL)
    if stand(entry) != "unread/underway":
        pytest.fail(f"the PDF is not being read for the first time: {entry['reading']}")
    return str(entry["id"])


def items_said_of(app: App, standin_pdf_engine: Callable[..., Path], gate: Path) -> Items:
    essay = app.read_page("views-essay", ESSAY_PAGE.encode())
    pdf = read_as_one_pdf(app, standin_pdf_engine)
    # Last, as the engine stays held from then on.
    return Items(essay=essay, pdf=pdf, arriving=arriving_pdf(app, standin_pdf_engine, gate))


def pdf_opening(page: Page, base: str, items: Items) -> Locator:
    held(page, f"/api/items/{items.pdf}/source")
    page.goto(f"{base}/#/items/{items.pdf}")
    return page.locator("main").get_by_text(OPENING)


def pdf_unopened(page: Page, base: str, items: Items) -> Locator:
    page.route(at(f"/api/items/{items.pdf}/source"), lambda route: route.fulfill(status=404))
    page.goto(f"{base}/#/items/{items.pdf}")
    return page.locator("main").get_by_text(UNOPENED)


def arriving_unopened(page: Page, base: str, items: Items) -> Locator:
    # The pages are shown in the reader itself, with no view around them, while the PDF is read
    # for the first time.
    page.route(at(f"/api/items/{items.arriving}/source"), lambda route: route.fulfill(status=404))
    page.goto(f"{base}/#/items/{items.arriving}")
    return page.locator("main").get_by_text(UNOPENED)


def original_pressed(page: Page, base: str, item: str) -> None:
    page.goto(f"{base}/#/items/{item}")
    show(page, ORIGINAL)


def webpage_opening(page: Page, base: str, items: Items) -> Locator:
    # Where the article's blocks stand in its kept page is asked for first.
    held(page, f"/api/items/{items.essay}/page/blocks")
    original_pressed(page, base, items.essay)
    return page.locator("main").get_by_text(OPENING)


def webpage_unopened(page: Page, base: str, items: Items) -> Locator:
    page.route(at(f"/api/items/{items.essay}/page/blocks"), lambda route: route.fulfill(status=500))
    original_pressed(page, base, items.essay)
    return page.locator("main").get_by_text(UNOPENED)


def webpage_framing(page: Page, base: str, items: Items) -> Locator:
    # The kept page itself, which the frame asks for once the blocks have come: from then on the
    # line stands over the frame, which shows nothing yet, in place of the line the view said
    # while the blocks were on their way.
    held(page, f"/api/items/{items.essay}/page")
    original_pressed(page, base, items.essay)
    page.locator("main iframe").wait_for(state="attached")
    return page.locator("main").get_by_text(OPENING)


LINES = {
    "a PDF's, while it opens": pdf_opening,
    "a PDF's, where it cannot be opened": pdf_unopened,
    "a web page's, while it opens": webpage_opening,
    "a web page's, where it cannot be opened": webpage_unopened,
    "a web page's, until the frame shows the page": webpage_framing,
    "a PDF's read for the first time, where it cannot be opened": arriving_unopened,
}


def lines_stand_in_from_the_edges(browser: Browser, base: str, items: Items) -> None:
    measured: dict[str, dict[str, float]] = {}
    for name, line_of in LINES.items():
        page = browser.new_page(viewport=PHONE)
        line = line_of(page, base, items)
        line.wait_for()
        measured[name] = line.evaluate(FROM_THE_EDGES)
        page.close()
    near = {
        name: edges
        for name, edges in measured.items()
        if min(edges["left"], edges["right"]) < edges["pad"]
    }
    assert not near, f"at {PHONE}, lines nearer an edge of the window than the pad: {near}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_each_line_of_the_original_stands_in_from_a_phones_edges(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path], gate: Path
) -> None:
    items = items_said_of(app, standin_pdf_engine, gate)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            lines_stand_in_from_the_edges(browser, base, items)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_each_line_of_the_original_stands_in_from_a_phones_edges(
    app: App, built: Path, webkit: Browser, standin_pdf_engine: Callable[..., Path], gate: Path
) -> None:
    items = items_said_of(app, standin_pdf_engine, gate)
    with listening(app_and_service(built), APP_PORT) as base:
        lines_stand_in_from_the_edges(webkit, base, items)


WORKS = [
    {
        "first": 0,
        "last": 19,
        "title": "Survey",
        "evidence_block": 0,
        "evidence_quote": "Subscribers by region",
    },
    {
        "first": 20,
        "last": 42,
        "title": "Night train",
        "evidence_block": 20,
        "evidence_quote": "The Night Train Comes Back",
    },
]


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_switching_pdf_works_points_to_the_original_page(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path]
) -> None:
    changed(app, {"auto_pdf_works": False})
    item = read_pdf(app, standin_pdf_engine)
    # This reader previously received a single-work decision from the prefix-only classifier.
    document = app.client.get(f"/api/items/{item}/document").json()["id"]
    with app.store.library(LOCAL_OWNER) as library:
        library.connection.execute(
            assessment_table.insert().values(document=document, body='{"works":[]}')
        )
    assessments = 0

    def assess_or_digest(asked: Asked) -> Reply:
        nonlocal assessments
        if any("Identify independently readable" in text for _, text in asked.messages()):
            assessments += 1
            if assessments == 1:
                return Reply(refused=True)
            return Reply(pieces=[json.dumps({"works": WORKS})])
        return digest_reply(asked)

    app.model.reset(assess_or_digest)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport=WINDOW)
            page.goto(f"{base}/#/items/{item}")
            more = page.locator(".reader-more")
            directory = page.get_by_role("button", name="目录 · 2 篇")
            identify = page.get_by_role("menuitem", name="识别 PDF 中的独立篇目")
            page.get_by_role("button", name="概述与要点", exact=False).first.click()
            page.locator(".digest .citation").first.wait_for()
            assert assessments == 0
            expect(directory).to_have_count(0)
            more.click()
            identify.click()
            page.locator('.undo-line[data-state="failed"]').wait_for()
            assert assessments == 1
            more.click()
            identify.click()
            directory.wait_for()
            show(page, TEXT)
            directory.click()
            page.get_by_role("menuitemradio", name="Night train").click()
            scope = page.locator(".digest-scope")
            works_view = page.locator(".digest > section")
            expect(scope).to_have_accessible_name("摘要范围 · Night train")
            expect(page.get_by_role("tab", name=ORIGINAL, exact=True)).to_have_attribute(
                "aria-selected", "true"
            )
            page.locator("main .page:not([hidden])[data-page='2'] .page-box").first.wait_for()
            draft = {
                "sections": [
                    {
                        "title": "Rail",
                        "form": "list",
                        "statements": [
                            {
                                "text": "After the journey",
                                "citations": [
                                    {"block_number": 12, "quote": "The hours in between"}
                                ],
                            }
                        ],
                    }
                ]
            }
            gate = threading.Event()
            app.model.reset(lambda asked: Reply(pieces=[json.dumps(draft)], gate=gate))
            try:
                works_view.get_by_role("button", name="生成本篇摘要").click()
                scope.click()
                page.get_by_role("menuitemradio", name="Survey").click()
                expect(works_view.get_by_role("button", name="生成本篇摘要")).to_be_enabled()
                scope.click()
                page.get_by_role("menuitemradio", name="Night train").click()
                expect(works_view.get_by_role("button", name="处理中…")).to_be_disabled()
            finally:
                gate.set()
            works_view.locator(".citation").click()
            assert len(app.model.asked()) == 1
            page.locator("main .page:not([hidden])[data-page='3'] .page-box").first.wait_for()
            scope.click()
            page.get_by_role("menuitemradio", name="Survey").click()
            works_view.get_by_role("button", name="查看篇目原文").click()
            page.locator("main .page:not([hidden])[data-page='0'] .page-box").first.wait_for()
            scope.click()
            page.get_by_role("menuitemradio", name="整份 PDF").click()
            page.locator(".digest .citation").first.wait_for()
            more.click()
            page.get_by_role("menuitem", name="按整份阅读").click()
            expect(directory).to_have_count(0)
            more.click()
            page.get_by_role("menuitem", name="显示篇目目录").click()
            directory.wait_for()
        finally:
            browser.close()


def delayed_pdf_works(
    app: App,
    built: Path,
    browser: Browser,
    standin_pdf_engine: Callable[..., Path],
    phone: bool,
    return_before_done: bool,
) -> None:
    gate = threading.Event()

    def answer(asked: Asked) -> Reply:
        if any("Identify independently readable" in text for _, text in asked.messages()):
            return Reply(pieces=[json.dumps({"works": WORKS})], gate=gate)
        return digest_reply(asked)

    app.model.reset(answer)
    try:
        item = read_pdf(app, standin_pdf_engine)
        [other] = keep_sources(app.store, LOCAL_OWNER, [("Other", ["Another source."])])
        with listening(app_and_service(built), APP_PORT) as base:
            page = browser.new_page(
                viewport=PHONE if phone else WINDOW, is_mobile=phone, has_touch=phone
            )
            page.set_default_timeout(9000)
            link = f"{base}/#/items/{item}"
            page.goto(link)
            if phone:
                page.locator("aside.side").get_by_role("tab", name="摘要", exact=True).click()
            directory = page.get_by_role("button", name="目录 · 2 篇")
            expect(directory).to_have_count(0)
            page.get_by_role("button", name="概述与要点", exact=False).first.click()
            cite = page.locator(".digest .citation").first
            cite.wait_for()
            if return_before_done:
                page.goto(f"{base}/#/items/{other.item}")
                page.locator(".digest-offers").wait_for()
                page.goto(link)
                cite.wait_for()
            page.wait_for_timeout(SETTLE_MILLISECONDS)
            assert len(app.model.asked()) == 2
            source = page.locator("main .page:not([hidden]) canvas").first
            source.wait_for()
            before = [
                loc.evaluate("el => el.getBoundingClientRect().top") for loc in (source, cite)
            ]
            gate.set()
            directory.wait_for()
            expect(page.locator(".digest-scope")).to_have_accessible_name("摘要范围 · 整份 PDF")
            after = [loc.evaluate("el => el.getBoundingClientRect().top") for loc in (source, cite)]
            assert after == pytest.approx(before, abs=1)
            assert len(app.model.asked()) == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            directory.click()
            page.get_by_role("menuitemradio", name="Night train").click()
            expect(page.get_by_role("button", name="生成本篇摘要")).to_be_enabled()
            opening = page.locator("main .page:not([hidden])[data-page='2'] .page-box").first
            opening.wait_for()
            page.wait_for_timeout(SETTLE_MILLISECONDS)
            offset = opening.evaluate("""el => el.getBoundingClientRect().top -
                document.querySelector('.reading-head').getBoundingClientRect().bottom""")
            assert 0 <= offset < 48, "the title must lead into the page below the reader bar"
            page.locator(".digest-scope").click()
            page.get_by_role("menuitemradio", name="整份 PDF").click()
            expect(cite).to_be_visible()
            assert len(app.model.asked()) == 2
            page.close()
    finally:
        gate.set()


@pytest.mark.chrome
@pytest.mark.enable_socket
@pytest.mark.parametrize("return_before_done", [False, True])
def test_an_open_pdf_picks_up_its_contents_without_moving_the_digest(
    app: App,
    built: Path,
    chrome: Path,
    standin_pdf_engine: Callable[..., Path],
    return_before_done: bool,
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            delayed_pdf_works(app, built, browser, standin_pdf_engine, False, return_before_done)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_a_phones_pdf_contents_leave_the_digest_in_place(
    app: App, built: Path, webkit: Browser, standin_pdf_engine: Callable[..., Path]
) -> None:
    delayed_pdf_works(app, built, webkit, standin_pdf_engine, True, False)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_a_pdfs_page_stands_beside_its_translation_where_both_can_be_read(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path]
) -> None:
    item = read_as_one_pdf(app, standin_pdf_engine)
    app.model.reset(translating())
    translated_whole(app, item)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1920, "height": 1000})
            page.goto(f"{base}/#/items/{item}")
            page.locator("main .page:not([hidden]) canvas").first.wait_for()
            page.get_by_role("button", name="对照", exact=True).first.click()
            pairs = page.locator(".page-pair[data-paired]")
            side = page.locator("aside.side")
            for column, narrowest in NARROWEST_PAIRS.items():
                if side.get_attribute("data-column") != column:
                    page.locator(".side-edge").click()
                expect(side).to_have_attribute("data-column", column)
                page.set_viewport_size({"width": narrowest, "height": 1000})
                expect(pairs).not_to_have_count(0)
                page.set_viewport_size({"width": narrowest - 1, "height": 1000})
                expect(pairs).to_have_count(0)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_a_pdf_page_leaving_view_as_the_translation_moves_beside_it(
    app: App, built: Path, webkit: Browser, standin_pdf_engine: Callable[..., Path]
) -> None:
    item = read_as_one_pdf(app, standin_pdf_engine)
    app.model.reset(translating())
    translated_whole(app, item)
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport=WINDOW, reduced_motion="reduce")
        try:
            # Keep the third page near until the resize that makes room for two pages.
            # Deliver both changes together, then let scrolling bring the page back.
            page.add_init_script("""
                let leave;
                window.IntersectionObserver = class extends IntersectionObserver {
                    constructor(report, options) {
                        super(report, options);
                        this.report = report;
                    }
                    observe(target) {
                        if (!target.matches('.page[data-page="2"]')) return super.observe(target);
                        this.report([{isIntersecting: true}]);
                        leave = () => {
                            this.report([{isIntersecting: false}]);
                            window.resume = () => super.observe(target);
                            leave = undefined;
                        };
                    }
                };
                window.ResizeObserver = class extends ResizeObserver {
                    constructor(report) {
                        super((entries, observer) => {
                            if (entries.some(e => e.target.matches('.pages') &&
                                e.contentRect.width >= 1186)) leave?.();
                            report(entries, observer);
                        });
                    }
                };
            """)
            page.goto(f"{base}/#/items/{item}")
            page.locator("main .page:not([hidden]) canvas").first.wait_for()
            page.get_by_role("button", name="对照", exact=True).first.click()
            third = page.locator('.page[data-page="2"][data-translated]')
            third.locator(".page-translation").wait_for(state="attached")
            page.set_viewport_size({"width": 2200, "height": 900})
            copy = page.locator('.page-pair[data-paired] .page[data-page="2"]:first-child canvas')
            expect(copy).to_have_attribute("width", "0")
            third.scroll_into_view_if_needed()
            page.evaluate("window.resume()")
            expect(copy).to_have_attribute("width", re.compile(r"^[1-9]"))
            third.locator(".page-translation").wait_for(state="attached")
        finally:
            page.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_turning_off_automatic_pdf_identification_leaves_manual_identification(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path]
) -> None:
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport=WINDOW)
            page.goto(f"{base}/#/settings/reading")
            setting = page.get_by_role("radiogroup", name="自动识别 PDF 篇目")
            expect(setting.get_by_role("radio", name="开")).to_have_attribute(
                "aria-checked", "true"
            )
            with page.expect_response(
                lambda r: r.url.endswith("/api/preferences") and r.request.method == "PATCH"
            ):
                setting.get_by_role("radio", name="关").click()
            app.model.reset(lambda _: Reply(pieces=[json.dumps({"works": WORKS})]))
            item = read_pdf(app, standin_pdf_engine)
            page.goto(f"{base}/#/items/{item}")
            page.locator(".digest-offers").wait_for()
            expect(page.locator(".pdf-contents, .digest-scope")).to_have_count(0)
            page.locator(".reader-more").click()
            identify = page.get_by_role("menuitem", name="识别 PDF 中的独立篇目")
            expect(identify).to_be_enabled()
            assert not app.model.asked()
            identify.click()
            page.locator(".pdf-contents").wait_for()
            assert len(app.model.asked()) == 1
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_a_long_phone_directory_keeps_page_numbers_with_wrapped_titles(
    app: App, built: Path, webkit: Browser, standin_pdf_engine: Callable[..., Path]
) -> None:
    changed(app, {"auto_pdf_works": False})
    item = read_pdf(app, standin_pdf_engine)
    blocks = app.client.get(f"/api/items/{item}/document").json()["blocks"]
    works = [
        dict(
            first=n,
            last=n,
            title=f"Contribution {n} about the changing world of railway travel in Europe",
            evidence_block=n,
            evidence_quote=b["text"][:20],
        )
        for n, b in enumerate(blocks)
        if b["text"].strip()
    ]
    app.model.reset(lambda _: Reply(pieces=[json.dumps({"works": works})]))
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport=PHONE, is_mobile=True, has_touch=True)
        try:
            page.goto(f"{base}/#/items/{item}")
            page.locator(".reader-more").click()
            page.get_by_role("menuitem", name="识别 PDF 中的独立篇目").click()
            page.locator(".pdf-contents").click()
            titles = page.locator(".action-group .work-title")
            expect(titles).to_have_count(len(works))
            assert titles.evaluate_all("""items => items.every(t => {
                const text = t.getBoundingClientRect();
                const row = t.parentElement.getBoundingClientRect();
                return text.top >= row.top && text.bottom <= row.bottom;
            })""")
            titles.last.click()
            page.locator("aside.side").get_by_role("tab", name="摘要", exact=True).click()
            expect(page.locator(".digest .work-title bdi")).to_have_text(works[-1]["title"])
        finally:
            page.close()


# These three paragraphs share the left column on page three. The last continues on the right.
MIDDLE = 26
MIDDLE_SOURCE = "operators across the continent closed more than a dozen overnight routes"


@pytest.fixture
def bilingual_pdf(app: App, standin_pdf_engine: Callable[..., Path]) -> str:
    item = read_as_one_pdf(app, standin_pdf_engine)
    app.model.reset(
        translating(
            lambda part: (
                "欧洲各地的铁路公司在十年间停运了十几条夜车线路。"
                "廉价航班让夜车显得过时。谁也想不出什么理由去更换老旧的车厢。"
                "后来这笔账变了。燃料价格上涨。机场日益拥挤。"
                "新一代旅客像计算旅费一样仔细计算起行程的碳排放。"
                if MIDDLE_SOURCE in part.text
                else "夜车回来了。" * max(1, len(part.text) // 24)
            )
        )
    )
    translated_whole(app, item)
    digest = app.client.post(f"/api/items/{item}/digest", json=OVERVIEW)
    assert digest.status_code == 200, digest.text
    return item


def press_pdf_control(page: Page, name: str) -> None:
    # A locator click may scroll the document before pressing a sticky control.
    button = page.locator(".reading-head").get_by_role("button", name=name, exact=True)
    button.wait_for()
    rect = box(button)
    page.mouse.click(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)


def choose_pdf_language(page: Page, mode: str, phone: bool) -> None:
    if phone:
        dialog = open_phone_display(page, page.touchscreen.tap)
        dialog.get_by_role("button", name=mode, exact=True).tap()
        page.touchscreen.tap(30, 80)
        expect(dialog).to_be_hidden()
    else:
        press_pdf_control(page, mode)
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def checks_one_paragraph(page: Page, base: str, item: str, phone: bool) -> None:
    requests: list[str] = []
    page.on("request", lambda r: requests.append(r.url) if r.method == "POST" else None)
    page.goto(f"{base}/#/items/{item}")
    pair = page.locator(".page-pair").nth(2)
    pair.wait_for()
    if phone:
        page.locator("aside.side").get_by_role("tab", name="摘要", exact=True).tap()
        page.locator(".digest .citation").first.tap()
        page.locator('.page[data-page="2"] .page-box').first.wait_for(state="attached")
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert reader_top(page) > 500
        page.evaluate(SCROLL_READER, 0)
        page.wait_for_timeout(SETTLE_MILLISECONDS)
    choose_pdf_language(page, "对照", phone)
    if phone:
        assert reader_top(page) <= SAME, "对照 returned to an old citation"
        page.locator("aside.side").get_by_role("tab", name="摘要", exact=True).tap()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
    pair.evaluate("(pair) => pair.scrollIntoView({block: 'center'})")
    target = pair.locator(f'[data-block-translated="{MIDDLE}"]').first
    target.wait_for()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    before = box(target)
    panel = page.locator("#side-panel-comparison")
    side = page.locator("aside.side")
    expect(target).to_contain_text("铁路公司")
    requests.clear()
    if phone:
        target.tap()
        settled(page, "half")
    else:
        target.click()
    expect(panel).to_be_visible()
    expect(panel).to_contain_text(MIDDLE_SOURCE)
    expect(panel).to_contain_text("铁路公司")
    expect(panel).not_to_contain_text("carriages smelled")
    expect(panel).not_to_contain_text("national railway")
    expect(target).to_have_attribute("data-compared", "")
    for number in (25, 26, 27):
        expect(pair.locator(f'[data-block-translated="{number}"]').first).to_be_visible()
    if phone:
        assert box(target)["y"] + before["height"] <= box(side)["y"] + SAME
        drag(page, box(side.locator(".sheet-grip"))["y"] + 8, 20)
        settled(page, "full")
    else:
        assert box(target) == before

    # One English sentence was translated as three. A press in the middle
    # Chinese sentence must recover the full group in both directions.
    last = panel.locator(".paragraph-text section:last-child > div")
    position = last.evaluate("""element => {
        const text = element.firstChild;
        const at = text.data.indexOf("机场");
        const range = document.createRange();
        range.setStart(text, at);
        range.setEnd(text, at + 1);
        const rect = range.getBoundingClientRect();
        return [rect.x + rect.width / 2, rect.y + rect.height / 2];
    }""")
    page.mouse.click(*position)
    marked = page.evaluate("() => [...CSS.highlights.get('panel-sentence')].map(String)")
    assert len(marked) == 2 and marked[0].startswith("Fuel prices")
    assert marked[1].startswith("燃料价格") and marked[1].endswith("碳排放。")
    panel.get_by_role("button", name="下一段").click()
    expect(panel).to_contain_text("national railway")
    panel.get_by_role("button", name="上一段").click()
    expect(panel).to_contain_text(MIDDLE_SOURCE)
    panel.get_by_role("button", name="原文", exact=True).click()
    source = pair.locator(".page:not([hidden])").first
    expect(target).to_have_count(0)
    line = source.locator(".compared-lines > div").first
    expect(line).to_be_visible()
    if phone:
        drag(page, box(side.locator(".sheet-grip"))["y"] + 8, 840)
        settled(page, "collapsed")
        # WebKit may send a click after a touch hold. That press belongs to
        # the note toolbar and must leave the comparison sheet closed.
        hold_for_note(page, source, line)
        settled(page, "collapsed")
        page.touchscreen.tap(25, 88)
        expect(page.locator(".selection-actions")).to_be_hidden()
        point = box(line)
        page.touchscreen.tap(point["x"] + point["width"] / 2, point["y"] + point["height"] / 2)
        settled(page, "half")
        expect(panel).to_contain_text(MIDDLE_SOURCE)
        panel.get_by_role("button", name="译文", exact=True).tap()
        expect(target).to_be_visible()
        side.get_by_role("tab", name="对照").tap()
        settled(page, "collapsed")
        position = box(pair)
        for mode in ("译文", "原文", "对照"):
            choose_pdf_language(page, mode, True)
            assert same(box(pair)["y"], position["y"]), mode
        assert not requests
        return

    panel.get_by_role("button", name="译文", exact=True).click()
    target.press("Enter")
    expect(panel).to_contain_text(MIDDLE_SOURCE)
    press_pdf_control(page, "专注阅读")
    expect(side).to_be_hidden()
    expect(pair.locator(".page:not([hidden])")).to_have_count(2)
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert box(pair)["y"] < 450 < box(pair)["y"] + box(pair)["height"]
    press_pdf_control(page, "退出专注")
    expect(panel).to_be_visible()
    expect(panel).to_contain_text(MIDDLE_SOURCE)
    side.get_by_role("tab", name="笔记", exact=True).click()
    target.dblclick()
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    expect(panel).to_be_hidden()
    expect(page.locator(".selection-actions")).to_be_visible()
    page.evaluate("getSelection().removeAllRanges()")
    page.set_viewport_size({"width": 2200, "height": 950})
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    pair.evaluate("(pair) => pair.scrollIntoView({block: 'center'})")
    expect(source).to_be_visible()
    target.hover(position={"x": 10, "y": 8})
    expect(line).to_be_visible()
    expect(target).to_have_attribute("data-compared", "")
    expect(pair.locator("[data-compared]")).to_have_count(1)
    lit = source.locator(".compared-sentence > div")
    expect(lit.first).to_be_visible()
    wash = source.locator(".compared-lines > div")
    expect(wash).to_have_count(1)
    assert box(lit.last)["y"] < box(wash)["y"] + box(wash)["height"] / 2
    words = "() => [...(CSS.highlights.get('page-sentence') || [])].map(String).join('')"
    assert "铁路公司" in page.evaluate(words)
    point = box(lit.first)
    page.mouse.move(5, 5)
    expect(line).to_have_count(0)
    page.mouse.move(point["x"] + point["width"] / 2, point["y"] + point["height"] / 2)
    expect(target).to_have_attribute("data-compared", "")
    expect(lit.first).to_be_visible()
    assert "铁路公司" in page.evaluate(words)
    # The preceding paragraph has three sentences and a dozen short lines
    # in the stand-in translation. Moving there clears both sentence overlays.
    uncertain = pair.locator('[data-block-translated="25"]').first
    uncertain.hover(position={"x": 10, "y": 8})
    expect(uncertain).to_have_attribute("data-compared", "")
    expect(wash.first).to_be_visible()
    expect(lit).to_have_count(0)
    assert not page.evaluate(words)
    page.mouse.move(5, 5)
    expect(pair.locator("[data-compared]")).to_have_count(0)
    assert not page.evaluate(words)
    for mode in ("译文", "对照"):
        choose_pdf_language(page, mode, False)
        place = box(pair)
        assert place["y"] < 150 < place["y"] + place["height"]
    assert not requests


def hold_for_note(page: Page, source: Locator, line: Locator) -> None:
    point = box(line)
    x, y = point["x"] + point["width"] / 2, point["y"] + point["height"] / 2
    press = {"pointerType": "touch", "isPrimary": True, "clientX": x, "clientY": y}
    canvas = source.locator("canvas")
    canvas.dispatch_event("pointerdown", press)
    toolbar = page.locator(".selection-actions")
    expect(toolbar.get_by_role("button", name="批注")).to_be_visible()
    canvas.dispatch_event("pointerup", press)
    canvas.dispatch_event("click", press)
    page.wait_for_timeout(350)
    expect(toolbar).to_be_visible()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_pdf_comparison_follows_one_paragraph_in_chrome(
    built: Path, chrome: Path, bilingual_pdf: str
) -> None:
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            checks_one_paragraph(browser.new_page(viewport=WINDOW), base, bilingual_pdf, False)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_pdf_comparison_checks_one_paragraph_without_returning_to_a_citation(
    built: Path, webkit: Browser, bilingual_pdf: str
) -> None:
    with listening(app_and_service(built), APP_PORT) as base:
        phone = webkit.new_page(viewport=PHONE, is_mobile=True, has_touch=True)
        checks_one_paragraph(phone, base, bilingual_pdf, True)


@pytest.mark.webkit
@pytest.mark.enable_socket
@pytest.mark.parametrize(
    "width,height,focus,first",
    [
        (393, 852, False, 20),
        (1366, 768, False, 20),
        (1440, 820, True, 20),
        (1366, 560, False, MIDDLE),
    ],
)
def test_first_next_paragraph_starts_in_view(
    built: Path,
    webkit: Browser,
    bilingual_pdf: str,
    width: int,
    height: int,
    focus: bool,
    first: int,
) -> None:
    phone = width <= 1024
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(
            viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone
        )
        page.goto(f"{base}/#/items/{bilingual_pdf}")
        third = page.locator(".page-pair").nth(2)
        third.wait_for()
        choose_pdf_language(page, "对照", phone)
        if focus:
            press_pdf_control(page, "专注阅读")
            steps = page.locator(".reading-head .paragraph-steps")
        else:
            page.locator("#side-tab-comparison").click()
            steps = page.locator("#side-panel-comparison .paragraph-steps")
            if phone:
                settled(page, "half")
        steps.wait_for()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        # Start at page three without pressing a paragraph. In the short window,
        # scroll past a translation whose printed source is still in view.
        third.evaluate("(pair) => pair.scrollIntoView({block: 'center'})")
        target = third.locator(f'[data-block-translated="{first}"]').first
        target.wait_for()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        head = box(page.locator(".reading-head"))
        start = box(third)["y"]
        if first == MIDDLE:
            area = box(target)
            start = area["y"] + area["height"] / 2
        page.evaluate(SCROLL_READER, reader_top(page) + start - head["y"] - head["height"])
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        top = box(third)["y"]
        steps.get_by_role("button", name="下一段").click()
        expect(target).to_have_attribute("data-compared", "")
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        assert same(box(third)["y"], top)
        steps.get_by_role("button", name="下一段").click()
        expect(third.locator(f'[data-block-translated="{first + 1}"]').first).to_have_attribute(
            "data-compared", ""
        )
        steps.get_by_role("button", name="上一段").click()
        expect(target).to_have_attribute("data-compared", "")


@pytest.mark.webkit
@pytest.mark.enable_socket
@pytest.mark.parametrize("width,height", [(320, 568), (480, 320), (852, 393)])
def test_short_phone_sheet_keeps_a_line_of_each_language(
    built: Path, webkit: Browser, bilingual_pdf: str, width: int, height: int
) -> None:
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(
            viewport={"width": width, "height": height}, is_mobile=True, has_touch=True
        )
        page.goto(f"{base}/#/items/{bilingual_pdf}")
        third = page.locator(".page-pair").nth(2)
        third.wait_for()
        dialog = open_phone_display(page, page.touchscreen.tap)
        dialog.get_by_role("button", name="对照", exact=True).tap()
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        third.evaluate("(pair) => pair.scrollIntoView({block: 'center'})")
        target = third.locator(f'[data-block-translated="{MIDDLE}"]').first
        target.wait_for()
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        target.tap()
        settled(page, "half")
        words = page.locator("#side-panel-comparison .paragraph-text section > div")
        expect(words).to_have_count(2)
        for text in words.all():
            assert text.evaluate(
                "e => e.clientHeight >= parseFloat(getComputedStyle(e).lineHeight)"
            )
            assert box(text)["y"] + box(text)["height"] <= height


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_pairing_pdf_pages_after_a_resize_redraws_released_pages(
    built: Path, webkit: Browser, bilingual_pdf: str
) -> None:
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport={"width": 1600, "height": 900})
        page.goto(f"{base}/#/items/{bilingual_pdf}")
        pairs = page.locator(".page-pair")
        third = pairs.nth(2)
        third.wait_for()
        choose_pdf_language(page, "对照", False)
        third.evaluate("(pair) => pair.scrollIntoView({block: 'center'})")
        page.wait_for_timeout(SETTLE_MILLISECONDS)
        # The first page goes out of drawing range as the reader starts showing pairs.
        for width in (1366, 2200):
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(SETTLE_MILLISECONDS)
        expect(pairs).to_have_count(4)
        for pair in (third, pairs.first):
            pair.evaluate("(pair) => pair.scrollIntoView({block: 'center'})")
            expect(pair.locator(".page:not([hidden])")).to_have_count(2)
            pair.locator(".area[data-block-translated]").first.wait_for()
            # A visible empty canvas would also leave this page unreadable.
            page.wait_for_function(
                """pair => {
                const [copy, page] = pair.querySelectorAll('.page > canvas');
                const { width, height } = copy;
                if (!width || !height || width !== page.width || height !== page.height) {
                    return false;
                }
                const pixels = copy.getContext('2d').getImageData(0, 0, width, height).data;
                return pixels.some((value, i) => i % 4 === 3 && value !== 0 && pixels[i-1] < 200);
            }""",
                arg=pair.element_handle(),
            )


@pytest.mark.webkit
@pytest.mark.enable_socket
@pytest.mark.parametrize(("width", "language"), [(1600, "en"), (320, "en"), (320, "zh")])
def test_pdf_comparison_leaves_room_for_both_digest_controls(
    app: App,
    standin_pdf_engine: Callable[..., Path],
    built: Path,
    webkit: Browser,
    width: int,
    language: str,
) -> None:
    changed(app, {"interface_language": language, "auto_pdf_works": False})
    item = read_pdf(app, standin_pdf_engine)
    document = app.client.get(f"/api/items/{item}/document").json()["id"]
    app.model.reset(lambda _: Reply(pieces=[json.dumps({"works": WORKS})]))
    app.client.post(f"/api/documents/{document}/collection").raise_for_status()
    app.model.reset(translating())
    translated_whole(app, item)
    phone = width <= 1024
    mode = "Both" if language == "en" else "对照"
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(
            viewport={"width": width, "height": 568 if phone else 900},
            has_touch=phone,
            is_mobile=phone,
            reduced_motion="reduce",
        )
        try:
            page.goto(f"{base}/#/items/{item}")
            page.locator(".pdf-contents").wait_for()
            if phone:
                page.locator(".reading-head .display-control").tap()
                dialog = page.get_by_role("dialog")
                dialog.get_by_role("button", name=mode, exact=True).tap()
                page.keyboard.press("Escape")
                expect(dialog).to_be_hidden()
                page.locator("#side-tab-digest").tap()
                settled(page, "half")
            else:
                choose_pdf_language(page, mode, False)
            page.locator("#side-tab-comparison").wait_for()
            page.locator(".pdf-contents").click()
            page.get_by_role("menuitemradio", name="Night train").click()
            expect(page.locator(".digest-scope")).to_have_accessible_name(re.compile("Night train"))
            # The folded column's edge can cover a button that still reports as visible.
            model = page.locator(".side-head .model-choice")
            expect(model).to_be_visible()
            assert model.locator("span").evaluate("el => el.clientWidth") >= 24, (
                "the four tabs and the digest scope squeezed out the model's name"
            )
            model.click(timeout=3000)
            expect(model).to_have_attribute("aria-expanded", "true")
            page.keyboard.press("Escape")
            page.locator(".digest-scope").click()
            expect(page.get_by_role("menuitemradio", name="Survey")).to_be_visible()
        finally:
            page.close()
