from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import httpx
import pytest
from playwright.sync_api import Browser, expect, sync_playwright

from infonium import api, wayback
from infonium.accounts.account import AccountStore
from infonium.document import PDF_MEDIA_TYPE, Paragraph, TimePlace, document_of
from infonium.library import Item, Link, Read, Settled, item_identity
from tests.built_app import app_and_service, built_into, listening
from tests.pdf_engine_standin import PDF_DATA
from tests.service import LEDGER, READER, SITE, App, article
from tests.test_accounts import PASSWORD, signed_in


def indexed(source: str) -> httpx.Response:
    fields = ["timestamp", "original", "statuscode", "digest"]
    row = ["20261211000000", source, "200", "first"]
    return httpx.Response(200, json=[fields, row])


def linked_file(app: App, owner: str, file: Path) -> tuple[str, str, bytes]:
    source = f"{SITE}/{file.name}"
    item = item_identity(owner, source)
    text = "Words that stay after release."
    if file.suffix == ".pdf":
        content = (PDF_DATA / "samples" / "mixed_layers.pdf").read_bytes()
        media = PDF_MEDIA_TYPE
        block = Paragraph(text=text, marks=[], places=[])
    else:
        content = b"stand-in for a saved audio file"
        media = "audio/mp4"
        place = TimePlace(start=0, end=len(text), moment=0, duration=2)
        block = Paragraph(text=text, marks=[], places=[place])
    file.write_bytes(content)
    snapshot = app.store.staged_snapshot(file)
    doc = document_of(item, "test", snapshot.name, media, [block])
    now = datetime.now(UTC)
    with app.store.library(owner) as library:
        app.store.keep_snapshot(snapshot)
        reading = Read(title=file.name, document=doc.id, attempt=Settled())
        library.keep_item(Item(id=item, origin=Link(url=source), added=now, reading=reading))
        library.keep_document(doc, now)
    return item, source, content


