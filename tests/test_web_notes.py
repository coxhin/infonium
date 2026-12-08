import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Page, Request, ViewportSize, sync_playwright
from starlette.types import ASGIApp

from infonium import api
from infonium.library import LOCAL_OWNER
from tests.notebook import passage
from tests.service import App, keep_sources
from tests.test_notes import note_draft, note_of, notes, written
from tests.test_web_spaces import WEB, app_and_service

# The notes space in a browser (docs/reference.md, "The notes space"): the app, built as it is
# served, against the service with its stand-ins, in Chrome at 1600 pixels. What is typed in the
# notes space just before jump ② is in the column beside the reader and in the service, with one
# editor of the note in the page; and a note that 记到笔记 makes beside the reader is listed by the
# notes space at once, with its counts, though the list of notes is not read again.
LOOPBACK = "127.0.0.1"
APP_PORT = 9057
START_SECONDS = 10.0
POLL_SECONDS = 0.01
WINDOW = ViewportSize(width=1600, height=1000)
# How long the service may take to keep what the page hands it: the editor's 800 ms after the
# last key, and the way there.
KEPT_SECONDS = 5.0
BLOCKS = [
    "The ferry left at a quarter past nine, and the harbour master wrote it down.",
    "Gulls followed the wake as far as the lighthouse.",
]
TYPED = "typed just before the jump"
LIST_OF_NOTES = f"GET {api.API_PREFIX}/notes"
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES = range(2)
# The notes space's scopes whose counts a note citing an item in no folder, changed now, adds to.
COUNTED = ("全部笔记", "最近", "未分类")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # The app as `vite build` makes it, by the bundler the app is built with.
    node = shutil.which("node")
    vite = WEB / "node_modules" / "vite" / "bin" / "vite.js"
    if node is None or not vite.exists():
        pytest.skip("node or the app's own packages not found: run make install")
    folder = tmp_path_factory.mktemp("built")
    subprocess.run(
        [node, str(vite), "build", "--outDir", str(folder), "--emptyOutDir", "--logLevel", "warn"],
        cwd=WEB,
        env={**os.environ, "API_PORT": str(APP_PORT)},
        check=True,
        capture_output=True,
    )
    return folder


@contextmanager
def listening(served: ASGIApp) -> Iterator[str]:
    # Served by uvicorn in this process on the loopback, beside the test's client of the same
    # service, which started it.
    config = uvicorn.Config(
        served, host=LOOPBACK, port=APP_PORT, lifespan="off", log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + START_SECONDS
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"uvicorn did not start on port {APP_PORT}")
        time.sleep(POLL_SECONDS)
    try:
        yield f"http://{LOOPBACK}:{APP_PORT}"
    finally:
        server.should_exit = True
        thread.join()


def within(seconds: float, held: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + seconds
    while not held():
        if time.monotonic() > deadline:
            return False
        time.sleep(POLL_SECONDS * 10)
    return True


def scope_counts(page: Page) -> dict[str, int]:
    # How many notes each scope of the sidebar says it holds; a scope that holds none says nothing.
    return {
        scope.locator(".notes-scope-name").inner_text(): int(
            (scope.locator("small").all_inner_texts() or ["0"])[0]
        )
        for scope in page.locator(".notes-scope").all()
    }


def hands_over_what_was_typed(page: Page, base: str, app: App, note: str, item: str) -> None:
    page.goto(f"{base}/#/notes/{note}")
    page.locator(".notes-middle .note-text > p").first.click()
    page.keyboard.press("End")
    page.keyboard.type(f" {TYPED}")
    # 打开 ↗ pressed while the keyboard stays in the text, so that what was typed goes over with
    # the note as the address changes, not as the text loses the keyboard to the press.
    page.locator(".notes-beside .cited-open").first.dispatch_event("click")
    page.wait_for_function("(link) => location.hash.startsWith(link)", arg=f"#/items/{item}")
    beside = page.locator("#side-panel-notes .note-text")
    beside.wait_for()
    assert TYPED in beside.inner_text(), (
        "what was typed in the notes space just before jump ② is not in the column beside the "
        "reader"
    )
    assert page.locator(".note-text").count() == 1, "the page holds two editors of the note"
    assert within(KEPT_SECONDS, lambda: note_of(app, note)["markdown"].count(TYPED) == 1), (
        "the service does not keep what was typed just before jump ②, once"
    )


def lists_a_note_made_beside_the_reader(page: Page, base: str, app: App, item: str) -> None:
    lists: list[str] = []

    def heard(request: Request) -> None:
        if request.method == "GET" and request.url.endswith(f"{api.API_PREFIX}/notes"):
            lists.append(LIST_OF_NOTES)

    page.on("request", heard)
    page.goto(f"{base}/#/notes")
    page.locator(".notes-row").first.wait_for()
    counts = scope_counts(page)
    rows = page.locator(".notes-list .notes-row").count()
    known = {entry["id"] for entry in notes(app)}
    page.locator(".space-switch a").nth(READ).click()
    page.evaluate("(link) => { location.hash = link; }", f"#/items/{item}")
    page.locator("#side-tab-notes").click()
    page.locator("#side-panel-notes .noted-into").wait_for()
    read = len(lists)
    page.locator("#side-panel-notes").get_by_role("button", name="记到笔记").first.click()
    assert within(KEPT_SECONDS, lambda: len(notes(app)) == len(known) + 1), (
        "记到笔记 into a new note kept no note"
    )
    [made] = [entry["id"] for entry in notes(app) if entry["id"] not in known]
    page.locator(".space-switch a").nth(NOTES).click()
    page.wait_for_function("() => location.hash.startsWith('#/notes')")
    row = page.locator(f".notes-list .notes-row[href$='{made}']")
    assert within(KEPT_SECONDS, row.is_visible), (
        "the notes space does not list the note 记到笔记 made"
    )
    assert page.locator(".notes-list .notes-row").count() == rows + 1, (
        "the notes space lists the note 记到笔记 made in place of another"
    )
    assert "引用 1 篇" in row.inner_text(), "the note's row does not count the item it cites"
    now = scope_counts(page)
    assert {scope: now[scope] - counts[scope] for scope in COUNTED} == dict.fromkeys(COUNTED, 1), (
        f"the notes space's scopes do not count the note 记到笔记 made: {counts} → {now}"
    )
    assert lists[read:] == [], "the notes space read the list of notes again to list the note"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_note_is_handed_over_whole_and_a_note_made_beside_the_reader_is_listed(
    app: App, built: Path, chrome: Path
) -> None:
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Harbour log", BLOCKS)])
    cited = passage(source.document, BLOCKS, [(0, 0, len(BLOCKS[0]))])
    note = written(
        app, note_draft("Harbour", "Start.\n\nSee [the ferry](passage:ferry).", [("ferry", cited)])
    )["id"]
    highlighted = app.client.post(
        f"/api/items/{source.item}/highlights",
        json={"passage": passage(source.document, BLOCKS, [(1, 0, len(BLOCKS[1]))])},
    )
    assert highlighted.status_code == 200, f"a highlight the test needs was refused: {highlighted}"
    with listening(app_and_service(built)) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport=WINDOW)
            hands_over_what_was_typed(page, base, app, note, source.item)
            page = browser.new_page(viewport=WINDOW)
            lists_a_note_made_beside_the_reader(page, base, app, source.item)
        finally:
            browser.close()
