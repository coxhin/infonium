import socket
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event

import httpx
import pytest
from pydantic import ValidationError

from infonium import api, wayback
from infonium.deletion import releases_left
from infonium.library import LOCAL_OWNER, Library
from infonium.settings import Settings
from tests.service import READER, SITE, App, as_owner, new_owner

CDX_FIELDS = ["timestamp", "original", "statuscode", "digest"]


@pytest.mark.parametrize(
    ("proxy", "expected"),
    [
        (None, ("general.test", 8080)),
        ("", ("general.test", 8080)),
        ("http://127.0.0.1:7890", ("127.0.0.1", 7890)),
    ],
)
def test_wayback_connections_for_search_and_manual_verification(
    app: App, monkeypatch: pytest.MonkeyPatch, proxy: str | None, expected: tuple[str, int]
) -> None:
    path = f"/api/items/{app.read('/reader')}"
    document = app.client.get(f"{path}/document").json()["id"]
    capture = f"https://web.archive.org/web/20261211000000/{SITE}/reader"
    connections: list[tuple[str, int]] = []

    def refused(address: tuple[str, int], *args: object, **kwargs: object) -> socket.socket:
        connections.append(address)
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", refused)
    monkeypatch.setenv("HTTPS_PROXY", "http://general.test:8080")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.delenv("no_proxy", raising=False)
    if proxy is None:
        monkeypatch.delenv("INFONIUM_WAYBACK_PROXY", raising=False)
    else:
        monkeypatch.setenv("INFONIUM_WAYBACK_PROXY", proxy)
    monkeypatch.setattr(api.settings, "wayback_proxy", Settings().wayback_proxy)
    for choice in [{"lookup": "closest"}, {"address": capture}]:
        reply = app.client.post(f"{path}/release", json={"document": document, **choice})
        assert reply.status_code == 409
        assert "原件已保留" in reply.json()["detail"]
        assert app.client.get(f"{path}/source").content == READER
    # A failed proxy must not cause a direct retry or change how other clients connect.
    assert connections == [expected, expected]
    assert pending_releases(app) == 0
    with pytest.raises(httpx.ConnectError):
        httpx.get("https://other.test/")
    assert connections[-1] == ("general.test", 8080)


@pytest.mark.parametrize(
    "proxy", ["127.0.0.1:7890", "socks5://host", "http://host:99999", "http://[a]"]
)
def test_invalid_wayback_proxy_is_rejected_at_startup(
    monkeypatch: pytest.MonkeyPatch, proxy: str
) -> None:
    monkeypatch.setenv("INFONIUM_WAYBACK_PROXY", proxy)
    with pytest.raises(ValidationError, match="wayback_proxy"):
        Settings()


