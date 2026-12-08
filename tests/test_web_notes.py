import time
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, Request, ViewportSize, sync_playwright

from infonium import api
from infonium.library import LOCAL_OWNER
from tests.built_app import app_and_service, built_into, listening
from tests.notebook import passage
from tests.service import App, keep_sources
from tests.test_notes import note_draft, note_of, notes, written

# The notes space in a browser (docs/reference.md, "The notes space"): the app, built as it is
# served, against the service with its stand-ins, in Chrome at 1600 pixels. What is typed in the
# notes space just before jump ② is in the column beside the reader and in the service, with one
# editor of the note in the page; a note that 记到笔记 makes beside the reader is listed by the
# notes space at once, with its counts, though the list of notes is not read again; and where the
# page's first reading of the list of notes fails, a reader's head drawn after reads it again, and
# counts the notes that cite its item.
APP_PORT = 9057
# How often a test looks again for what it waits for.
LOOK_SECONDS = 0.1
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
# Where the page reads the list of notes.
NOTES_PATH = f"{api.API_PREFIX}notes"
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES = range(2)
# The notes space's scopes whose counts a note citing an item in no folder, changed now, adds to.
COUNTED = ("全部笔记", "最近", "未分类")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def within(seconds: float, held: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + seconds
    while not held():
        if time.monotonic() > deadline:
            return False
        time.sleep(LOOK_SECONDS)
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


def reads_again_a_list_that_failed(page: Page, base: str, app: App, item: str, other: str) -> None:
    # The page's first reading of the list answers 500, on an item no note cites; a head drawn
    # after reads it again, and the head of the item opened next counts the notes that cite it.
    page.route(f"**{NOTES_PATH}", lambda route: route.fulfill(status=500), times=1)
    with page.expect_response(lambda answer: answer.url.endswith(NOTES_PATH)):
        page.goto(f"{base}/#/items/{other}")
    page.evaluate("(link) => { location.hash = link; }", f"#/items/{item}")
    cited_by = f"被 {sum(item in entry['items'] for entry in notes(app))} 篇笔记引用"
    head = page.locator(".reading-head .cited-by")
    assert within(
        KEPT_SECONDS, lambda: head.count() == 1 and head.get_attribute("aria-label") == cited_by
    ), "the reader's head does not read again a list of notes whose first reading failed"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_note_goes_over_whole_one_made_beside_is_listed_and_a_failed_list_is_read_again(
    app: App, built: Path, chrome: Path
) -> None:
    [source, other] = keep_sources(
        app.store, LOCAL_OWNER, [("Harbour log", BLOCKS), ("Tide table", BLOCKS)]
    )
    cited = passage(source.document, BLOCKS, [(0, 0, len(BLOCKS[0]))])
    note = written(
        app, note_draft("Harbour", "Start.\n\nSee [the ferry](passage:ferry).", [("ferry", cited)])
    )["id"]
    highlighted = app.client.post(
        f"/api/items/{source.item}/highlights",
        json={"passage": passage(source.document, BLOCKS, [(1, 0, len(BLOCKS[1]))])},
    )
    assert highlighted.status_code == 200, f"a highlight the test needs was refused: {highlighted}"
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport=WINDOW)
            hands_over_what_was_typed(page, base, app, note, source.item)
            page = browser.new_page(viewport=WINDOW)
            lists_a_note_made_beside_the_reader(page, base, app, source.item)
            page = browser.new_page(viewport=WINDOW)
            reads_again_a_list_that_failed(page, base, app, source.item, other.item)
        finally:
            browser.close()
