from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_urlsafe
from threading import Event

import pytest
from fastapi.testclient import TestClient

from infonium import api
from infonium.accounts.account import AccountStore
from infonium.digest import ChosenStyle, Digest
from infonium.language_model import LanguageModel
from infonium.languages import ReadingLanguage
from infonium.library import Holding
from infonium.plugin_auth import MANAGE, PAIRINGS, TOKEN
from infonium.plugin_items import MAX_PENDING
from infonium.plugin_manifest import PluginScope
from infonium.settings import PluginClient
from tests.model_standin import Asked, Reply, refused_reply
from tests.service import READER, SITE, App, digest_reply
from tests.test_accounts import ADMIN, PASSWORD, signed_in

ITEMS = "/api/plugins/v1/items"
SCOPES: frozenset[PluginScope] = frozenset({"items:submit", "items:read", "digests:write"})


@pytest.fixture
def client_secret(app: App, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    secret = token_urlsafe(32)
    registration = PluginClient(
        name="A test connector", scopes=SCOPES, secret_sha256=sha256(secret.encode()).hexdigest()
    )
    store = AccountStore(app.store.directory)
    monkeypatch.setattr(api.settings, "accounts", True)
    monkeypatch.setattr(api.settings, "plugin_clients", {"connector": registration})
    monkeypatch.setattr(api, "account_store", lambda: store)
    store.add(ADMIN, PASSWORD, datetime.now(UTC))
    store.add("other", PASSWORD, datetime.now(UTC))
    signed_in(app.client, ADMIN)
    yield secret
    store.close()


def authorised(
    client: TestClient, secret: str, scopes: frozenset[PluginScope] = SCOPES
) -> dict[str, str]:
    pairing = client.post(
        PAIRINGS, json={"client_id": "connector", "client_secret": secret, "scopes": sorted(scopes)}
    )
    assert pairing.status_code == 200, pairing.text
    code = {"user_code": pairing.json()["user_code"]}
    assert client.post(MANAGE + "/preview", json=code).status_code == 200
    assert client.post(MANAGE + "/decision", json={**code, "approve": True}).status_code == 204
    token = client.post(TOKEN, json={"device_code": pairing.json()["device_code"]})
    assert token.status_code == 200, token.text
    return {"Authorization": "Bearer " + token.json()["access_token"]}


def test_receipts_belong_to_one_grant_and_disappear_with_the_item(
    app: App, client_secret: str
) -> None:
    first = authorised(app.client, client_secret)
    second = authorised(app.client, client_secret)
    url = {"url": f"{SITE}/ledger"}
    existing = app.read("/reader")
    assert app.client.get(f"{ITEMS}/{existing}", headers=first).status_code == 404
    response = app.client.post(ITEMS, json=url, headers=first)
    assert response.status_code == 200
    item = response.json()
    assert item == {
        "id": item["id"],
        "reader_url": "/#/items/" + item["id"],
        "status": "pending",
        "title": None,
    }
    path = f"{ITEMS}/{item['id']}"
    app.settled(item["id"])
    status = app.client.get(path, headers=first).json()
    assert status["status"] == "ready" and status["title"] == "Quillmoor ledger"
    assert app.client.post(ITEMS, json={"url": url["url"] + "#end"}, headers=first).json() == status
    assert app.site.hits["/ledger"] == 1
    for method, suffix in [("GET", ""), ("GET", "/digest"), ("POST", "/digest")]:
        assert app.client.request(method, path + suffix, headers=second).status_code == 404
    assert app.client.post(ITEMS, json=url, headers=second).json() == status
    assert app.site.hits["/ledger"] == 1
    other = TestClient(api.app)
    signed_in(other, "other")
    third = authorised(other, client_secret)
    assert other.get(path, headers=third).status_code == 404
    other.close()
    browser_item = f"/api/items/{item['id']}"
    assert app.client.put(browser_item + "/trash").status_code == 200
    assert app.client.post(ITEMS, json=url, headers=first).status_code == 404
    assert app.client.delete(browser_item).status_code == 204
    assert app.client.post(ITEMS, json=url, headers=first).json()["id"] == item["id"]
    assert app.client.get(path, headers=second).status_code == 404
    app.settled(item["id"])


def test_concurrent_overviews_charge_once_and_use_the_reader_language(
    app: App, client_secret: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    grant = authorised(app.client, client_secret)
    monkeypatch.setattr(api.settings, "plugin_digests_per_day", 1)
    response = app.client.patch("/api/preferences", json={"reading_language": "English"})
    assert response.status_code == 200, response.text
    item = app.client.post(ITEMS, json={"url": f"{SITE}/reader"}, headers=grant).json()["id"]
    app.settled(item)
    path = f"{ITEMS}/{item}/digest"
    assert app.client.get(path, headers=grant).status_code == 404
    asked, resume = Event(), Event()

    def hold(request: Asked) -> Reply:
        asked.set()
        assert resume.wait(10)
        return digest_reply(request)

    app.model.reset(hold)
    with ThreadPoolExecutor(max_workers=1) as pool:
        generating = pool.submit(app.client.post, path, headers=grant)
        try:
            assert asked.wait(10)
            competing = app.client.post(path, headers=grant)
            assert competing.status_code == 429 and int(competing.headers["Retry-After"]) > 0
        finally:
            resume.set()
        answer = generating.result()
    assert answer.status_code == 200, answer.text
    digest = answer.json()
    assert digest["sections"][0]["statements"][0]["anchors"]
    assert app.client.get(path, headers=grant).json() == digest
    assert app.client.post(path, headers=grant).json() == digest
    assert app.client.get(f"/api/items/{item}/digests").json() == [digest]
    [request] = app.model.asked()
    assert any("English" in message for _, message in request.messages())
    other = app.client.post(ITEMS, json={"url": f"{SITE}/ledger"}, headers=grant).json()["id"]
    app.settled(other)
    over = app.client.post(f"{ITEMS}/{other}/digest", headers=grant)
    assert over.status_code == 429 and 0 < int(over.headers["Retry-After"]) <= 86400
    assert len(app.model.asked()) == 1


def test_only_new_submissions_count_towards_pending_readings(app: App, client_secret: str) -> None:
    grant = authorised(app.client, client_secret)
    app.read("/reader")
    for number in range(MAX_PENDING + 1):
        name = str(number)
        app.site.held[name] = Event()
        app.site.pages[name] = READER
    try:
        paths = [f"{SITE}/page/{number}" for number in range(MAX_PENDING)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(
                pool.map(
                    lambda url: app.client.post(ITEMS, json={"url": url}, headers=grant),
                    paths + paths,
                )
            )
        assert all(response.status_code == 200 for response in results)
        assert len({response.json()["id"] for response in results}) == MAX_PENDING
        denied = app.client.post(ITEMS, json={"url": f"{SITE}/page/{MAX_PENDING}"}, headers=grant)
        assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
        assert (
            app.client.post(ITEMS, json={"url": f"{SITE}/reader"}, headers=grant).json()["status"]
            == "ready"
        )
        assert (
            app.client.post(f"{ITEMS}/{results[0].json()['id']}/digest", headers=grant).status_code
            == 409
        )
    finally:
        app.site.let_go()
    for response in results:
        app.settled(response.json()["id"])
    assert [app.site.hits[f"/page/{number}"] for number in range(MAX_PENDING)] == [1] * MAX_PENDING


def test_model_failure_spends_an_attempt_and_a_reader_overview_remains_accessible(
    app: App, client_secret: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    grant = authorised(app.client, client_secret)
    monkeypatch.setattr(api.settings, "plugin_digests_per_day", 1)
    item = app.client.post(ITEMS, headers=grant, json={"url": f"{SITE}/reader"}).json()["id"]
    app.settled(item)
    path = f"{ITEMS}/{item}/digest"
    app.model.reset(refused_reply)
    failed = app.client.post(path, headers=grant)
    assert failed.status_code == 502
    assert app.client.get(path, headers=grant).status_code == 404
    assert app.client.post(path, headers=grant).status_code == 429
    app.model.reset(digest_reply)
    written = app.client.post(f"/api/items/{item}/digest", json={"style": "overview"})
    assert written.status_code == 200
    assert app.client.post(path, headers=grant).json() == written.json()
    assert len(app.model.asked()) == 1


def test_writing_reuses_the_readers_overview_even_without_status_access(
    app: App, client_secret: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = app.read("/reader")
    saved = app.client.post(f"/api/items/{item}/digest", json={"style": "overview"})
    assert saved.status_code == 200
    monkeypatch.setattr(api.settings, "plugin_digests_per_day", 0)
    grant = authorised(app.client, client_secret, frozenset({"items:submit", "digests:write"}))
    path = f"{ITEMS}/{item}/digest"
    assert app.client.post(path, headers=grant).status_code == 404
    submitted = app.client.post(ITEMS, json={"url": f"{SITE}/reader"}, headers=grant)
    assert submitted.json()["id"] == item
    assert app.client.get(path, headers=grant).status_code == 403
    assert app.client.post(path, headers=grant).json() == saved.json()
    assert len(app.model.asked()) == 1


def test_failed_imports_remain_idempotent_and_read_permissions_are_separate(
    app: App, client_secret: str
) -> None:
    grant = authorised(app.client, client_secret, frozenset({"items:submit", "items:read"}))
    url = {"url": f"{SITE}/no-such-page"}
    assert app.client.post(ITEMS, json={"url": "file:///example"}, headers=grant).status_code == 422
    item = app.client.post(ITEMS, headers=grant, json=url).json()["id"]
    app.settled(item)
    path = f"{ITEMS}/{item}"
    assert app.client.get(path, headers=grant).json()["status"] == "failed"
    assert app.client.post(ITEMS, headers=grant, json=url).json()["status"] == "failed"
    assert app.site.hits["/no-such-page"] == 1
    assert app.client.post(path + "/digest", headers=grant).status_code == 403
    assert app.client.get(path + "/digest", headers=grant).status_code == 404
    assert app.client.get(path).status_code == 401
    assert app.client.get("/api/items", headers=grant).status_code == 401


@pytest.mark.parametrize("action", ["write", "trash", "revise", "revoke"])
def test_a_change_in_the_reader_while_the_connector_is_writing(
    app: App, client_secret: str, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    grant = authorised(app.client, client_secret)
    source = {"url": f"{SITE}/revised"}
    item = app.client.post(ITEMS, json=source, headers=grant).json()["id"]
    app.settled(item)
    browser = f"/api/items/{item}"
    plugin = f"{ITEMS}/{item}/digest"
    finished, resume = Event(), Event()
    compose = api.compose_digest

    def pause(
        holding: Holding, chosen: ChosenStyle, model: LanguageModel, language: ReadingLanguage
    ) -> Digest:
        digest = compose(holding, chosen, model, language)
        if not finished.is_set():
            finished.set()
            assert resume.wait(10)
        return digest

    monkeypatch.setattr(api, "compose_digest", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        writing = pool.submit(app.client.post, plugin, headers=grant)
        try:
            assert finished.wait(10)
            if action == "write":
                saved = app.client.post(browser + "/digest", json={"style": "overview"})
                assert saved.status_code == 200
            elif action == "revoke":
                identifier = app.client.get(MANAGE + "/grants").json()[0]["id"]
                assert app.client.delete(f"{MANAGE}/grants/{identifier}").status_code == 204
                assert app.client.post(plugin, headers=grant).status_code == 401
            elif action == "trash":
                assert app.client.put(browser + "/trash").status_code == 200
            else:
                app.link(source["url"])
                app.settled(item)
        finally:
            resume.set()
        response = writing.result()
    if action == "write":
        assert response.status_code == 200 and response.json() == saved.json()
    elif action == "revoke":
        assert response.status_code == 200
        assert app.client.get(browser + "/digests").json() == [response.json()]
        assert app.client.get(plugin, headers=grant).status_code == 401
    else:
        assert response.status_code == (404 if action == "trash" else 409)
        assert app.client.get(browser + "/digests").json() == []
