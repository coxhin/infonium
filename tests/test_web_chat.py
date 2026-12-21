import json
from pathlib import Path

import pytest
from playwright.sync_api import ViewportSize, expect, sync_playwright
from pydantic import SecretStr

from infonium import api
from infonium.library import LOCAL_OWNER
from tests.built_app import app_and_service, built_into, listening
from tests.model_standin import GLM_KEY, Reply
from tests.service import App, keep_sources
from tests.test_notes import note_of, notes
from tests.test_preferences import changed, preferences

APP_PORT = 9088
PASSAGE = "There were 41 delays in May and nine in June."


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return built_into(tmp_path_factory.mktemp("built"), APP_PORT)


@pytest.mark.enable_socket
@pytest.mark.chrome
@pytest.mark.parametrize("phone", [False, True])
def test_chat_effort_and_discussion(
    app: App, chrome: Path, built: Path, monkeypatch: pytest.MonkeyPatch, phone: bool
) -> None:
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Harbour log", [PASSAGE])])
    monkeypatch.setattr(api.settings, "glm_api_key", SecretStr(GLM_KEY))
    monkeypatch.setattr(api.settings, "translation_model", "gpt-6-luna")
    changed(
        app, {"answering_model": "glm-5.3-flash", "interface_language": "en" if phone else "zh"}
    )
    citation = {"block_number": 0, "quote": PASSAGE}
    claims = [
        {"basis": "source", "citations": [citation], "text": "Delays fell from 41 to nine."},
        {"basis": "gap", "citations": [], "text": "The report gives no reason."},
        {"basis": "discussion", "citations": [citation], "text": "The weather may have improved."},
        {"basis": "discussion", "citations": [], "text": "Compare the two months' weather logs."},
    ]
    app.model.reset(lambda _: Reply(pieces=[json.dumps({"statements": claims})]))
    window = ViewportSize(width=320, height=680) if phone else ViewportSize(width=1600, height=950)
    with listening(app_and_service(built), APP_PORT) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        page = browser.new_page(viewport=window, has_touch=phone, is_mobile=phone)
        page.set_default_timeout(7000)
        page.goto(f"{base}/#/items/{source.item}")
        page.locator("#side-tab-chat").click()
        panel = page.locator("#side-panel-chat")
        effort = panel.locator(".chat-effort button")
        effort.click()
        options = page.get_by_role("menuitemradio")
        expect(options).to_have_text(
            ["Default (High)", "Low", "High", "Maximum"]
            if phone
            else [
                "默认\N{FULLWIDTH LEFT PARENTHESIS}高\N{FULLWIDTH RIGHT PARENTHESIS}",
                "低",
                "高",
                "最高",
            ]
        )
        options.last.click()
        box = panel.get_by_role("textbox")
        box.fill("Why might there have been fewer delays?")
        box.press("Enter")
        expect(panel.locator(".answer .citation")).to_have_count(1)
        expect(panel.locator(".answer .unsourced")).to_have_count(0)
        expect(panel.locator(".discussion-label:visible")).to_have_text(
            "Discussion" if phone else "延伸讨论"
        )
        assert app.model.asked()[-1].body["reasoning_effort"] == "max"
        expect(panel.locator(".spent")).to_contain_text("glm-5.3-flash · max")
        assert preferences(app)["chat_efforts"] == {"glm-5.3-flash": "max"}
        if not phone:
            panel.get_by_role("button", name="整个回答").click()
            expect(panel.locator(".answer-foot .notedown-said")).to_contain_text("已记到")
            [entry] = notes(app)
            saved = note_of(app, entry["id"])
            assert "延伸讨论" in saved["markdown"] and len(saved["passages"]) == 1
        toolbar = panel.locator(".chat-toolbar")
        assert toolbar.evaluate("el => el.scrollWidth <= el.clientWidth")
        assert effort.locator(":scope > span").evaluate("el => el.scrollWidth <= el.clientWidth")
        page.locator(".side-head > .model-choice").click()
        page.get_by_role("menuitemradio", name="gpt-6-luna", exact=True).click()
        effort.click()
        expect(options).to_have_count(7)
        options.nth(1).click()
        expect(effort).to_contain_text("None" if phone else "关闭")
        page.goto(f"{base}/#/settings/models")
        settings = page.locator(".choice-rows .model-choice")
        expect(settings).to_have_text("None" if phone else "关闭")
        settings.click()
        with page.expect_response(
            lambda response: (
                response.url.endswith("/api/preferences") and response.request.method == "PATCH"
            )
        ):
            options.first.click()
        assert preferences(app)["chat_efforts"] == {"glm-5.3-flash": "max"}
        # A model with unknown capabilities offers no speculative choices.
        group = page.locator(".choice-rows").filter(has_text="gpt-6-luna").last
        group.get_by_role("radio", name="stand-in-model", exact=True).click()
        expect(settings).to_have_count(0)
        browser.close()