@pytest.mark.parametrize("kind", ["article", "audio", "pdf"])
@pytest.mark.chrome
@pytest.mark.enable_socket
def test_release_from_a_signed_in_reader_opens_its_verified_archive(
    app: App, tmp_path: Path, chrome: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    store = AccountStore(tmp_path / "browser-accounts")
    monkeypatch.setattr(api.settings, "accounts", True)
    monkeypatch.setattr(api, "account_store", lambda: store)
    store.add("reader", PASSWORD, datetime.now(UTC))
    owner = signed_in(app.client, "reader")["owner"]
    assert app.client.post("/api/account/welcomed").status_code == 200
    if kind == "article":
        captured = article("Reader fixture", LEDGER * 20)
        item, source = app.read_page("long", captured), f"{SITE}/page/long"
    else:
        name = "sound.m4a" if kind == "audio" else "paper.pdf"
        item, source, captured = linked_file(app, owner, tmp_path / name)
    text = app.client.get(f"/api/items/{item}/document").json()["blocks"][0]["text"]
    capture = f"https://web.archive.org/web/20261211000000/{source}"
    requests: list[str] = []

    def archive_request(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/cdx/search/cdx":
            return httpx.Response(200, json=[]) if kind == "audio" else indexed(source)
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
            page.locator("#side-tab-chat").click()
            draft = page.locator("#side-panel-chat").get_by_role("textbox")
            draft.fill("My unfinished question")
            reader = page.locator("main" if kind == "pdf" else ".reader")
            expect(reader).to_be_visible()
            reader.evaluate("node => { window.originalReader = node }")
            canvas = page.locator("main .page:not([hidden]) canvas").first
            if kind == "audio":
                expect(page.locator("audio")).to_have_count(1)
            elif kind == "pdf":
                # Release straight from the pages, without ever opening the text.
                expect(canvas).to_be_visible()
            else:
                page.locator("main").evaluate("node => { node.scrollTop = 800 }")
                assert page.locator("main").evaluate("node => node.scrollTop") == 800
            more = page.locator(".reading-head .reader-more")
            release = page.get_by_role("menuitem", name="验证存档并释放原件…")
            question = page.get_by_role("dialog", name="验证存档并释放原件…")
            # Press the sticky button where it is. A locator click tries to
            # scroll it below the reader's own scroll padding first.
            box = more.bounding_box()
            assert box is not None
            page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            release.click()
            expect(question.get_by_role("textbox")).to_have_count(0)
            question.get_by_role("button", name="保留").click()
            expect(question).to_be_hidden()
            page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            release.click()
            expect(question).to_contain_text("来源网址和读取时间")
            assert not requests
            with page.expect_request(
                lambda request: request.method == "POST" and "/release" in request.url
            ) as sent:
                question.get_by_role("button", name="自动查找并释放").click()
            assert sent.value.headers["x-infonium-account"] == owner
            body = sent.value.post_data_json
            assert isinstance(body, dict) and body["lookup"] == "closest"
            if kind == "audio":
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
            expect(question).to_be_hidden()
            notice = page.locator(".undo-said")
            saved = str(len(captured)) if kind == "audio" else f"{len(captured) / 1000:.1f} kB"
            expect(notice).to_contain_text(f"为资料库省下了 {saved}")
            expect(notice).to_contain_text("随时都能恢复原件")
            expect(draft).to_have_value("My unfinished question")
            assert reader.evaluate("node => node === window.originalReader")
            if kind == "article":
                assert page.locator("main").evaluate("node => node.scrollTop") == 800
            assert requests == ["/cdx/search/cdx", f"/web/20261211000000id_/{source}"]
            expect(page.get_by_role("tab", name="原件", exact=True)).to_have_count(0)
            expect(page.locator("audio")).to_have_count(0)
            expect(page.locator(".reader")).to_contain_text(text)
            context.route(capture, lambda route: route.fulfill(body="Verified capture"))
            with page.expect_popup() as opened:
                link.click()
            expect(opened.value.locator("body")).to_have_text("Verified capture")
            assert opened.value.url == capture
            opened.value.close()
            page.get_by_role("button", name="恢复原件").click()
            expect(link).to_have_count(0)
            expect(page.locator(".undo-said")).to_contain_text("原件已恢复")
            expect(draft).to_have_value("My unfinished question")
            assert reader.evaluate("node => node === window.originalReader")
            if kind == "audio":
                expect(page.locator("audio")).to_have_count(1)
            else:
                original = page.get_by_role("tab", name="原件", exact=True)
                expect(original).to_be_visible()
                if kind == "pdf":
                    expect(page.locator(".reader")).to_be_visible()
                    original.click()
                    expect(canvas).to_be_visible()
            assert app.client.get(f"/api/items/{item}/source").content == captured
        finally:
            browser.close()
            replay.close()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_release_after_moving_on_leaves_the_new_reader_and_menu_in_place(
    app: App, tmp_path: Path, chrome: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = app.read("/reader")
    other = app.read_page("other", article("Another article", LEDGER))
    searching, resume = Event(), Event()

    def waiting(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cdx/search/cdx":
            searching.set()
            assert resume.wait(timeout=15)
            return indexed(f"{SITE}/reader")
        return httpx.Response(200, content=READER)

    built = built_into(tmp_path / "web", 9193)
    with (
        httpx.Client(transport=httpx.MockTransport(waiting)) as client,
        listening(app_and_service(built), 9193) as base,
        sync_playwright() as playwright,
    ):
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            page.goto(f"{base}/#/items/{item}")
            more = page.locator(".reading-head .reader-more")
            release = page.get_by_role("menuitem", name="验证存档并释放原件…")
            more.click()
            release.click()
            page.get_by_role("button", name="自动查找并释放").click()
            assert searching.wait(timeout=5)
            page.get_by_role("dialog").get_by_role("button", name="关闭", exact=True).click()
            page.goto(f"{base}/#/items/{other}")
            expect(page.locator(".reader")).to_contain_text(LEDGER[0])
            more.click()
            expect(release).to_be_visible()
            resume.set()
            expect(page.locator(".undo-said")).to_contain_text("省下了")
            expect(release).to_be_visible()
            expect(page.locator(".archive-line")).to_have_count(0)
            expect(page.locator(".reader")).to_contain_text(LEDGER[0])
        finally:
            resume.set()
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_wayback_sheet_waits_for_confirmation(
    app: App, tmp_path: Path, webkit: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = app.read("/reader")
    assert app.client.patch("/api/preferences", json={"interface_language": "en"}).is_success
    requests: list[str] = []

    def intermittent(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        # The first search and the first restore fail. Both controls allow a retry.
        if len(requests) in (1, 4):
            return httpx.Response(503)
        if request.url.path == "/cdx/search/cdx":
            return indexed(f"{SITE}/reader")
        return httpx.Response(200, content=READER)

    built = built_into(tmp_path / "web", 9193)
    with (
        httpx.Client(transport=httpx.MockTransport(intermittent)) as client,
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
        sheet.get_by_role("button", name="Find and release").tap()
        expect(sheet).to_be_hidden()
        notice = page.locator(".undo-said")
        expect(notice).to_contain_text("Saved")
        expect(notice).to_contain_text("while the capture is available")
        assert notice.evaluate("node => node.scrollWidth <= node.clientWidth")
        assert notice.evaluate("node => node.scrollHeight <= node.clientHeight")
        restore = page.get_by_role("button", name="Restore original", exact=True)
        restore.tap()
        line = page.locator(".archive-line")
        expect(line.get_by_role("alert")).to_contain_text("Could not restore")
        expect(line.get_by_role("link")).to_be_visible()
        restore.tap()
        expect(line).to_have_count(0)
        expect(notice).to_contain_text("Original restored")
        assert app.client.get(f"/api/items/{item}/source").content == READER
        page.close()
