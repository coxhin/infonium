import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, Request, Route, ViewportSize, expect, sync_playwright

from infonium import api
from infonium.library import LOCAL_OWNER
from tests.built_app import app_and_service, built_into, listening
from tests.conversation import answered_turn, asking
from tests.notebook import passage
from tests.service import App, keep_sources
from tests.test_chat import Citation, Said, Spoken, conversation_path, spoken_reply
from tests.test_notes import note_draft, note_of, notes, rewritten, written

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
# Where the page reads the list of notes.
NOTES_PATH = f"{api.API_PREFIX}notes"
LIST_OF_NOTES = f"GET {NOTES_PATH}"
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES = range(2)
# The notes space's scopes whose counts a note citing an item in no folder, changed now, adds to.
COUNTED = ("全部笔记", "最近", "未分类")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


@pytest.fixture(
    params=[
        pytest.param("chrome", marks=pytest.mark.chrome),
        pytest.param("webkit", marks=pytest.mark.webkit),
    ]
)
def notebook(request: pytest.FixtureRequest, built: Path) -> Iterator[tuple[Page, str]]:
    with listening(app_and_service(built), APP_PORT) as base:
        if request.param == "webkit":
            yield request.getfixturevalue("webkit").new_page(viewport=WINDOW), base
            return
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=request.getfixturevalue("chrome"), chromium_sandbox=True
            )
            try:
                yield browser.new_page(viewport=WINDOW), base
            finally:
                browser.close()


@pytest.mark.enable_socket
@pytest.mark.parametrize(
    "when", ["typing", "composing", "composing title", "after conflict", "removed"]
)
def test_a_refresh_cannot_discard_text_typed_in_a_cached_note(
    app: App, notebook: tuple[Page, str], when: str
) -> None:
    page, base = notebook
    first = written(app, note_draft("Original", "First.", []))["id"]
    second = written(app, note_draft("Another", "Second.", []))["id"]
    page.goto(f"{base}/#/notes/{first}")
    editor = page.locator(".notes-middle .note-text")
    expect(editor).to_have_text("First.")
    page.locator(f".notes-row[href$='{second}']").click()
    expect(editor).to_have_text("Second.")
    if when == "removed":
        assert app.client.delete(f"{NOTES_PATH}/{first}").is_success
    else:
        rewritten(app, first, note_draft("Original", "Changed elsewhere.", [], edition=2))

    # Reopening shows the cached text while the newer edition is still on its way.
    path = f"**{NOTES_PATH}/{first}"
    held: list[Route] = []
    page.route(path, lambda route: held.append(route), times=1)
    with page.expect_request(path):
        page.locator(f".notes-row[href$='{first}']").click()
    expect(editor).to_have_text("First.")
    in_title = when == "composing title"
    field = page.locator(".notes-middle .note-title") if in_title else editor
    (field if in_title else editor.locator("p").first).click()
    page.keyboard.press("End")
    composing = when in {"composing", "composing title"}
    if composing:
        field.dispatch_event("compositionstart")
    else:
        page.keyboard.insert_text(" Local.")
    problem = page.locator(".notes-middle .keeping")
    if when == "after conflict":
        expect(problem).to_contain_text("这篇笔记在别处改过")
    with page.expect_event(
        "requestfinished", predicate=lambda r: r.method == "GET" and first in r.url
    ):
        held[0].continue_()
    if composing:
        expect(field).to_be_focused()
        field.dispatch_event("compositionend")
        page.keyboard.insert_text(" Local.")
    if when == "removed":
        expect(problem).to_contain_text("这篇笔记在别处删除了")
        expect(editor).to_have_text("First. Local.")
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.endswith(NOTES_PATH)
        ) as saved:
            problem.get_by_role("button", name="另存为新笔记").click()
        assert saved.value.json()["markdown"] == "First. Local."
        expect(editor).to_have_text("First. Local.")
        return
    expect(problem).to_contain_text("这篇笔记在别处改过")
    if in_title:
        expect(field).to_have_value("Original Local.")
    else:
        expect(editor).to_have_text("First. Local.")
    assert note_of(app, first)["markdown"] == "Changed elsewhere."
    problem.get_by_role("button", name="读入那边的").click()
    expect(editor).to_have_text("Changed elsewhere.")


