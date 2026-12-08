import gzip
import json
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import get_args

import pikepdf
import pytest
from pikepdf import Name
from playwright.sync_api import Browser, Page, sync_playwright
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from infonium.mineru import (
    BACKEND_KEY,
    READ_AS_PICTURES_KEY,
    VERSION_KEY,
    EngineVersion,
    HybridBackend,
    RegionType,
    SpanType,
)
from tests.built_app import app_and_service, built_into, listening
from tests.pdf_engine_standin import DRAWN
from tests.service import App, stand

# A PDF's pages in a browser (docs/reference.md, "How it works"): the app, built as it is served,
# against the service with its stand-ins. pdf.js fetches files of its own as a PDF needs them, and
# the app serves them under /pdfjs/. A PDF whose words are set in a font it does not hold, under a
# character map it names and does not hold either, as Chinese often is, has its words drawn on its
# page in 原件: pdf.js fetches the map from the app, and every file it asks for there is served.
APP_PORT = 9861
RENDERER_FILES = "/pdfjs/"
CHARACTER_MAP = "/pdfjs/cmaps/UniGB-UCS2-H.bcmap"
# The page is US Letter, in points. The engine's boxes are measured from the page's top left
# corner, a PDF's from its bottom left.
LETTER = (612.0, 792.0)
FONT = "F1"
# The words, in STSong-Light, a font of the Adobe-GB1 characters that a PDF may name without
# holding it, for the reader of PDFs to bring one of its own; each character is given by its code
# in UCS-2, as the map UniGB-UCS2-H reads it.
WORDS = "中文字体"
SIZE = 48
BASELINE = 680.0
LEFT = 72.0
ASCENT = 0.88
DESCENT = 0.12
# Where the words stand, from the font's ascent to its descent, each character as wide as the
# size; and a rule drawn after them, whose ink says that the page has been drawn past the words.
WORDS_BOX = (
    LEFT,
    LETTER[1] - BASELINE - ASCENT * SIZE,
    LEFT + len(WORDS) * SIZE,
    LETTER[1] - BASELINE + DESCENT * SIZE,
)
RULE_BOX = (LEFT, 224.0, 540.0, 232.0)
PAGE_CONTENT = (
    f"BT /{FONT} {SIZE} Tf {LEFT:g} {BASELINE:g} Td <{WORDS.encode('utf-16-be').hex()}> Tj ET "
    f"0 g {RULE_BOX[0]:g} {LETTER[1] - RULE_BOX[3]:g} {RULE_BOX[2] - RULE_BOX[0]:g} "
    f"{RULE_BOX[3] - RULE_BOX[1]:g} re f"
)
# A part of a box is ink where its pixels are drawn darker than the middle grey, and the words
# hold at least this part of theirs: their strokes, drawn by a font of the system, cover about a
# sixth of it.
LEAST_INK = 0.05
RULE_INKED = 0.5
DRAWN_MILLISECONDS = 30_000
# The part of a box of the first page's drawing that is ink, from its corners in points from the
# page's top left corner. A canvas is transparent until it is drawn on, and pdf.js lays white
# paper under all it draws, so nothing transparent is ink.
INK = """([left, top, right, bottom, width, height]) => {
  const canvas = document.querySelector("main .page[data-page='0']:not([hidden]) > canvas");
  if (canvas === null || canvas.width === 0) {
    return 0;
  }
  const across = canvas.width / width;
  const down = canvas.height / height;
  const x = Math.round(left * across);
  const y = Math.round(top * down);
  const w = Math.round((right - left) * across);
  const h = Math.round((bottom - top) * down);
  const pixels = canvas.getContext("2d").getImageData(x, y, w, h).data;
  let ink = 0;
  for (let at = 0; at < pixels.length; at += 4) {
    if (pixels[at + 3] === 255 && pixels[at] + pixels[at + 1] + pixels[at + 2] < 384) {
      ink += 1;
    }
  }
  return ink / (w * h);
}"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def chinese_pdf(file: Path) -> bytes:
    # A page of Chinese words in a font the file names and does not hold, under a character map
    # it names and does not hold either, and a rule under them.
    with pikepdf.new() as document:
        descriptor = pikepdf.Dictionary(
            Type=Name.FontDescriptor,
            FontName=Name("/STSong-Light"),
            Flags=6,
            FontBBox=[-25, -254, 1000, 880],
            ItalicAngle=0,
            Ascent=round(ASCENT * 1000),
            Descent=-round(DESCENT * 1000),
            CapHeight=880,
            StemV=93,
        )
        characters = pikepdf.Dictionary(
            Type=Name.Font,
            Subtype=Name.CIDFontType0,
            BaseFont=Name("/STSong-Light"),
            CIDSystemInfo=pikepdf.Dictionary(
                Registry=pikepdf.String("Adobe"), Ordering=pikepdf.String("GB1"), Supplement=2
            ),
            FontDescriptor=document.make_indirect(descriptor),
            DW=1000,
        )
        font = pikepdf.Dictionary(
            Type=Name.Font,
            Subtype=Name.Type0,
            BaseFont=Name("/STSong-Light"),
            Encoding=Name("/UniGB-UCS2-H"),
            DescendantFonts=[document.make_indirect(characters)],
        )
        page = pikepdf.Dictionary(
            Type=Name.Page,
            MediaBox=[0, 0, *LETTER],
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary({f"/{FONT}": document.make_indirect(font)})
            ),
            Contents=pikepdf.Stream(document, PAGE_CONTENT.encode()),
        )
        document.pages.append(pikepdf.Page(page))
        document.save(file)
    return file.read_bytes()


def read_chinese_pdf(app: App, standin_pdf_engine: Callable[..., Path], folder: Path) -> str:
    # The PDF uploaded and read, the engine finding the words where they stand.
    [hybrid] = get_args(HybridBackend)
    [version] = get_args(EngineVersion)
    line = {"bbox": list(WORDS_BOX), "spans": [{"type": SpanType.TEXT, "content": WORDS}]}
    region = {"type": RegionType.TEXT, "bbox": list(WORDS_BOX), "lines": [line], "index": 0}
    page = {
        "page_idx": 0,
        "page_size": list(LETTER),
        "preproc_blocks": [region],
        "para_blocks": [],
        "discarded_blocks": [],
    }
    results = {BACKEND_KEY: hybrid, VERSION_KEY: version, READ_AS_PICTURES_KEY: False}
    stored = folder / "chinese.json.gz"
    stored.write_bytes(
        gzip.compress(json.dumps({"middle": {**results, "pdf_info": [page]}}).encode())
    )
    standin_pdf_engine("trap").write_text(standin_pdf_engine(DRAWN, stored).read_text())
    uploaded = app.upload("chinese.pdf", chinese_pdf(folder / "chinese.pdf")).json()
    entry = app.settled(uploaded["id"])
    if stand(entry) != "read/settled":
        pytest.fail(f"the PDF the test drew was not read: {entry['reading']}")
    return str(entry["id"])


def answers_heard(served: ASGIApp, answers: list[tuple[str, int]]) -> ASGIApp:
    # The app and the service as they are served, with the status of each answer noted by its
    # path, whoever asked: pdf.js asks for its files from its worker. The app's files refuse a
    # path they do not hold by raising its status, which is noted too.
    async def hearing(scope: Scope, receive: Receive, send: Send) -> None:
        async def answering(message: Message) -> None:
            if message["type"] == "http.response.start":
                answers.append((scope["path"], message["status"]))
            await send(message)

        try:
            await served(scope, receive, answering if scope["type"] == "http" else send)
        except HTTPException as refused:
            answers.append((scope["path"], refused.status_code))
            raise

    return hearing


def draws_the_words(page: Page, base: str, item: str, answers: list[tuple[str, int]]) -> None:
    page.goto(f"{base}/#/items/{item}")
    page.wait_for_function(
        f"(box) => ({INK})(box) > {RULE_INKED}",
        arg=[*RULE_BOX, *LETTER],
        timeout=DRAWN_MILLISECONDS,
    )
    ink = page.evaluate(INK, [*WORDS_BOX, *LETTER])
    files = [(path, status) for path, status in answers if path.startswith(RENDERER_FILES)]
    assert ink >= LEAST_INK, (
        f"the Chinese words are not drawn on the page ({ink:.1%} of their box is ink); pdf.js's "
        f"files were asked for as {files}, and refused were "
        f"{[(path, status) for path, status in answers if status >= HTTPStatus.BAD_REQUEST]}"
    )
    assert CHARACTER_MAP in [path for path, _ in files], f"the map was not fetched: {files}"
    assert all(status == HTTPStatus.OK for _, status in files), (
        f"a file of pdf.js was not served: {files}"
    )


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_pdfs_words_under_a_character_map_it_does_not_hold_are_drawn(
    app: App, built: Path, chrome: Path, standin_pdf_engine: Callable[..., Path], tmp_path: Path
) -> None:
    item = read_chinese_pdf(app, standin_pdf_engine, tmp_path)
    answers: list[tuple[str, int]] = []
    served = answers_heard(app_and_service(built), answers)
    with listening(served, APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            draws_the_words(browser.new_page(), base, item, answers)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_pdfs_words_under_a_character_map_it_does_not_hold_are_drawn(
    app: App,
    built: Path,
    webkit: Browser,
    standin_pdf_engine: Callable[..., Path],
    tmp_path: Path,
) -> None:
    item = read_chinese_pdf(app, standin_pdf_engine, tmp_path)
    answers: list[tuple[str, int]] = []
    with listening(answers_heard(app_and_service(built), answers), APP_PORT) as base:
        draws_the_words(webkit.new_page(), base, item, answers)
