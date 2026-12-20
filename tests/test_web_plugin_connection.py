import os
import runpy
import selectors
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from infonium import api
from infonium.accounts.account import AccountStore
from infonium.settings import PluginClient
from tests.built_app import app_and_service, built_into, listening
from tests.service import SITE, App
from tests.test_accounts import PASSWORD, signed_in

SAMPLE = Path(__file__).resolve().parents[1] / "examples/plugins/connector/link_bot.py"


@pytest.mark.parametrize(
    "engine",
    [
        pytest.param("chromium", marks=pytest.mark.chrome),
        pytest.param("webkit", marks=pytest.mark.webkit),
    ],
)
@pytest.mark.enable_socket
def test_pair_from_chat_and_open_its_result(
    app: App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    engine: str,
) -> None:
    secret = "a-test-only-console-bot-client-secret"
    registry = {
        "example-reader": PluginClient(
            name="Console Reader",
            secret_sha256=sha256(secret.encode()).hexdigest(),
            scopes=frozenset({"items:submit", "items:read", "digests:write"}),
        )
    }
    accounts = AccountStore(tmp_path / "accounts")
    monkeypatch.setattr(api.settings, "accounts", True)
    monkeypatch.setattr(api.settings, "plugin_clients", registry)
    monkeypatch.setattr(api, "account_store", lambda: accounts)
    accounts.add("reader", PASSWORD, datetime.now(UTC))
    signed_in(app.client, "reader")
    assert app.client.post("/api/account/welcomed").is_success
    built = built_into(tmp_path / "web", 9196)
    with listening(app_and_service(built), 9196) as base, sync_playwright() as playwright:
        if engine == "chromium":
            browser = playwright.chromium.launch(
                executable_path=request.getfixturevalue("chrome"), chromium_sandbox=True
            )
            context = browser.new_context()
        else:
            browser = playwright.webkit.launch()
            context = browser.new_context(**playwright.devices["iPhone 13"])
        sample = subprocess.Popen(
            [sys.executable, str(SAMPLE), "--digest", SITE + "/reader"],
            env={
                **os.environ,
                "INFONIUM_ORIGIN": base,
                "BOT_CLIENT_ID": "example-reader",
                "BOT_CLIENT_SECRET": secret,
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert sample.stdout is not None
            with selectors.DefaultSelector() as lines:
                lines.register(sample.stdout, selectors.EVENT_READ)
                assert lines.select(timeout=15), "the sample did not print its pairing code"
                verify, code = sample.stdout.readline().split()
            assert verify == base + "/#/settings/plugins"
            page = context.new_page()
            page.goto(verify)
            page.locator('input[autocomplete="username"]').fill("reader")
            page.locator('input[autocomplete="current-password"]').fill(PASSWORD)
            page.locator(".entrance-send").click()
            page.get_by_label("配对码").fill(code)
            page.get_by_role("button", name="查看权限").click()
            review = page.locator(".plugin-review")
            expect(review).to_contain_text("Console Reader")
            expect(review.get_by_role("listitem")).to_have_count(3)
            expect(review.get_by_text("用你的模型生成")).to_contain_text("已有概述")
            review.get_by_role("button", name="允许连接").click()
            expect(page.get_by_role("button", name="撤销连接")).to_be_visible()
            expect(page.get_by_text("已经开始的请求仍可能完成并返回结果")).to_be_visible()
            output, errors = sample.communicate(timeout=40)
            assert sample.returncode == 0, errors
            grant = app.client.get("/api/account/plugins/grants").json()[0]
            expect(page.locator(".plugin-connections")).to_contain_text(grant["id"])
            assert "Connection ID: " + grant["id"] in errors
            reader, *overview = output.splitlines()
            assert reader.startswith(base + "/#/items/") and overview
            assert secret not in output + errors and "inf_plugin_" not in output + errors
            page.goto(reader)
            expect(page.locator(".reader")).to_contain_text("Reader fixture")
            page.goto(verify)
            page.get_by_role("button", name="撤销连接").click()
            expect(page.get_by_text("暂无连接。")).to_be_visible()
            assert app.client.get("/api/account/plugins/grants").json() == []
        finally:
            if sample.poll() is None:
                sample.kill()
            sample.communicate()
            browser.close()
            accounts.close()


@pytest.mark.parametrize(
    ("reason", "message"),
    [("access_denied", "declined"), ("invalid_grant", "no longer valid")],
)
def test_example_explains_when_pairing_ends(
    monkeypatch: pytest.MonkeyPatch, reason: str, message: str
) -> None:
    monkeypatch.setenv("BOT_CLIENT_ID", "example-reader")
    monkeypatch.setenv("BOT_CLIENT_SECRET", "sample-only")
    origin = "https://reader.example"

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pairings"):
            return httpx.Response(
                200,
                json={
                    "user_code": "EXAM-PLES",
                    "device_code": "private",
                    "verification_uri": "/#/settings/plugins",
                    "expires_in": 60,
                    "interval": 0,
                },
            )
        return httpx.Response(400, json={"detail": reason})

    with (
        httpx.Client(base_url=origin, transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ValueError, match=message),
    ):
        runpy.run_path(str(SAMPLE))["pair"](client, origin, ["items:submit"])
