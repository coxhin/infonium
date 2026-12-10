from hashlib import sha256

import httpx
import pytest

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
            assert app.client.get(f"{path}/document").json()["archive_url"] == capture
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
