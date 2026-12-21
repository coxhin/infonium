from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Browser, expect, sync_playwright

from infonium import api, wayback
from infonium.accounts.account import AccountStore
from infonium.document import Paragraph, TimePlace, document_of
from infonium.library import Item, Link, Read, Settled, item_identity
from tests.built_app import app_and_service, built_into, listening
from tests.service import READER, SITE, App
from tests.test_accounts import PASSWORD, signed_in


def recording(app: App, owner: str, file: Path) -> tuple[str, str, bytes]:
    source = f"{SITE}/audio.m4a"
    item = item_identity(owner, source)
    sound = b"stand-in for a saved audio file"
    file.write_bytes(sound)
    snapshot = app.store.staged_snapshot(file)
    text = "Words that stay with the recording."
    block = Paragraph(
        text=text,
        marks=[],
        places=[
            TimePlace(start=0, end=len(text), moment=0, duration=2),
        ],
    )
    doc = document_of(item, "test", snapshot.name, "audio/mp4", [block])
    now = datetime.now(UTC)
    with app.store.library(owner) as library:
        app.store.keep_snapshot(snapshot)
        reading = Read(title="Audio fixture", document=doc.id, attempt=Settled())
        library.keep_item(Item(id=item, origin=Link(url=source), added=now, reading=reading))
        library.keep_document(doc, now)
    return item, source, sound


@pytest.mark.parametrize("audio", [False, True])
@pytest.mark.chrome
@pytest.mark.enable_socket
def test_release_from_a_signed_in_reader_opens_its_verified_archive(
    app: App, tmp_path: Path, chrome: Path, monkeypatch: pytest.MonkeyPatch, audio: bool
) -> None:
    store = AccountStore(tmp_path / "browser-accounts")
    monkeypatch.setattr(api.settings, "accounts", True)
    monkeypatch.setattr(api, "account_store", lambda: store)
    store.add("reader", PASSWORD, datetime.now(UTC))
    owner = signed_in(app.client, "reader")["owner"]
    assert app.client.post("/api/account/welcomed").status_code == 200
    if audio:
        item, source, captured = recording(app, owner, tmp_path / "sound.m4a")
    else:
        item, source, captured = app.read("/reader"), f"{SITE}/reader", READER
    text = app.client.get(f"/api/items/{item}/document").json()["blocks"][0]["text"]
    capture = f"https://web.archive.org/web/20261211000000/{source}"
    requests: list[str] = []

    def archive_request(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/cdx/search/cdx":
            fields = ["timestamp", "original", "statuscode", "digest"]
            row = ["20261211000000", source, "200", "first"]
            return httpx.Response(200, json=[] if audio else [fields, row])
        return httpx.Response(200, content=captured)

    replay = httpx.Client(transport=httpx.MockTransport(archive_request))
    monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(replay))
    built = built_into(tmp_path / "web", 9193)
    with listening(app_and_service(built), 9193) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            context = browser.new_context(viewport={"width": 1600, "height": 1000})
            assert context.request.post(
                f"{base}/api/session", data={"name": "reader", "password": PASSWORD}
            ).ok
            page = context.new_page()
            page.goto(f"{base}/#/items/{item}")
            if audio:
                expect(page.locator("audio")).to_have_count(1)
            more = page.locator(".reading-head .reader-more")
            release = page.get_by_role("menuitem", name="验证存档并释放原件…")
            question = page.get_by_role("dialog", name="验证存档并释放原件…")
            more.click()
            release.click()
            expect(question.get_by_role("textbox")).to_have_count(0)
            question.get_by_role("button", name="保留").click()
            expect(question).to_be_hidden()
            more.click()
            release.click()
            expect(question).to_contain_text("来源网址和读取时间")
            assert not requests
            with page.expect_request(
                lambda request: request.method == "POST" and request.url.endswith("/release")
            ) as sent:
                question.get_by_role("button", name="自动查找并释放").click()
            assert sent.value.headers["x-infonium-account"] == owner
            body = sent.value.post_data_json
            assert isinstance(body, dict) and body["lookup"] == "closest"
            if audio:
                # A failed lookup leaves playback in place and a manual capture usable.
                expect(question.get_by_role("alert")).to_contain_text("原件已保留")
                expect(page.locator("audio")).to_have_count(1)
                question.get_by_role("button", name="手动输入存档地址…").click()
                verify = question.get_by_role("button", name="验证并释放")
                expect(verify).to_be_disabled()
                question.get_by_role("textbox", name="Wayback 存档地址").fill(capture)
                verify.click()
            link = page.get_by_role("link", name="在 Wayback 查看已释放的原件")
            expect(link).to_be_visible()
            assert requests == ["/cdx/search/cdx", f"/web/20261211000000id_/{source}"]
            expect(page.get_by_role("tab", name="原件", exact=True)).to_have_count(0)
            expect(page.locator("audio")).to_have_count(0)
            expect(page.locator(".reader")).to_contain_text(text)
            context.route(capture, lambda route: route.fulfill(body="Verified capture"))
            with page.expect_popup() as opened:
                link.click()
            expect(opened.value.locator("body")).to_have_text("Verified capture")
            assert opened.value.url == capture
        finally:
            browser.close()
            replay.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_wayback_sheet_waits_for_confirmation(
    app: App, tmp_path: Path, webkit: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = app.read("/reader")
    assert app.client.patch("/api/preferences", json={"interface_language": "en"}).is_success
    requests: list[str] = []

    def unavailable(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return httpx.Response(503)

    built = built_into(tmp_path / "web", 9193)
    with (
        httpx.Client(transport=httpx.MockTransport(unavailable)) as client,
        listening(app_and_service(built), 9193) as base,
    ):
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        page = webkit.new_page(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        page.goto(f"{base}/#/items/{item}")
        page.locator(".reading-head .reader-more").tap()
        page.get_by_role("menuitem", name="Verify archive and release original…").tap()
        sheet = page.get_by_role("dialog", name="Verify archive and release original…")
        expect(sheet.get_by_role("button", name="Cancel")).to_be_focused()
        assert not requests
        expect(sheet.locator(".action-group")).not_to_have_attribute("data-unheard", "")
        sheet.get_by_role("button", name="Find and release").tap()
        expect(sheet.get_by_role("alert")).to_contain_text("Could not search Wayback")
        assert requests == ["/cdx/search/cdx"]
        assert app.client.get(f"/api/items/{item}/source").content == READER
        page.close()
