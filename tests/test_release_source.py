import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Event

import httpx
import pytest

from infonium import api
from infonium.deletion import releases_left
from infonium.library import LOCAL_OWNER, Library
from tests.service import READER, SITE, App, as_owner, new_owner


def test_only_verified_archives_release_shared_files(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b"different"
    requested = []

    def replay(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, content=content)

    with httpx.Client(transport=httpx.MockTransport(replay)) as client:
        monkeypatch.setattr(httpx, "stream", client.stream)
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
            assert app.client.post(f"{path}/release", json=body).status_code == 204
            verified = len(requested)
            assert app.client.post(f"{path}/release", json=body).status_code == 204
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
        monkeypatch.setattr(httpx, "stream", replay.stream)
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
        assert app.client.post(f"/api/items/{item}/release", json=body).status_code == 204
        with as_owner(foreign):
            assert app.client.get(f"/api/items/{other}/source").content == READER
            app.site.pages["revision"] = READER.replace(b"Reader", b"Changed")
            assert app.client.post(f"/api/items/{other}/reading").status_code == 200
            app.settled(other)
        assert app.client.post(f"/api/items/{item}/release", json=body).status_code == 204
        assert app.store.snapshot(sha256(READER).hexdigest()).read_bytes() == READER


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
        monkeypatch.setattr(httpx, "stream", client.stream)
        waiting = pool.submit(release, later)
        try:
            assert checking.wait(timeout=10)
            assert release(first) == 204
        finally:
            resume.set()
        assert waiting.result(timeout=10) == expected
    assert app.client.get(f"{path}/document").json()["archive_url"] == first


@pytest.mark.parametrize(
    ("replace_item", "second"),
    [
        pytest.param(False, READER.replace(b"Reader", b"Changed"), id="new revision"),
        pytest.param(True, READER + b"<!--new copy-->", id="new item with changed bytes"),
        pytest.param(True, READER, id="new item with identical bytes"),
    ],
)
def test_menu_eligibility_and_rereading_during_verification(
    app: App, monkeypatch: pytest.MonkeyPatch, replace_item: bool, second: bytes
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
        return httpx.Response(200, content=READER)

    assert app.client.get(release, params={"document": old}).json() is True
    with (
        httpx.Client(transport=httpx.MockTransport(replay)) as client,
        ThreadPoolExecutor() as pool,
    ):
        monkeypatch.setattr(httpx, "stream", client.stream)
        waiting = pool.submit(app.client.post, release, json={"document": old, "address": capture})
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
        monkeypatch.setattr(httpx, "stream", client.stream)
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
        monkeypatch.setattr(httpx, "stream", client.stream)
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
