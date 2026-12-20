import contextlib
import gzip
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from http import HTTPStatus
from pathlib import Path, PurePosixPath
from tempfile import TemporaryFile
from typing import IO, get_args

import httpx
import pikepdf
import pytest
from pikepdf import Name
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import Browser, Page, Route, sync_playwright
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from infonium import api
from infonium.mineru import (
    BACKEND_KEY,
    READ_AS_PICTURES_KEY,
    VERSION_KEY,
    EngineVersion,
    HybridBackend,
    RegionType,
    SpanType,
)
from tests.built_app import LOOPBACK, WEB, app_and_service, built_into, listening
from tests.pdf_engine_standin import DRAWN
from tests.service import App, stand
from tests.translation_standin import translating

# pdf.js's own files and a PDF's pages (docs/reference.md, "How it works"). pdf.js fetches files
# of its own as a PDF needs them, from the four folders of its package that the reader names to
# it, and the app serves them under /pdfjs/: a build holds each folder as the package holds it,
# and Vite's dev server serves from the package each of their files that pdf.js fetches, and
# nothing else of it. In a browser, the app built as it is served, against the service with its
# stand-ins: a PDF whose words are set in a font it does not hold, under a character map it names
# and does not hold either, as Chinese often is, has its words drawn on its page in 原件, as
# pdf.js fetches the map from the app and every file it asks for there is served.
APP_PORT = 9861
RENDERER_FILES = "/pdfjs/"
CHARACTER_MAP = "/pdfjs/cmaps/UniGB-UCS2-H.bcmap"
# The folders of pdf.js's package that the reader names to pdf.js (pages.tsx: cMapUrl,
# standardFontDataUrl, wasmUrl and iccUrl), the package as the app has it installed, and files of
# the package outside those folders.
RENDERER_FOLDERS = ("cmaps", "standard_fonts", "wasm", "iccs")
INSTALLED_RENDERER = WEB / "node_modules" / "pdfjs-dist"
OUTSIDE_THE_FOLDERS = ("package.json", "README.md")
# What pdf.js fetches from those folders: as data, its character maps, fonts, WebAssembly and
# colour profile, which the dev server serves as the package holds them; as modules, the
# JavaScript that stands in for the WebAssembly where that cannot run, which it serves rewritten,
# as it serves every module. The folders' license texts are never fetched; the dev server takes a
# path without a suffix for a module's.
FETCHED_AS_DATA = (".bcmap", ".pfb", ".ttf", ".wasm", ".icc")
FETCHED_AS_MODULES = (".js",)
NEVER_FETCHED = "LICENSE"
MODULE_TYPE = "text/javascript"
# Vite's dev server, on a port of the loopback that nothing held as it was chosen, so that a run
# never meets another program on it, and told a port to ask the service on, which nothing here
# asks.
DEV_API_PORT = 9864
DEV_START_SECONDS = 30.0
DEV_STOP_SECONDS = 10.0
POLL_SECONDS = 0.05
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
        f"(box) => ({INK})(box) > {RULE_INKED} || document.querySelector('main .status.failed')",
        arg=[*RULE_BOX, *LETTER],
        timeout=DRAWN_MILLISECONDS,
    )
    errors = page.locator("main .status.failed").all_inner_texts()
    assert not errors, errors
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
@pytest.mark.parametrize("without_to_hex", [False, True], ids=["browser", "without-to-hex"])
def test_in_chrome_a_pdfs_words_under_a_character_map_it_does_not_hold_are_drawn(
    app: App,
    built: Path,
    chrome: Path,
    standin_pdf_engine: Callable[..., Path],
    tmp_path: Path,
    without_to_hex: bool,
) -> None:
    item = read_chinese_pdf(app, standin_pdf_engine, tmp_path)
    answers: list[tuple[str, int]] = []
    served = answers_heard(app_and_service(built), answers)
    with listening(served, APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page()
            worker = "**/pdf.worker*.mjs"
            if without_to_hex:
                # Chrome 139 lacks toHex. The worker reads the file's fingerprint in its own
                # global scope, where the page's initialisation script has no effect.
                remove = "delete Uint8Array.prototype.toHex;\n"

                def older_worker(route: Route) -> None:
                    response = route.fetch()
                    route.fulfill(response=response, body=remove + response.text())

                page.add_init_script(remove)
                page.route(worker, older_worker)
            with page.expect_request(worker):
                draws_the_words(page, base, item, answers)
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


def files_in(folder: Path) -> dict[str, bytes]:
    # Each file under a folder, by its path from there, and what it holds.
    return {
        file.relative_to(folder).as_posix(): file.read_bytes()
        for file in folder.rglob("*")
        if file.is_file()
    }


def package_folder(folder: str) -> dict[str, bytes]:
    files = files_in(INSTALLED_RENDERER / folder)
    assert files, f"pdf.js's package holds nothing in {folder}, which the reader names to it"
    return files


def test_a_build_holds_each_folder_of_pdfjs_that_the_reader_names_as_the_package_does(
    built: Path,
) -> None:
    unlike: dict[str, str] = {}
    for folder in RENDERER_FOLDERS:
        package = package_folder(folder)
        copy = built / "pdfjs" / folder
        if not copy.is_dir():
            unlike[folder] = "missing"
            continue
        held = files_in(copy)
        lacking = sorted(package.keys() - held.keys())
        besides = sorted(held.keys() - package.keys())
        changed = sorted(
            name for name in package.keys() & held.keys() if held[name] != package[name]
        )
        if lacking or besides or changed:
            unlike[folder] = f"lacking {lacking}, besides {besides}, changed {changed}"
    assert not unlike, f"the build's pdfjs/ is not as pdf.js's package holds it: {unlike}"


def unheld_port() -> int:
    # A port of the loopback that nothing holds as it is asked.
    with socket.socket() as probe:
        probe.bind((LOOPBACK, 0))
        port: int = probe.getsockname()[1]
    return port


def until_listening(server: subprocess.Popen[bytes], said: IO[bytes], port: int) -> None:
    deadline = time.monotonic() + DEV_START_SECONDS
    while True:
        with contextlib.suppress(OSError), socket.create_connection((LOOPBACK, port)):
            return
        if server.poll() is not None or time.monotonic() > deadline:
            said.seek(0)
            pytest.fail(
                f"vite's dev server did not start on port {port}:\n{said.read().decode()}",
                pytrace=False,
            )
        time.sleep(POLL_SECONDS)


def stop(server: subprocess.Popen[bytes]) -> None:
    # The server and every process it started, which share its session, are ended.
    os.killpg(server.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        server.wait(timeout=DEV_STOP_SECONDS)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(server.pid, signal.SIGKILL)
    server.wait()


@pytest.fixture(scope="module")
def dev_server() -> Iterator[str]:
    # Vite's dev server, as `make ui` starts it, on a port of the loopback.
    node = shutil.which("node")
    vite = WEB / "node_modules" / "vite" / "bin" / "vite.js"
    if node is None or not vite.exists():
        pytest.skip("node or the app's own packages not found: run make install")
    port = unheld_port()
    with TemporaryFile() as said:
        server = subprocess.Popen(
            [node, str(vite), "--host", LOOPBACK, "--port", str(port), "--strictPort"],
            cwd=WEB,
            env={**os.environ, "API_PORT": str(DEV_API_PORT)},
            stdout=said,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            until_listening(server, said, port)
            yield f"http://{LOOPBACK}:{port}"
        finally:
            stop(server)


@pytest.mark.enable_socket
def test_the_dev_server_serves_each_folder_of_pdfjs_that_the_reader_names_and_no_more(
    dev_server: str,
) -> None:
    unserved: list[tuple[str, int, str | None]] = []
    unknown: list[str] = []
    with httpx.Client(base_url=dev_server, trust_env=False) as client:
        for folder in RENDERER_FOLDERS:
            fetched = 0
            for name, content in package_folder(folder).items():
                path = f"{RENDERER_FILES}{folder}/{name}"
                if PurePosixPath(name).name.startswith(NEVER_FETCHED):
                    continue
                if not name.endswith(FETCHED_AS_DATA + FETCHED_AS_MODULES):
                    unknown.append(path)
                    continue
                fetched += 1
                answer = client.get(path)
                kind = answer.headers.get("content-type")
                served = (
                    answer.content == content
                    if name.endswith(FETCHED_AS_DATA)
                    else kind is not None and kind.startswith(MODULE_TYPE)
                )
                if answer.status_code != HTTPStatus.OK or not served:
                    unserved.append((path, answer.status_code, kind))
            assert fetched, f"nothing in pdf.js's {folder} is of a kind pdf.js fetches"
        served_besides = [
            name
            for name in OUTSIDE_THE_FOLDERS
            if client.get(f"{RENDERER_FILES}{name}").content
            == (INSTALLED_RENDERER / name).read_bytes()
        ]
    assert not unknown, (
        f"files of a kind the test does not know are in pdf.js's folders, to be told how pdf.js "
        f"fetches them: {unknown}"
    )
    assert not unserved, (
        f"{len(unserved)} files of pdf.js's folders are not served under {RENDERER_FILES} as the "
        f"package holds them, among them {unserved[:4]}"
    )
    assert not served_besides, (
        f"files of pdf.js's package outside its folders are served under {RENDERER_FILES}: "
        f"{served_besides}"
    )


@pytest.fixture
def raster_figure_pdf(standin_pdf_engine: Callable[..., Path], tmp_path: Path) -> Path:
    # The uploaded page has only pixels. The layout engine identifies the figure, then
    # Tesseract reads the label from the crop saved by the production extractor.
    picture = Image.new("RGB", (500, 220), "white")
    ImageDraw.Draw(picture).text(
        (60, 70), "North Harbour", font=ImageFont.load_default(size=36), fill="black"
    )
    file = tmp_path / "harbour.pdf"
    Image.new("RGB", (500, 700), "white").save(
        file, resolution=72, save_all=True, append_images=[picture]
    )
    box = [0, 0, 500, 220]
    figure = {"type": "image", "bbox": box, "blocks": [{"type": "image_body", "bbox": box}]}
    page_result = {
        "page_idx": 1,
        "page_size": [500, 220],
        "preproc_blocks": [figure],
        "para_blocks": [],
        "discarded_blocks": [],
    }
    [version] = get_args(EngineVersion)
    [hybrid] = get_args(HybridBackend)
    middle = {
        BACKEND_KEY: hybrid,
        VERSION_KEY: version,
        READ_AS_PICTURES_KEY: False,
        "pdf_info": [
            {**page_result, "page_idx": 0, "page_size": [500, 700], "preproc_blocks": []},
            page_result,
        ],
    }
    stored = tmp_path / "harbour.json.gz"
    stored.write_bytes(gzip.compress(json.dumps({"middle": middle}).encode()))
    standin_pdf_engine("trap").write_text(standin_pdf_engine(DRAWN, stored).read_text())
    return file


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_a_raster_figure_label_is_translated_in_its_own_box(
    app: App, built: Path, chrome: Path, raster_figure_pdf: Path
) -> None:
    if shutil.which("tesseract") is None:
        pytest.skip("Tesseract with English trained data is required")
    file = raster_figure_pdf
    api.intake().engines.figure_languages = "eng"
    app.model.reset(translating(lambda passage: "北港"))
    item = app.upload(file.name, file.read_bytes()).json()["id"]
    entry = app.settled(item)
    assert stand(entry) == "read/settled", entry["reading"]
    blocks = app.client.get(f"/api/items/{item}/document").json()["blocks"]
    assert [block["text"] for block in blocks] == ["", "North Harbour"]
    [place] = blocks[1]["places"]
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page()
            page.goto(f"{base}/#/items/{item}")
            page.locator(".setting-switch button").filter(
                has_text=re.compile("^(译文|Translation)$")
            ).click()
            translated = page.locator(".page-translation .flow").filter(has_text="北港")
            translated.wait_for(state="visible")
            actual = translated.evaluate("""flow => {
                const box = flow.getBoundingClientRect();
                const page = flow.parentElement.getBoundingClientRect();
                return [(box.left-page.left)/page.width, (box.top-page.top)/page.height,
                    box.width/page.width, box.height/page.height];
            }""")
            assert actual == pytest.approx(
                [place[key] for key in ("left", "top", "width", "height")], abs=0.01
            )
        finally:
            browser.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_a_picture_without_words_leads_back_to_its_original_page(
    app: App, built: Path, chrome: Path, raster_figure_pdf: Path
) -> None:
    api.intake().engines.figure_languages = ""
    original = raster_figure_pdf.read_bytes()
    item = app.upload("harbour.pdf", original).json()["id"]
    assert stand(app.settled(item)) == "read/settled"
    assert app.client.get(f"/api/items/{item}/source").content == original
    document = app.client.get(f"/api/items/{item}/document").json()
    [figure] = document["blocks"]
    assert figure["text"] == "" and figure["places"][0]["page"] == 1
    crop = app.client.get(f"/api/documents/{document['id']}/pictures/{figure['picture']['name']}")
    assert crop.status_code == 200 and crop.headers["content-type"] == "image/webp"

    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 680})
            page.goto(f"{base}/#/items/{item}")
            page.get_by_role("tab", name=re.compile("^(文本|Text)$")).click()
            image = page.locator("main figure img:visible")
            image.wait_for()
            assert image.evaluate("img => img.decode().then(() => img.naturalWidth)") > 0
            page.locator(".setting-switch button").filter(
                has_text=re.compile("^(译文|Translation)$")
            ).click()
            assert image.is_visible()
            jump = page.get_by_role("button", name=re.compile("原件第 2 页|page 2 of the original"))
            jump.click()
            original_tab = page.get_by_role("tab", name=re.compile("^(原件|Original)$"))
            assert original_tab.get_attribute("aria-selected") == "true"
            box = page.locator(".page:visible").nth(1).locator(".page-box")
            box.wait_for()
            assert box.evaluate("""box => {
                const r = box.getBoundingClientRect();
                return r.top < innerHeight && r.bottom > 0;
            }""")
            assert not app.model.requests()
        finally:
            browser.close()
