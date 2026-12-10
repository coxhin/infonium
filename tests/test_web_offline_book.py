from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from infonium import api
from infonium.accounts.account import AccountStore
from tests.built_app import app_and_service, built_into, listening
from tests.notebook import document_of, phrase_passage
from tests.service import App
from tests.test_accounts import PASSWORD, signed_in
from tests.test_notes import note_draft, written


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_download_from_a_signed_in_reader_opens_offline(
    app: App, tmp_path: Path, chrome: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AccountStore(tmp_path / "browser-accounts")
    monkeypatch.setattr(api.settings, "accounts", True)
    monkeypatch.setattr(api, "account_store", lambda: store)
    store.add("reader", PASSWORD, datetime.now(UTC))
    owner = signed_in(app.client, "reader")["owner"]
    assert app.client.post("/api/account/welcomed").status_code == 200
    item = app.read("/reader")
    text = document_of(app, item)["blocks"][0]["text"]
    passage = phrase_passage(app, item, [(text, text)])
    written(app, note_draft("Saved note", "See [source](passage:a)", [("a", passage)]))
    built = built_into(tmp_path / "web", 9192)
    with listening(app_and_service(built), 9192) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            context = browser.new_context(viewport={"width": 1600, "height": 1000})
            assert context.request.post(
                f"{base}/api/session", data={"name": "reader", "password": PASSWORD}
            ).ok
            page = context.new_page()
            page.goto(f"{base}/#/items/{item}")
            page.locator(".reading-head .reader-more").click()
            with (
                page.expect_request(lambda request: request.url.endswith("/offline")) as sent,
                page.expect_download() as downloaded,
            ):
                page.get_by_role("menuitem", name="下载离线阅读文件").click()
            assert sent.value.headers["x-infonium-account"] == owner
            file = tmp_path / downloaded.value.suggested_filename
            downloaded.value.save_as(file)
            context.close()
            offline = browser.new_context(offline=True)
            copy = offline.new_page()
            network: list[str] = []
            copy.on("request", lambda request: network.append(request.url))
            copy.goto(file.as_uri())
            expect(copy.get_by_role("heading", name="Saved note")).to_be_visible()
            copy.get_by_role("link", name="source", exact=True).click()
            assert "#n" in copy.url
            copy.locator(":target a").click()
            expect(copy.locator(":target")).to_contain_text(text)
            assert all(url.startswith("file:") for url in network)
        finally:
            browser.close()