@pytest.mark.enable_socket
def test_only_the_confirmed_title_is_sent_after_a_pause_in_composition(
    app: App, notebook: tuple[Page, str]
) -> None:
    page, base = notebook
    note = written(app, note_draft("Original", "First.", []))["id"]
    page.clock.install()
    page.goto(f"{base}/#/notes/{note}")
    title = page.locator(".notes-middle .note-title")
    title.focus()
    sent: list[str] = []

    def watch(request: Request) -> None:
        if request.method == "PUT" and request.url.endswith(f"{NOTES_PATH}/{note}"):
            draft = request.post_data_json
            assert draft is not None
            sent.append(draft["title"])

    page.on("request", watch)
    title.dispatch_event("compositionstart")
    title.fill("zhong")
    page.clock.fast_forward(1200)
    expect(title).to_be_focused()
    assert sent == []
    assert note_of(app, note)["title"] == "Original"
    title.fill("中")
    title.dispatch_event("compositionend")
    page.clock.fast_forward(1200)
    expect(page.locator(".notes-middle .keeping")).to_have_text("已保存")
    assert sent == ["中"]
    assert note_of(app, note)["title"] == "中"


@pytest.mark.enable_socket
@pytest.mark.parametrize("existing", [True, False])
def test_a_whole_answer_goes_into_the_note_chosen_at_the_press(
    app: App, notebook: tuple[Page, str], existing: bool
) -> None:
    page, base = notebook
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Harbour log", BLOCKS)])
    lines = ["The ferry left.", "Gulls followed."]
    spoken = Spoken(
        statements=[
            Said(text=line, citations=[Citation(block_number=i, quote=BLOCKS[i])])
            for i, line in enumerate(lines)
        ]
    )
    app.model.reset(lambda asked: spoken_reply(spoken))
    answered_turn(asking(app.client, conversation_path(source.item), "What happened?"))
    other = written(app, note_draft("Another", "Second.", []))["id"]
    if existing:
        first = written(app, note_draft("Original", "First.", []))["id"]
    page.goto(f"{base}/#/items/{source.item}")
    panel = page.locator("#side-panel-notes")

    def choose(title: str) -> None:
        page.locator("#side-tab-notes").click()
        panel.get_by_role("button", name="换一篇笔记来记").click()
        page.locator('[role="menu"]').get_by_text(title, exact=True).click()
        expect(panel.locator(".noted-into-name")).to_contain_text(title)
        panel.locator(".note-text").wait_for()

    if existing:
        choose("Original")
    page.locator("#side-tab-chat").click()
    button = page.get_by_role("button", name="整个回答")
    button.wait_for()
    # Hold the first source title until the reader has chosen a different note.
    path = f"**/api/items/{source.item}"
    held: list[Route] = []
    page.route(path, lambda route: held.append(route), times=1)
    with page.expect_request(path):
        button.click()
    # The next press has to wait for this whole answer, including the making of a note.
    page.get_by_role("button", name="这句回答").first.click()
    choose("Another")
    held[0].continue_()
    expect(page.locator(".answer-foot .notedown-said")).to_contain_text("已记到")
    expect(page.locator(".answer p .notedown-said")).to_contain_text("已记到")
    expect(panel.locator(".noted-into-name")).to_contain_text("Another")
    assert note_of(app, other)["markdown"] == "Second."
    if not existing:
        [first] = [entry["id"] for entry in notes(app) if entry["id"] != other]
    kept = note_of(app, first)
    assert kept["markdown"].index(lines[0]) < kept["markdown"].index(lines[1])
    assert kept["markdown"].index(lines[1]) < kept["markdown"].rindex(lines[0])
    assert len(kept["passages"]) == 3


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
        if request.method == "GET" and request.url.endswith(NOTES_PATH):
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
