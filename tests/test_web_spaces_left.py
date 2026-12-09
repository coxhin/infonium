from pathlib import Path

import pytest
from playwright.sync_api import (
    Browser,
    FilePayload,
    Locator,
    Page,
    Route,
    ViewportSize,
    expect,
    sync_playwright,
)

from infonium.library import LOCAL_OWNER
from tests.built_app import app_and_service, built_into, listening
from tests.notebook import passage
from tests.service import App, keep_sources
from tests.test_notes import note_draft, written

# What the window leaves as it goes from a space or a scope (docs/reference.md, "Spaces and
# addresses"), in a browser, against the service with its stand-ins: a popup opened in a space
# closes as Back shows another, and the keyboard lands on the heading of the space shown; a scope
# of a folder that is no longer there opens as the space's every-note or every-subscription
# scope, the address replaced and the scope kept so; a file the add panel sent, answered after the
# panel was closed and the reader went to another space, leaves the window and the keyboard there,
# its item in the library; and where the keyboard stays in the space it goes from, as a link
# pressed in Safari leaves it, it lands on the heading of the space a switch shows, or of the form
# open in its panel, on the settings page's title, and on the heading of the item a jump opens, or
# Back returns to; in one column as well, where the brand's heading stands first in each space, an
# address followed and Back land it on the space's own heading. Each heading is found by its role
# and its name, as it is heard, not by how the page marks it.
APP_PORT = 9055
WINDOW = ViewportSize(width=1600, height=1000)
ONE_COLUMN = ViewportSize(width=390, height=844)
# How long a space takes to ask what it shows the first time and to draw it.
SETTLE_MILLISECONDS = 1000
# How often, and how many times, the page is looked at for the import it is to send.
POLL_MILLISECONDS = 50
HOLD_POLLS = 100
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES, SUBSCRIPTIONS = range(3)
FOLDER = "Alpha"
# The headings the keyboard lands on, by their names: the reading list's, which names its scope,
# here every item; the notes list's, at every note; the subscriptions space's, which the form that
# subscribes shares in its panel; and the settings page's title.
EVERY_ITEM = "全部"
EVERY_NOTE = "全部笔记"
FEEDS = "订阅"
SETTINGS = "设置"
# The press that opens the form, its plus the full-width one.
ADD_FEED = "\uff0b 订阅"
BACK_TO_READING = "回到阅读"
# The item a note cites, which jump ② opens from the note.
CITED = "Harbour log"
BLOCKS = ["The ferry left at a quarter past nine, and the harbour master wrote it down."]
IMPORTED_PAGE = (
    b"<!DOCTYPE html><html><head><title>An Import Held Back</title></head><body><article>"
    b"<h1>An Import Held Back</h1><p>Its answer comes after the reader went elsewhere.</p>"
    b"</article></body></html>"
)
IMPORTED_FILE = "held-import.html"
# Presses on links leave the keyboard where it was, as Safari's do.
PRESSES_AS_IN_SAFARI = (
    "document.addEventListener('mousedown', (event) => {"
    " if (event.target.closest('a')) event.preventDefault(); }, true)"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def cited_in_a_note(app: App) -> tuple[str, str]:
    # An item kept, and a note citing a passage of it: the note's id and the item's.
    [source] = keep_sources(app.store, LOCAL_OWNER, [(CITED, BLOCKS)])
    cited = passage(source.document, BLOCKS, [(0, 0, len(BLOCKS[0]))])
    note = written(
        app, note_draft("Harbour", "See [the ferry](passage:ferry).", [("ferry", cited)])
    )
    return note["id"], source.item


def opened(page: Page, link: str) -> None:
    page.wait_for_function("(link) => location.hash === link", arg=link)
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def arrived(page: Page, head: str) -> None:
    page.wait_for_function("(head) => location.hash.startsWith(head)", arg=head)
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def switched(page: Page, space: int, head: str) -> None:
    page.locator(".space-switch a").nth(space).click()
    arrived(page, head)


def landed_on(heading: Locator, what: str) -> None:
    expect(heading, f"the keyboard did not land on {what}").to_be_focused()


def closes_a_popup_with_its_space(page: Page, base: str) -> None:
    # The folder's menu, opened from the keyboard in the reading space's sidebar, and Back to
    # the notes space.
    page.goto(f"{base}/#/notes")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    switched(page, READ, "#/read")
    row = page.locator(".sidebar-tree li[aria-level='1'] > .row", has_text=FOLDER)
    row.locator("button").last.focus()
    page.keyboard.press("Enter")
    page.locator("body > .popup").wait_for()
    page.go_back()
    opened(page, "#/notes")
    assert page.locator(".popup").count() == 0, "the folder's menu stayed over the notes space"
    landed_on(
        page.get_by_role("heading", name=EVERY_NOTE, exact=True),
        "the notes list's heading after Back",
    )


def falls_back_from_a_folder_gone(page: Page, base: str, app: App) -> None:
    gone = app.client.post("/api/folders", json={"name": "Gone"}).json()["id"]
    # Chosen as the notes space's scope, the folder is dissolved elsewhere, and the page loaded
    # again: the scope kept by the browser and the tab gives way to every note.
    page.goto(f"{base}/#/notes/folders/{gone}")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    app.client.delete(f"/api/folders/{gone}").raise_for_status()
    page.reload()
    opened(page, "#/notes")
    kept = page.evaluate(
        "(id) => [...Object.values(localStorage), ...Object.values(sessionStorage)]"
        ".filter((value) => value.includes(id))",
        gone,
    )
    assert kept == [], f"the folder gone is still kept: {kept}"
    # Named by an address followed in the reading space, a folder that is not there gives way
    # in the subscriptions space, the address replaced: Back leaves the space.
    page.goto(f"{base}/#/read")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    steps = page.evaluate("history.length")
    page.evaluate("(id) => { location.hash = `#/subscriptions/folders/${id}`; }", gone)
    opened(page, "#/subscriptions")
    assert page.evaluate("history.length") == steps + 1, "the scope given up stayed a step"
    page.go_back()
    page.wait_for_function("() => location.hash.startsWith('#/read')")


def leaves_the_window_where_an_import_ends(page: Page, base: str, app: App) -> None:
    # A file chosen in the add panel is sent, its answer held back while the panel is closed and
    # the window goes to the notes space; then the item, in the library, is opened from the
    # reading space's list.
    held: list[Route] = []

    def hold(route: Route) -> None:
        if route.request.method == "POST":
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/items/upload", hold)
    page.goto(f"{base}/#/read")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    page.locator(".sidebar-add").click()
    page.locator("dialog.add-panel input[type=file]").set_input_files(
        files=FilePayload(name=IMPORTED_FILE, mimeType="text/html", buffer=IMPORTED_PAGE)
    )
    for _ in range(HOLD_POLLS):
        if held:
            break
        page.wait_for_timeout(POLL_MILLISECONDS)
    assert held, "the import was not asked for"
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('dialog.add-panel').open")
    switched(page, NOTES, "#/notes")
    page.locator(".notes-list input[type='search']").focus()
    hash_before, steps = page.evaluate("[location.hash, history.length]")
    with page.expect_response(lambda answer: answer.request.method == "POST") as answered:
        held[0].continue_()
    item = answered.value.json()["id"]
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    assert page.evaluate("[location.hash, history.length]") == [hash_before, steps]
    assert page.evaluate("document.activeElement.matches('.notes-list input[type=search]')"), (
        "the import took the keyboard from the notes space"
    )
    switched(page, READ, "#/read")
    page.locator(f'li[data-item="{item}"] a').click()
    opened(page, f"#/items/{item}")


def lands_on_the_heading_of_what_comes_on_show(page: Page, note: str, cited: str) -> None:
    # From the reading space, with the item imported open, through each space and the settings
    # page; then jump ② from the note to the item it cites, and Back to that after a switch.
    item = page.evaluate("location.hash")
    page.evaluate(PRESSES_AS_IN_SAFARI)
    every_item = page.get_by_role("heading", name=EVERY_ITEM, exact=True)
    every_item.focus()
    switched(page, NOTES, "#/notes")
    landed_on(page.get_by_role("heading", name=EVERY_NOTE, exact=True), "the notes list's heading")
    switched(page, SUBSCRIPTIONS, "#/subscriptions")
    landed_on(
        page.get_by_role("heading", name=FEEDS, exact=True), "the subscriptions space's heading"
    )
    page.get_by_role("button", name=ADD_FEED, exact=True).click()
    switched(page, READ, item)
    landed_on(every_item, "the reading list's heading, with an item open")
    switched(page, SUBSCRIPTIONS, "#/subscriptions")
    # The form, open in the panel, is a region of the space's region, named as the space is.
    form = page.get_by_role("region", name=FEEDS, exact=True).get_by_role(
        "region", name=FEEDS, exact=True
    )
    landed_on(form.get_by_role("heading", name=FEEDS, exact=True), "the heading of the form")
    # Closed again, so that the subscriptions space shows no panel in one column below.
    page.keyboard.press("Escape")
    switched(page, READ, item)
    page.get_by_role("button", name=SETTINGS, exact=True).click()
    arrived(page, "#/settings")
    landed_on(page.get_by_role("heading", name=SETTINGS, exact=True), "the settings page's title")
    page.get_by_role("link", name=BACK_TO_READING, exact=True).click()
    opened(page, item)
    landed_on(every_item, "the reading list's heading, come back from the settings page")
    switched(page, NOTES, "#/notes")
    page.locator(f".notes-list .notes-row[href$='{note}']").click()
    arrived(page, f"#/notes/{note}")
    page.get_by_role("link", name=f"在阅读空间打开《{CITED}》", exact=True).click()
    arrived(page, f"#/items/{cited}")
    in_the_reader = page.get_by_role("main").get_by_role("heading", name=CITED, exact=True)
    landed_on(in_the_reader, "the heading of the item jump ② opened")
    switched(page, NOTES, "#/notes")
    page.go_back()
    arrived(page, f"#/items/{cited}")
    landed_on(in_the_reader, "the heading of the item Back returned to")


def lands_on_the_heading_in_one_column(page: Page) -> None:
    # From the item open in the reading space, by addresses followed, and Back.
    page.set_viewport_size(ONE_COLUMN)
    for link, heading in (
        ("#/notes", EVERY_NOTE),
        ("#/read", EVERY_ITEM),
        ("#/subscriptions", FEEDS),
    ):
        page.evaluate("(link) => { location.hash = link; }", link)
        arrived(page, link)
        landed_on(
            page.get_by_role("heading", name=heading, exact=True),
            f"the heading of {link} in one column",
        )
    page.go_back()
    arrived(page, "#/read")
    landed_on(
        page.get_by_role("heading", name=EVERY_ITEM, exact=True),
        "the reading list's heading after Back in one column",
    )


def leaves_nothing_behind(browser_page: Page, base: str, app: App) -> None:
    note, cited = cited_in_a_note(app)
    browser_page.set_viewport_size(WINDOW)
    closes_a_popup_with_its_space(browser_page, base)
    falls_back_from_a_folder_gone(browser_page, base, app)
    leaves_the_window_where_an_import_ends(browser_page, base, app)
    lands_on_the_heading_of_what_comes_on_show(browser_page, note, cited)
    lands_on_the_heading_in_one_column(browser_page)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_space_left_keeps_no_popup_no_folder_gone_and_no_import_ended(
    app: App, built: Path, chrome: Path
) -> None:
    app.client.post("/api/folders", json={"name": FOLDER}).raise_for_status()
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            leaves_nothing_behind(browser.new_page(), base, app)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_space_left_keeps_no_popup_no_folder_gone_and_no_import_ended(
    app: App, built: Path, webkit: Browser
) -> None:
    app.client.post("/api/folders", json={"name": FOLDER}).raise_for_status()
    with listening(app_and_service(built), APP_PORT) as base:
        leaves_nothing_behind(webkit.new_page(), base, app)
