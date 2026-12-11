from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from infonium import api
from infonium import plugin_auth as auth
from infonium.library import LOCAL_OWNER
from infonium.settings import PluginClient
from tests import test_accounts
from tests.test_accounts import ADMIN, PASSWORD, Served, signed_in

served = test_accounts.served

SECRET = "test-client-generated-secret-of-32-bytes"
CLIENT_ID = "sample-reader"
REQUEST = {"client_id": CLIENT_ID, "client_secret": SECRET, "scopes": ["items:read"]}
PREVIEW = auth.MANAGE + "/preview"
DECISION = auth.MANAGE + "/decision"
GRANTS = auth.MANAGE + "/grants"


@pytest.fixture
def reader(served: Served, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    registered = PluginClient(
        name="Sample Reader",
        scopes=frozenset({"items:read", "items:submit"}),
        secret_sha256=sha256(SECRET.encode()).hexdigest(),
    )
    monkeypatch.setattr(api.settings, "plugin_clients", {CLIENT_ID: registered})
    browser = served.browser()
    signed_in(browser, ADMIN)
    return browser


def pair(browser: TestClient) -> dict[str, Any]:
    response = browser.post(auth.PAIRINGS, json=REQUEST)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    details: dict[str, Any] = response.json()
    assert details["verification_uri"] == "/#/settings/plugins"
    return details


def decide(browser: TestClient, pairing: dict[str, Any], approve: bool = True) -> None:
    code = {"user_code": pairing["user_code"].lower().replace("-", "")}
    assert browser.post(DECISION, json=code | {"approve": approve}).status_code == 404
    assert browser.post(PREVIEW, json=code).json() == {
        "client_id": CLIENT_ID,
        "name": "Sample Reader",
        "scopes": ["items:read"],
    }
    assert browser.post(DECISION, json=code | {"approve": approve}).status_code == 204


def test_only_the_reader_who_previews_can_decide_list_and_revoke(
    reader: TestClient, served: Served
) -> None:
    bot = served.browser()
    pending = pair(bot)
    code = {"user_code": pending["user_code"]}
    assert bot.post(PREVIEW, json=code).status_code == 401
    assert reader.post(PREVIEW, json=code).status_code == 200
    served.store.add("another", PASSWORD, served.clock())
    other = served.browser()
    signed_in(other, "another")
    assert other.post(PREVIEW, json=code).status_code == 404
    assert other.post(DECISION, json=code | {"approve": True}).status_code == 404
    assert reader.post(DECISION, json=code | {"approve": True}).status_code == 204
    assert reader.post(DECISION, json=code | {"approve": True}).status_code == 404
    grants = reader.get(GRANTS).json()
    assert len(grants) == 1
    assert other.get(GRANTS).json() == []
    path = f"{GRANTS}/{grants[0]['id']}"
    assert other.delete(path).status_code == 404
    assert reader.delete(path).status_code == 204
    assert bot.post(auth.TOKEN, json={"device_code": pending["device_code"]}).json() == {
        "detail": "invalid_grant"
    }


def test_poll_interval_deny_expire_and_invalid_client(
    reader: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(auth, "time", lambda: now)
    assert reader.post(auth.PAIRINGS, json=REQUEST | {"client_secret": "x" * 32}).status_code == 401
    assert (
        reader.post(auth.PAIRINGS, json=REQUEST | {"scopes": ["digests:write"]}).status_code == 403
    )
    denied = pair(reader)
    device = {"device_code": denied["device_code"]}
    assert reader.post(auth.TOKEN, json=device).json() == {"detail": "authorization_pending"}
    immediate = reader.post(auth.TOKEN, json=device)
    assert immediate.status_code == 429
    assert immediate.headers["retry-after"] == str(auth.POLL_INTERVAL)
    decide(reader, denied, approve=False)
    now += auth.POLL_INTERVAL
    assert reader.post(auth.TOKEN, json=device).json() == {"detail": "access_denied"}
    assert reader.get(GRANTS).json() == []
    late = pair(reader)
    now += auth.PAIRING_SECONDS
    assert reader.post(PREVIEW, json={"user_code": late["user_code"]}).status_code == 404
    assert reader.post(auth.TOKEN, json={"device_code": late["device_code"]}).json() == {
        "detail": "invalid_grant"
    }


def test_simultaneous_exchange_yields_one_bearer_and_uses_only_its_grant(
    reader: TestClient, served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = pair(reader)
    decide(reader, pending)

    def exchange(_: int) -> tuple[int, dict[str, Any]]:
        result = served.browser().post(auth.TOKEN, json={"device_code": pending["device_code"]})
        return result.status_code, result.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = sorted(pool.map(exchange, range(2)), key=lambda reply: reply[0])
    assert [status for status, _ in replies] == [200, 400]
    token = replies[0][1]["access_token"]
    bearer = {"Authorization": "Bearer " + token}
    assert reader.get("/api/items", headers=bearer).status_code == 401
    assert reader.get(GRANTS, headers=bearer).status_code == 401
    stub = FastAPI()
    stub.state.plugin_service = api.plugin_service
    stub.middleware("http")(api.session_gate)

    @stub.get(auth.ITEM)
    def item(grant: Annotated[auth.PluginGrant, Depends(auth.plugin_access("items:read"))]) -> str:
        return grant.owner

    @stub.post(auth.DIGEST)
    def digest(
        grant: Annotated[auth.PluginGrant, Depends(auth.plugin_access("digests:write"))],
    ) -> str:
        return grant.owner

    resource = TestClient(stub)
    resource.cookies.update(reader.cookies)
    path = auth.ITEMS + "/1"
    assert resource.get(path).status_code == 401
    cookie = reader.cookies["infonium_session"]
    assert resource.get(path, headers={"Authorization": "Bearer " + cookie}).status_code == 401
    assert resource.post(path + "/digest", headers=bearer).status_code == 403
    assert resource.get(path, headers=bearer).json() == LOCAL_OWNER
    for client in [
        {},
        {
            CLIENT_ID: api.settings.plugin_clients[CLIENT_ID].model_copy(
                update={"scopes": frozenset({"items:submit"})}
            )
        },
    ]:
        with monkeypatch.context() as patch:
            patch.setattr(api.settings, "plugin_clients", client)
            assert resource.get(path, headers=bearer).status_code == 401

    with monkeypatch.context() as patch:
        patch.setattr(auth, "time", lambda: 10**10)
        assert resource.get(path, headers=bearer).status_code == 401
    assert reader.delete("/api/session").status_code == 204
    assert resource.get(path, headers=bearer).status_code == 200
    signed_in(reader, ADMIN)
    grant_id = reader.get(GRANTS).json()[0]["id"]
    assert reader.delete(f"{GRANTS}/{grant_id}").status_code == 204
    assert resource.get(path, headers=bearer).status_code == 401


def test_scope_host_short_code_throttle_and_accounts_off(
    reader: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    code = {"user_code": pair(reader)["user_code"]}
    for headers in [
        {"Origin": "null"},
        {"Origin": "https://testserver"},
        {"Sec-Fetch-Site": "same-site"},
    ]:
        assert reader.post(PREVIEW, json=code, headers=headers).status_code == 403
    mismatch = {api.PAGE_ACCOUNT: "another"}
    assert reader.post(PREVIEW, headers=mismatch, json=code).status_code == 401
    monkeypatch.setattr(api.settings, "page_origin", "https://orig.example.test")
    assert (
        reader.post(auth.PAIRINGS, json=REQUEST, headers={"host": "orig.example.test"}).status_code
        == 404
    )
    for _ in range(5):
        assert reader.post(PREVIEW, json={"user_code": "0000-0000"}).status_code == 404
    limited = reader.post(PREVIEW, json=code)
    assert limited.status_code == 429 and "retry-after" in limited.headers
    monkeypatch.setattr(api.settings, "accounts", False)
    for route, body in [
        (auth.PAIRINGS, REQUEST),
        (auth.TOKEN, {"device_code": "unknown"}),
        (PREVIEW, code),
    ]:
        assert reader.post(route, json=body).status_code == 403
    assert reader.get(GRANTS).status_code == 403
    assert reader.get(auth.ITEMS + "/1").status_code == 403
    assert reader.get("/api/items", headers={"Authorization": "Bearer unknown"}).status_code == 401
