from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Route, ViewportSize, sync_playwright

from tests.built_app import app_and_service, built_into, listening
from tests.service import SITE, App

# What the window leaves as it goes from a space or a scope (docs/reference.md, "Spaces and
# addresses"), in a browser, against the service with its stand-ins: a popup opened in a space
# closes as Back shows another, and the keyboard lands in the space shown; a scope of a folder
# that is no longer there opens as the space's every-note or every-subscription scope, the
# address replaced and the scope kept so; an import that ends after the reader went to another
# space leaves the window and the keyboard there, its item kept for the reading space; and a
# switch pressed as in Safari, where a link pressed does not take the keyboard, lands it on the
# heading of the space shown, as a switch does.
APP_PORT = 9055
WINDOW = ViewportSize(width=1600, height=1000)
# How long a space takes to ask what it shows the first time and to draw it.
SETTLE_MILLISECONDS = 1000
# How often, and how many times, the page is looked at for the import it is to send.
POLL_MILLISECONDS = 50
HOLD_POLLS = 100
# The switch's segments, in their order: the reading, the notes and the subscriptions space.
READ, NOTES, SUBSCRIPTIONS = range(3)
FOLDER = "Alpha"
IMPORTED_PAGE = (
    b"<!DOCTYPE html><html><head><title>An Import Held Back</title></head><body><article>"
    b"<h1>An Import Held Back</h1><p>Its answer comes after the reader went elsewhere.</p>"
    b"</article></body></html>"
)
# Presses on links leave the keyboard where it was, as Safari's do.
PRESSES_AS_IN_SAFARI = (
    "document.addEventListener('mousedown', (event) => {"
    " if (event.target.closest('a')) event.preventDefault(); }, true)"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def opened(page: Page, link: str) -> None:
    page.wait_for_function("(link) => location.hash === link", arg=link)
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def switched(page: Page, space: int, head: str) -> None:
    page.locator(".space-switch a").nth(space).click()
    page.wait_for_function("(head) => location.hash.startsWith(head)", arg=head)
    page.wait_for_timeout(SETTLE_MILLISECONDS)


def keyboard_space(page: Page) -> str | None:
    space: str | None = page.evaluate("document.activeElement?.closest('.space')?.dataset.space")
    return space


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
    assert keyboard_space(page) == "notes", "the keyboard was not in the notes space after Back"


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
    app.site.pages["held-import"] = IMPORTED_PAGE
    held: list[Route] = []

    def hold(route: Route) -> None:
        if route.request.method == "POST":
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/items", hold)
    page.goto(f"{base}/#/read")
    page.wait_for_timeout(SETTLE_MILLISECONDS)
    field = page.locator(".adding input[type='url']")
    field.fill(f"{SITE}/page/held-import")
    field.press("Enter")
    for _ in range(HOLD_POLLS):
        if held:
            break
        page.wait_for_timeout(POLL_MILLISECONDS)
    assert held, "the import was not asked for"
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
    assert page.locator(".space-switch a").nth(READ).get_attribute("href") == f"#/items/{item}"
    switched(page, READ, f"#/items/{item}")


def lands_on_the_list_after_a_switch_pressed_as_in_safari(page: Page) -> None:
    # From the reading space, with the item open, to the notes space and back to the item.
    item = page.evaluate("location.hash")
    page.evaluate(PRESSES_AS_IN_SAFARI)
    page.locator(".library .list-head h2").focus()
    switched(page, NOTES, "#/notes")
    assert keyboard_space(page) == "notes", "the keyboard did not land in the notes space"
    switched(page, READ, item)
    assert page.evaluate("document.activeElement.matches('.library .list-head h2')"), (
        "a switch pressed as in Safari did not land the keyboard on the list's heading"
    )


def leaves_nothing_behind(browser_page: Page, base: str, app: App) -> None:
    browser_page.set_viewport_size(WINDOW)
    closes_a_popup_with_its_space(browser_page, base)
    falls_back_from_a_folder_gone(browser_page, base, app)
    leaves_the_window_where_an_import_ends(browser_page, base, app)
    lands_on_the_list_after_a_switch_pressed_as_in_safari(browser_page)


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
