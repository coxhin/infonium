from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from infonium import api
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
    replay = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=captured))
    )
    monkeypatch.setattr(httpx, "stream", replay.stream)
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
            page.locator(".reading-head .reader-more").click()
            page.once("dialog", lambda question: question.accept(capture))
            with page.expect_request(lambda request: request.url.endswith("/release")) as sent:
                page.get_by_role("menuitem", name="验证存档并释放原件…").click()
            assert sent.value.headers["x-infonium-account"] == owner
            link = page.get_by_role("link", name="在 Wayback 查看已释放的原件")
            expect(link).to_be_visible()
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