def test_lookup_replays_only_the_exact_source_until_the_bytes_match(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/items/{app.read('/reader')}"
    revision = app.client.get(f"{path}/revisions").json()["revisions"][0]
    read = datetime.fromisoformat(revision["read"]).astimezone(UTC)
    source = f"{SITE}/reader"
    body = {"document": revision["document"], "lookup": "closest"}
    requests: list[str] = []

    def replay(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "web.archive.org"
        requests.append(request.url.path)
        if request.url.path == "/cdx/search/cdx":
            assert request.url.params["url"] == source
            assert request.url.params["closest"] == read.strftime("%Y%m%d%H%M%S")
            assert request.url.params["sort"] == "closest"
            assert request.url.params["fl"] == ",".join(CDX_FIELDS)
            return httpx.Response(
                200,
                json=[
                    CDX_FIELDS,
                    ["20261211000000", source.replace("https:", "http:"), "200", "first"],
                    ["20261211000001", source + "/other", "200", "first"],
                    ["20261211000002", source, "302", "first"],
                    ["bad", source, "200", "first"],
                    ["20261211000003", source, "200", "first"],
                    ["20261211000004", source, "200", "first"],
                    ["20261211000005", source, "200", "second"],
                    ["20261211000006", source, "200", "third"],
                ],
            )
        if "20261211000003id_" in request.url.path:
            return httpx.Response(200, content=b"X" * len(READER))
        if "20261211000005id_" in request.url.path:
            return httpx.Response(302, headers={"Location": "https://other.test/"})
        return httpx.Response(200, content=READER)

    with httpx.Client(transport=httpx.MockTransport(replay)) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        assert app.client.get(f"{path}/release", params={"document": body["document"]}).json()
        assert not requests
        for _ in range(2):
            assert app.client.post(f"{path}/release", json=body).status_code == 204
    assert requests == [
        "/cdx/search/cdx",
        f"/web/20261211000003id_/{source}",
        f"/web/20261211000005id_/{source}",
        f"/web/20261211000006id_/{source}",
    ]
    capture = f"https://web.archive.org/web/20261211000006/{source}"
    assert app.client.get(f"{path}/document").json()["archive_url"] == capture
    assert app.client.get(f"{path}/source").status_code == 404


@pytest.mark.parametrize(
    "failure", ["none", "timeout", "redirect", "invalid", "large", "different", "busy"]
)
def test_failed_lookup_keeps_the_original(
    app: App, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    path = f"/api/items/{app.read('/reader')}"
    body = {"document": app.client.get(f"{path}/document").json()["id"], "lookup": "closest"}
    requests: list[str] = []

    def replay(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if len(requests) > 1:
            if failure == "busy":
                return httpx.Response(429)
            return httpx.Response(200, content=READER + b"extra")
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout")
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://other.test/"})
        if failure == "invalid":
            return httpx.Response(200, content=b"not json")
        if failure == "large":
            return httpx.Response(200, content=b" " * 65536 + b"[]")
        if failure == "none":
            return httpx.Response(200, json=[])
        rows = [[f"2026121100000{i}", f"{SITE}/reader", "200", str(i)] for i in range(5)]
        return httpx.Response(200, json=[CDX_FIELDS, *rows])

    with httpx.Client(transport=httpx.MockTransport(replay)) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        answer = app.client.post(f"{path}/release", json=body)
        assert answer.status_code == 409
        assert "原件已保留" in answer.json()["detail"]
    assert len(requests) == {"different": 4, "busy": 2}.get(failure, 1)
    assert app.client.get(f"{path}/source").content == READER
    assert app.client.get(f"{path}/document").json().get("archive_url") is None
    assert pending_releases(app) == 0


def test_lookup_needs_an_explicit_choice_and_an_eligible_current_source(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected(request: httpx.Request) -> httpx.Response:
        pytest.fail("The source should not be sent to Wayback")

    path = f"/api/items/{app.read('/reader')}"
    query = f"/api/items/{app.read('/reader?edition=2')}"
    document = app.client.get(f"{path}/document").json()["id"]
    private = app.client.get(f"{query}/document").json()["id"]
    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        invalid: list[dict[str, str | None]] = [
            {},
            {"address": None},
            {"lookup": "closest", "address": ""},
        ]
        for fields in invalid:
            body = {"document": document, **fields}
            assert app.client.post(f"{path}/release", json=body).status_code == 422
        body = {"document": private, "lookup": "closest"}
        assert app.client.post(f"{path}/release", json=body).status_code == 409
        assert app.client.post(f"{query}/release", json=body).status_code == 409
        with as_owner(new_owner()):
            body = {"document": document, "lookup": "closest"}
            assert app.client.post(f"{path}/release", json=body).status_code == 404


def test_only_verified_archives_release_shared_files(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b"different"
    requested = []

    def replay(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, content=content)

    with httpx.Client(transport=httpx.MockTransport(replay)) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        original = app.read("/reader")
        other = app.read_page("other", READER)
        file = app.store.snapshot(sha256(READER).hexdigest())
        for item in [original, other]:
            path = f"/api/items/{item}"
            entry = app.client.get(path).json()
            document = app.client.get(f"{path}/document").json()
            source = entry["origin"]["url"]
            capture = f"https://web.archive.org/web/20261211000000/{source}"
            body = {"document": document["id"], "address": capture}
            if item == original:
                assert app.client.post(f"{path}/release", json=body).status_code == 409
                assert file.read_bytes() == READER
                content = READER
            receipt = app.client.post(f"{path}/release?receipt=true", json=body)
            assert receipt.json() == {
                "archive_url": capture,
                "released_bytes": 0 if item == original else len(READER),
            }
            verified = len(requested)
            retry = app.client.post(f"{path}/release?receipt=true", json=body)
            assert retry.json() == {"archive_url": capture, "released_bytes": 0}
            assert len(requested) == verified
            assert app.client.get(f"{path}/document").json()["archive_url"] == capture
            eligibility = app.client.get(f"{path}/release", params={"document": document["id"]})
            assert eligibility.json() is False
            assert app.client.get(f"{path}/source").status_code == 404
            if item == original:
                assert app.client.get(f"/api/items/{other}/source").content == READER
        assert not file.exists()
        assert app.client.post(f"/api/items/{original}/reading").status_code == 200
        app.settled(original)
        assert app.client.get(f"/api/items/{original}/source").content == READER
        assert requested[0] == f"https://web.archive.org/web/20261211000000id_/{SITE}/reader"


def test_other_owners_and_earlier_revisions_keep_the_file(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=READER))
    ) as replay:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(replay))
        foreign = new_owner()
        with as_owner(foreign):
            other = app.read_page("revision", READER)
        item = app.read("/reader")
        document = app.client.get(f"/api/items/{item}/document").json()
        body = {
            "document": document["id"],
            "address": f"https://web.archive.org/web/20261211000000/{SITE}/reader",
        }
        with as_owner(foreign):
            assert app.client.post(f"/api/items/{item}/release", json=body).status_code == 404
        receipt = app.client.post(f"/api/items/{item}/release?receipt=true", json=body)
        assert receipt.json()["released_bytes"] == len(READER)
        with as_owner(foreign):
            assert app.client.get(f"/api/items/{other}/source").content == READER
            app.site.pages["revision"] = READER.replace(b"Reader", b"Changed")
            assert app.client.post(f"/api/items/{other}/reading").status_code == 200
            app.settled(other)
        assert app.client.post(f"/api/items/{item}/release", json=body).status_code == 204
        assert app.store.snapshot(sha256(READER).hexdigest()).read_bytes() == READER


def test_only_the_exact_archived_bytes_can_restore_the_original(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/items/{app.read('/reader')}"
    before = app.client.get(f"{path}/document").json()
    revision = {"document": before["id"]}
    capture = f"https://web.archive.org/web/20261211000000/{SITE}/reader"
    restore = f"{path}/source/restore"
    file = app.store.snapshot(sha256(READER).hexdigest())
    requested: list[str] = []
    reply = httpx.Response(200, content=READER)

    def replay(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return reply

    with httpx.Client(transport=httpx.MockTransport(replay)) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        assert app.client.post(restore, json=revision).status_code == 409
        body = {**revision, "address": capture}
        assert app.client.post(f"{path}/release", json=body).status_code == 204
        assert app.client.post(restore, json=body).status_code == 422
        assert app.client.post(restore, json={"document": "older"}).status_code == 409
        with as_owner(new_owner()):
            assert app.client.post(restore, json=revision).status_code == 404
        assert len(requested) == 1
        work = app.left_in(app.store.work)
        for answer in (
            httpx.Response(302, headers={"Location": "https://other.test/"}),
            httpx.Response(503),
            httpx.Response(200, content=b"X" * len(READER)),
        ):
            reply = answer
            assert app.client.post(restore, json=revision).status_code == 409
            assert not file.exists()
            assert app.client.get(f"{path}/document").json()["archive_url"] == capture
            assert app.left_in(app.store.work) == work
        reply = httpx.Response(200, content=READER)
        assert app.client.post(restore, json=revision).status_code == 204
        assert app.client.get(f"{path}/source").content == READER
        assert app.client.get(f"{path}/document").json() == before
        assert app.left_in(app.store.work) == work
        assert requested == [f"https://web.archive.org/web/20261211000000id_/{SITE}/reader"] * 5


def test_restore_does_not_overwrite_a_new_reading(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = app.read_page("update", READER)
    path = f"/api/items/{item}"
    document = app.client.get(f"{path}/document").json()["id"]
    capture = f"https://web.archive.org/web/20261211000000/{SITE}/page/update"
    fetching, resume = Event(), Event()

    def replay(request: httpx.Request) -> httpx.Response:
        if not app.store.snapshot(sha256(READER).hexdigest()).exists():
            fetching.set()
            assert resume.wait(timeout=10)
        return httpx.Response(200, content=READER)

    with (
        httpx.Client(transport=httpx.MockTransport(replay)) as client,
        ThreadPoolExecutor() as pool,
    ):
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        body = {"document": document, "address": capture}
        assert app.client.post(f"{path}/release", json=body).status_code == 204
        pending = pool.submit(
            app.client.post, f"{path}/source/restore", json={"document": document}
        )
        try:
            assert fetching.wait(timeout=10)
            changed = READER.replace(b"Reader", b"Changed")
            app.site.pages["update"] = changed
            assert app.client.post(f"{path}/reading").status_code == 200
            app.settled(item)
        finally:
            resume.set()
        assert pending.result(timeout=10).status_code == 409
    assert app.client.get(f"{path}/source").content == changed
    assert not app.store.snapshot(sha256(READER).hexdigest()).exists()


@pytest.mark.parametrize("same_capture, expected", [(True, 204), (False, 409)])
def test_concurrent_release_keeps_the_first_verified_capture(
    app: App, monkeypatch: pytest.MonkeyPatch, same_capture: bool, expected: int
) -> None:
    item = app.read("/reader")
    path = f"/api/items/{item}"
    document = app.client.get(f"{path}/document").json()["id"]
    first = f"https://web.archive.org/web/20261211000000/{SITE}/reader"
    later = first if same_capture else first.replace("20261211", "20261212")
    checking, resume = Event(), Event()

    def replay(request: httpx.Request) -> httpx.Response:
        if not checking.is_set():
            checking.set()
            assert resume.wait(timeout=10)
        return httpx.Response(200, content=READER)

    def release(address: str) -> int:
        return app.client.post(
            f"{path}/release", json={"document": document, "address": address}
        ).status_code

    with (
        httpx.Client(transport=httpx.MockTransport(replay)) as client,
        ThreadPoolExecutor() as pool,
    ):
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        waiting = pool.submit(release, later)
        try:
            assert checking.wait(timeout=10)
            assert release(first) == 204
        finally:
            resume.set()
        assert waiting.result(timeout=10) == expected
    assert app.client.get(f"{path}/document").json()["archive_url"] == first


@pytest.mark.parametrize("lookup", [False, True])
@pytest.mark.parametrize(
    ("replace_item", "second"),
    [
        pytest.param(False, READER.replace(b"Reader", b"Changed"), id="new revision"),
        pytest.param(True, READER + b"<!--new copy-->", id="new item with changed bytes"),
        pytest.param(True, READER, id="new item with identical bytes"),
    ],
)
def test_menu_eligibility_and_rereading_during_verification(
    app: App, monkeypatch: pytest.MonkeyPatch, replace_item: bool, second: bytes, lookup: bool
) -> None:
    item = app.read_page("editions", READER)
    path = f"/api/items/{item}"
    old = app.client.get(f"{path}/document").json()["id"]
    capture = f"https://web.archive.org/web/20261211000000/{SITE}/page/editions"
    release = f"{path}/release"
    checked, resume = Event(), Event()

    def replay(request: httpx.Request) -> httpx.Response:
        checked.set()
        assert resume.wait(timeout=10)
        if request.url.path == "/cdx/search/cdx":
            row = ["20261211000000", f"{SITE}/page/editions", "200", "first"]
            return httpx.Response(200, json=[CDX_FIELDS, row])
        return httpx.Response(200, content=READER)

    assert app.client.get(release, params={"document": old}).json() is True
    with (
        httpx.Client(transport=httpx.MockTransport(replay)) as client,
        ThreadPoolExecutor() as pool,
    ):
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        choice = {"lookup": "closest"} if lookup else {"address": capture}
        waiting = pool.submit(app.client.post, release, json={"document": old, **choice})
        try:
            assert checked.wait(timeout=10)
            if replace_item:
                # An edit outside the extracted text can leave the document id unchanged.
                assert app.client.put(f"{path}/trash").status_code == 200
                assert app.client.delete(path).status_code == 204
                assert app.read_page("editions", second) == item
                assert app.client.get(f"{path}/document").json()["id"] == old
            else:
                app.site.pages["editions"] = second
                assert app.client.post(f"{path}/reading").status_code == 200
                app.settled(item)
        finally:
            resume.set()
        assert waiting.result(timeout=10).status_code == 409
    assert app.client.get(release, params={"document": old}).json() is replace_item
    assert app.client.get(f"{path}/document").json().get("archive_url") is None
    other = app.read_page("shared", second)
    assert app.client.put(f"/api/items/{other}/trash").status_code == 200
    assert app.client.delete(f"/api/items/{other}").status_code == 204
    assert app.client.get(f"{path}/source").content == second
    query = app.read("/reader?edition=2")
    query_doc = app.client.get(f"/api/items/{query}/document").json()["id"]
    assert (
        app.client.get(f"/api/items/{query}/release", params={"document": query_doc}).json()
        is False
    )


def pending_releases(app: App) -> int:
    with app.store.every_owner() as every_owner:
        return len(releases_left(every_owner))


@pytest.mark.parametrize("matches", [True, False])
@pytest.mark.parametrize("shared", [True, False])
def test_retry_checks_files_left_by_earlier_versions(
    app: App, monkeypatch: pytest.MonkeyPatch, matches: bool, shared: bool
) -> None:
    source = READER if matches else READER + b"<!--new copy-->"
    item = app.read_page("legacy", source)
    capture = f"https://web.archive.org/web/20261211000000/{SITE}/page/legacy"
    with app.store.write_transaction(LOCAL_OWNER) as transaction:
        library = Library(transaction)
        document = library.holding(item).document
        library.record_release(document, capture)
    snapshot = app.store.snapshot(document.snapshot)
    if shared:
        other = app.read_page("shared", source)
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=READER))
    ) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        response = app.client.post(
            f"/api/items/{item}/release", json={"document": document.id, "address": capture}
        )
    assert response.status_code == (204 if matches else 409)
    if shared:
        assert app.client.get(f"/api/items/{other}/source").content == source
        assert app.client.put(f"/api/items/{other}/trash").status_code == 200
        assert app.client.delete(f"/api/items/{other}").status_code == 204
    api.deletion().release_left()
    assert snapshot.exists() is not matches
    assert pending_releases(app) == 0


@pytest.mark.parametrize("recovery", ["retry", "restart", "reread", "shared"])
def test_unlink_failure_leaves_one_recoverable_release(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    app = start_app()
    item = app.read("/reader")
    path = f"/api/items/{item}"
    snapshot = app.store.snapshot(sha256(READER).hexdigest())
    capture = f"https://web.archive.org/web/20261211000000/{SITE}/reader"
    body = {"document": app.client.get(f"{path}/document").json()["id"], "address": capture}
    unlink = Path.unlink
    requests = []

    def denied(file: Path, missing_ok: bool = False) -> None:
        if file == snapshot:
            raise PermissionError("temporary filesystem failure")
        unlink(file, missing_ok=missing_ok)

    def replay(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=READER)

    with httpx.Client(transport=httpx.MockTransport(replay)) as client:
        monkeypatch.setattr(wayback, "archive_client", lambda proxy: nullcontext(client))
        with monkeypatch.context() as blocked:
            blocked.setattr(Path, "unlink", denied)
            for _ in range(2):
                assert app.client.post(f"{path}/release", json=body).status_code == 409
                assert pending_releases(app) == 1
                assert snapshot.exists()
                assert app.client.get(f"{path}/document").json()["archive_url"] == capture
        if recovery == "retry":
            assert app.client.post(f"{path}/release", json=body).status_code == 204
        elif recovery == "restart":
            app.stop()
            app = start_app()
            deadline = time.monotonic() + 10
            while pending_releases(app) and time.monotonic() < deadline:
                time.sleep(0.02)
        else:
            if recovery == "reread":
                assert app.client.post(f"{path}/reading").status_code == 200
                app.settled(item)
                kept = item
            else:
                kept = app.read_page("shared", READER)
            api.deletion().release_left()
            assert app.client.get(f"/api/items/{kept}/source").content == READER
        assert len(requests) == 1
        assert pending_releases(app) == 0
        assert snapshot.exists() is (recovery in {"reread", "shared"})
