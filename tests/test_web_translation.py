from pathlib import Path
from threading import Event

import pytest
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright

from tests.built_app import app_and_service, built_into, listening
from tests.service import App
from tests.translation_standin import (
    asked_for,
    asks_passages,
    block_path,
    holding,
    kept,
    long_paragraphs,
    passage_requests,
    settled,
    surveys,
    translated_whole,
    translating,
    translation_path,
)

APP_PORT = 9077
FIRST = '[data-translation="0"]'
# A window coming back may hear both events, in either order.
RETURNED = """() => {
  window.dispatchEvent(new Event('focus'));
  document.dispatchEvent(new Event('visibilitychange'));
}"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


def hide_tab(page: Page) -> None:
    # Headless browsers may keep several pages visible in the same context.
    page.evaluate(
        """() => {
          Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true});
          document.dispatchEvent(new Event('visibilitychange'));
        }"""
    )


def translation_requests(page: Page) -> list[str]:
    methods: list[str] = []
    page.on(
        "request",
        lambda request: methods.append(request.method) if "/translation" in request.url else None,
    )
    return methods


def translate_one_block(app: App, page: Page, words: str) -> None:
    app.model.reset(translating(lambda _: words))
    page.locator(FIRST).locator(".again").press("Enter")
    expect(page.locator(FIRST)).to_have_text(words)


def follows_other_window(browser: Browser, built: Path, app: App) -> None:
    # The reader left at a stopped translation follows the other reader's press without
    # needing focus, then watches it like any other translation under way.
    item = kept(app, long_paragraphs(2)).item_id
    app.model.reset(
        translating(lambda passage: "" if passage.text.startswith("Paragraph 0 ") else "已译的段落")
    )
    asked_for(app, item)
    progress = settled(app, item)["progress"]
    assert progress["kind"] == "stopped" and progress["translated"] == 1
    gate = Event()
    app.model.reset(holding(translating(lambda _: "补齐的译文"), gate, asks_passages))
    with listening(app_and_service(built), APP_PORT) as base:
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        try:
            first, other = context.new_page(), context.new_page()
            link = f"{base}/#/items/{item}"
            first.goto(link)
            first.get_by_role("button", name="对照", exact=True).click()
            first.get_by_role("button", name="继续翻译").wait_for()
            other.goto(link)
            resume = other.get_by_role("button", name="继续翻译")
            resume.wait_for()
            methods = translation_requests(first)
            resume.click()
            expect(first.locator(".translation-note progress")).to_be_visible()
            first.evaluate(RETURNED)
            first.wait_for_timeout(300)
            assert methods == ["GET"]
            gate.set()
            expect(first.locator(FIRST)).to_have_text("补齐的译文")
            expect(other.locator(FIRST)).to_have_text("补齐的译文")
            expect(first.locator('[data-translation="1"]')).to_have_text("已译的段落")
            assert len(passage_requests(app)) == 1
            assert not surveys(app)
            assert set(methods) == {"GET"}

            # A translation made here for just one block must yield to a later one elsewhere.
            for sender, receiver, words in (
                (first, other, "重译一次"),
                (other, first, "重译两次"),
            ):
                translate_one_block(app, sender, words)
                expect(receiver.locator(FIRST)).to_have_text(words)
                assert len(passage_requests(app)) == 1

            app.model.reset(translating(lambda _: "全部重译的结果"))
            other.get_by_role("button", name="全部重新翻译").click()
            other.get_by_role("button", name="丢掉并重新翻译").click()
            expect(first.locator(FIRST)).to_have_text("全部重译的结果")
            assert len(passage_requests(app)) == 1
        finally:
            gate.set()
            context.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_another_window_continues_a_stopped_translation(
    app: App, built: Path, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            follows_other_window(browser, built, app)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_another_window_continues_a_stopped_translation(
    app: App, built: Path, webkit: Browser
) -> None:
    follows_other_window(webkit, built, app)


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_returning_reads_a_change_made_outside_the_browser_once(
    app: App, built: Path, webkit: Browser
) -> None:
    item = kept(app, long_paragraphs(1)).item_id
    app.model.reset(translating(lambda _: "原来的译文"))
    translated_whole(app, item)
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport={"width": 1440, "height": 900})
        methods = translation_requests(page)
        page.goto(f"{base}/#/items/{item}")
        switch = page.get_by_role("button", name="译文", exact=True)
        switch.wait_for()
        page.evaluate(RETURNED)
        page.wait_for_timeout(300)
        assert not methods
        switch.click()
        expect(page.locator(FIRST)).to_have_text("原来的译文")
        methods.clear()
        app.model.reset(translating(lambda _: "另一台设备的译文"))
        assert app.client.post(block_path(item, 0)).is_success
        page.evaluate(RETURNED)
        expect(page.locator(FIRST)).to_have_text("另一台设备的译文")
        # A settled translation goes quiet again, past the next 1.5-second poll.
        page.wait_for_timeout(1800)
        assert methods == ["GET"]
        assert len(passage_requests(app)) == 1


@pytest.mark.webkit
@pytest.mark.enable_socket
@pytest.mark.parametrize("elsewhere", ["window", "device"])
def test_a_change_during_a_slow_read_is_not_missed(
    app: App, built: Path, webkit: Browser, elsewhere: str
) -> None:
    item = kept(app, long_paragraphs(1)).item_id
    app.model.reset(translating(lambda _: "开始"))
    original = translated_whole(app, item)
    path = f"**{translation_path(item)}"
    with listening(app_and_service(built), APP_PORT) as base:
        context = webkit.new_context(viewport={"width": 1440, "height": 900})
        first, other = context.new_page(), context.new_page()
        for page in (first, other):
            page.goto(f"{base}/#/items/{item}")
            if page == first:
                page.get_by_role("button", name="译文", exact=True).click()
            expect(page.locator(FIRST)).to_have_text("开始")
        methods = translation_requests(first)
        # Even another window in the same browser must name this revision and language.
        other.evaluate(
            """({document, language}) => {
              const channel = new BroadcastChannel("infonium.translation");
              channel.postMessage({documentId: document, language: "English"});
              channel.postMessage({documentId: "another", language: language.name});
              channel.close();
            }""",
            original,
        )
        first.wait_for_timeout(300)
        assert methods == []

        held: list[Route] = []
        first.route(path, lambda route: held.append(route), times=1)
        with first.expect_request(path):
            first.evaluate(RETURNED)
        if elsewhere == "window":
            translate_one_block(app, other, "后来")
        else:
            hide_tab(first)
            app.model.reset(translating(lambda _: "后来"))
            assert app.client.post(block_path(item, 0)).is_success
            first.evaluate("() => { delete document.visibilityState; }")
            first.evaluate(RETURNED)
        first.wait_for_timeout(300)
        assert methods == ["GET"]
        held[0].fulfill(json=original)
        expect(first.locator(FIRST)).to_have_text("后来")
        assert methods == ["GET", "GET"]

        # A temporary failure on return preserves the translation and the next return
        # can still pick up a change.
        first.route(path, lambda route: route.abort(), times=1)
        with first.expect_event(
            "requestfailed", predicate=lambda r: r.url.endswith(translation_path(item))
        ):
            first.evaluate(RETURNED)
        expect(first.locator(".translation-note.finished")).to_be_visible()
        expect(first.locator(FIRST)).to_have_text("后来")
        app.model.reset(translating(lambda _: "恢复"))
        assert app.client.post(block_path(item, 0)).is_success
        first.evaluate(RETURNED)
        expect(first.locator(FIRST)).to_have_text("恢复")
        assert methods == ["GET"] * 4
        context.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_a_hidden_tab_waits_for_its_return_to_read_the_first_translation(
    app: App, built: Path, webkit: Browser
) -> None:
    item = kept(app, long_paragraphs(1)).item_id
    app.model.reset(translating(lambda _: "第一次翻译"))
    with listening(app_and_service(built), APP_PORT) as base:
        context = webkit.new_context(viewport={"width": 1440, "height": 900})
        first, other = context.new_page(), context.new_page()
        for page in (first, other):
            page.add_init_script("localStorage.setItem('infonium.setting', 'both')")
            page.goto(f"{base}/#/items/{item}")
            expect(page.locator(".translation-note")).to_contain_text("还没有")
        methods = translation_requests(first)
        hide_tab(first)
        other.get_by_role("button", name="对照", exact=True).click()
        expect(other.locator(FIRST)).to_have_text("第一次翻译")
        assert not methods
        first.evaluate(
            """() => {
              delete document.visibilityState;
              document.dispatchEvent(new Event('visibilitychange'));
            }"""
        )
        expect(first.locator(FIRST)).to_have_text("第一次翻译")
        assert methods == ["GET"]
        assert len(surveys(app)) == len(passage_requests(app)) == 1
        context.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_a_poll_in_another_language_cannot_restore_a_discarded_translation(
    app: App, built: Path, webkit: Browser
) -> None:
    item = kept(app, long_paragraphs(1)).item_id
    app.model.reset(translating(lambda _: "旧译"))
    original = translated_whole(app, item)
    gate = Event()
    with listening(app_and_service(built), APP_PORT) as base:
        page = webkit.new_page(viewport={"width": 1440, "height": 900})
        page.goto(f"{base}/#/items/{item}")
        page.get_by_role("button", name="译文", exact=True).click()
        expect(page.locator(FIRST)).to_have_text("旧译")
        try:
            app.model.reset(holding(translating(lambda _: "重译"), gate, asks_passages))
            assert app.client.post(translation_path(item)).is_success
            page.evaluate(RETURNED)
            expect(page.locator(".translation-note progress")).to_be_visible()
            expect(page.locator(FIRST)).to_have_count(0)
            # Between two polls a different device chooses another reading language.
            with page.expect_response(f"**{translation_path(item)}") as poll:
                assert app.client.patch(
                    "/api/preferences", json={"reading_language": "English"}
                ).is_success
            assert poll.value.json()["language"]["name"] == "English"
            page.wait_for_timeout(300)
            expect(page.locator(FIRST)).to_have_count(0)
            assert app.client.patch(
                "/api/preferences", json={"reading_language": original["language"]["name"]}
            ).is_success
            gate.set()
            assert settled(app, item)["progress"]["kind"] == "translated"
            page.evaluate(RETURNED)
            expect(page.locator(FIRST)).to_have_text("重译")
        finally:
            gate.set()
            page.close()
