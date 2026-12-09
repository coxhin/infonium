from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

import filelock
import httpx2
import pytest

from infonium import api
from infonium.library import (
    CUT_OFF,
    LOCAL_OWNER,
    READING_STARTS,
    FirstUnderway,
    Item,
    LibraryStore,
    Link,
    Unread,
    item_identity,
)
from tests.model_standin import STANDIN_MODEL
from tests.pdf_engine_standin import PDF_DATA
from tests.service import OVERVIEW, READER, SITE, App, article, stand

# The smallest file that is a picture by its bytes.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"
)


def test_a_link_is_read_into_its_document_source_and_digest(app: App) -> None:
    first = app.link(f"{SITE}/reader").json()
    assert stand(first) == "unread/underway" and first["reading"]["attempt"]["starts"] == 0, (
        f"a link did not come back at once, unread with its reading waiting: {first['reading']}"
    )
    read = app.settled(first["id"])
    assert stand(read) == "read/settled" and read["reading"]["title"] == "Reader fixture", (
        f"a page was not read and called by its title: {read['reading']}"
    )
    document = app.client.get(f"/api/items/{first['id']}/document").json()
    assert document["id"] == read["reading"]["document"], "the item names another document"
    assert all(block["places"] == [] for block in document["blocks"]), "a web block has places"
    source = app.client.get(f"/api/items/{first['id']}/source")
    assert source.content == READER, "the source served is not the page that was read"
    assert source.headers["content-type"].startswith("text/html"), "the source is of another kind"
    assert source.headers["content-security-policy"] == "sandbox", "the source is not inert"
    assert source.headers["x-content-type-options"] == "nosniff", "the source may be sniffed"
    part = app.client.get(f"/api/items/{first['id']}/source", headers={"Range": "bytes=10-19"})
    assert (part.status_code, part.content) == (206, READER[10:20]), "a part was not served"


def test_a_digest_keeps_the_citations_found_in_the_document(app: App) -> None:
    item_id = app.link(f"{SITE}/reader").json()["id"]
    app.settled(item_id)
    blocks = app.client.get(f"/api/items/{item_id}/document").json()["blocks"]
    digest = app.client.post(f"/api/items/{item_id}/digest", json=OVERVIEW).json()
    quoted, misnumbered, made_up = digest["sections"][0]["statements"]
    [anchor] = quoted["anchors"]
    assert (
        blocks[anchor["block_number"]]["text"][anchor["start"] : anchor["end"]] == (anchor["quote"])
    ), "an anchor's range does not hold its quote"
    assert [found["block_number"] for found in misnumbered["anchors"]] == [
        anchor["block_number"]
    ], "a quote cited under another block's number was not found in its own block"
    assert made_up["anchors"] == [], "a quote found nowhere in the document was kept"
    assert digest["model"] == STANDIN_MODEL, "the digest does not name the model that wrote it"


def test_the_same_page_given_again_is_the_same_item_document_and_digest(app: App) -> None:
    first = app.link(f"{SITE}/reader").json()
    read = app.settled(first["id"])
    digest = app.client.post(f"/api/items/{first['id']}/digest", json=OVERVIEW).json()
    again = app.link(f"{SITE}/reader#some-section").json()
    reread = app.settled(again["id"])
    kept = app.client.get(f"/api/items/{first['id']}/digests").json()
    assert again["id"] == first["id"], "the page given with a fragment became another item"
    assert reread["reading"] == read["reading"], "reading the same page again changed it"
    assert (kept, len(app.model.asked())) == ([digest], 1), "the digest was not kept as written"


def test_an_address_imported_many_times_at_once_is_fetched_once(app: App) -> None:
    paths = [f"/counted/page{number}" for number in range(8)]
    with ThreadPoolExecutor(max_workers=16) as pool:
        answers = list(pool.map(lambda path: app.link(f"{SITE}{path}").json(), paths + paths))
    ends = [app.settled(answer["id"]) for answer in answers]
    assert {stand(end) for end in ends} == {"read/settled"}, "an import at once was not read"
    assert [app.site.hits[path] for path in paths] == [1] * len(paths), (
        "an address imported twice at once was fetched more than once"
    )


def test_a_file_uploaded_many_times_at_once_is_read_once(app: App) -> None:
    contents = [article(f"Upload {number}") for number in range(8)]
    with ThreadPoolExecutor(max_workers=16) as pool:
        answers = list(
            pool.map(
                lambda numbered: app.upload(f"upload{numbered[0] % 8}.html", numbered[1]).json(),
                enumerate(contents + contents),
            )
        )
    ends = [app.settled(answer["id"]) for answer in answers]
    assert len({answer["id"] for answer in answers}) == len(contents), "a file became two items"
    assert {stand(end) for end in ends} == {"read/settled"}, "an upload at once was not read"
    assert app.left_in(app.store.uploads) == [], "an upload was left waiting"


def test_a_reread_that_fails_keeps_the_document_and_digest(app: App) -> None:
    item_id = app.link(f"{SITE}/flaky").json()["id"]
    good = app.settled(item_id)
    digest = app.client.post(f"/api/items/{item_id}/digest", json=OVERVIEW).json()
    app.link(f"{SITE}/flaky")
    bad = app.settled(item_id)
    assert stand(bad) == "read/failed", f"a failed reread did not end failed: {bad['reading']}"
    assert bad["reading"]["attempt"]["reason"] == f"{SITE}/flaky answered 404 Not Found", (
        "a failed reread does not give the site's answer as its reason"
    )
    assert (bad["reading"]["title"], bad["reading"]["document"]) == (
        good["reading"]["title"],
        good["reading"]["document"],
    ), "a failed reread lost the document read before"
    still = app.client.get(f"/api/items/{item_id}/document")
    kept = app.client.get(f"/api/items/{item_id}/digests").json()
    assert still.status_code == 200, "the document read before is no longer served"
    assert (kept, len(app.model.asked())) == ([digest], 1), "a failed reread changed the digest"


def test_a_link_never_read_ends_failed_without_a_document(app: App) -> None:
    item_id = app.link(f"{SITE}/no-such-page").json()["id"]
    failed = app.settled(item_id)
    assert stand(failed) == "unread/failed", f"a missing page did not fail: {failed['reading']}"
    assert (
        failed["reading"]["attempt"]["reason"] == f"{SITE}/no-such-page answered 404 Not Found"
    ), "a missing page does not give the site's answer as the reason"
    assert app.client.get(f"/api/items/{item_id}/document").status_code == 404, (
        "an item that was never read has a document"
    )
    assert app.client.get(f"/api/items/{item_id}/source").status_code == 404, (
        "an item that was never read has a source"
    )
    assert app.client.get(f"/api/items/{'0' * 64}").status_code == 404, "an unknown item exists"


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("picture.png", PNG, "infonium cannot read picture.png: image/png"),
        (
            "talk.mp3",
            b"<MPD><BaseURL>http://127.0.0.1:1/inner.m4a</BaseURL></MPD>",
            "infonium cannot read talk.mp3: application/octet-stream",
        ),
        (
            "notes.bin",
            bytes(range(256)) * 16,
            "infonium cannot read notes.bin: application/octet-stream",
        ),
        ("notes", bytes(range(256)) * 16, "infonium cannot read notes: application/octet-stream"),
    ],
)
def test_an_upload_is_taken_for_what_its_bytes_are(
    app: App, name: str, content: bytes, reason: str
) -> None:
    ended = app.settled(app.upload(name, content).json()["id"])
    assert ended["reading"]["attempt"].get("reason") == reason, (
        f"{name} was not taken for what its bytes are: {ended['reading']}"
    )
    assert app.left_in(app.store.uploads) == [], "a failed upload's waiting copy was kept"


def test_an_upload_is_named_by_its_file_name_alone(app: App) -> None:
    nameless = app.client.post("/api/items/upload", files={"file": ("/", READER, "text/html")})
    assert nameless.status_code == 400, "an upload without a name was taken"
    named = app.upload("../../etc/saved page.html", READER).json()
    assert named["origin"] == {"kind": "upload", "name": "saved page.html"}, (
        "an upload was named by more than its file name"
    )
    assert stand(app.settled(named["id"])) == "read/settled", "a saved page was not read"


@pytest.mark.parametrize(
    ("path", "title"), [("xhtml", "Xhtml fixture"), ("untyped", "Untyped fixture")]
)
def test_a_page_served_as_xhtml_or_untyped_is_read_as_a_page(
    app: App, path: str, title: str
) -> None:
    ended = app.settled(app.link(f"{SITE}/{path}").json()["id"])
    assert (stand(ended), ended["reading"].get("title")) == ("read/settled", title), (
        f"a page served as {path} was not read as a page: {ended['reading']}"
    )


def test_a_page_of_another_site_may_not_change_the_library(app: App) -> None:
    crossed = app.upload("crossed.html", READER, **{"Sec-Fetch-Site": "cross-site"})
    beside = app.link(f"{SITE}/reader", **{"Sec-Fetch-Site": "same-site"})
    elsewhere = app.link(f"{SITE}/reader", Origin="http://elsewhere.test:8000")
    assert [crossed.status_code, beside.status_code, elsewhere.status_code] == [403] * 3, (
        "a request of another site changed the library"
    )
    assert app.client.get("/api/items").json() == [], "a refused request left an item"
    own = app.link(f"{SITE}/reader", **{"Sec-Fetch-Site": "same-origin"})
    here = app.link(f"{SITE}/xhtml", Origin="http://testserver")
    assert [own.status_code, here.status_code] == [200] * 2, "infonium's own page was refused"
    app.settled(own.json()["id"])
    app.settled(here.json()["id"])


# How a browser tells, by Fetch Metadata, what a page asks of infonium: a link followed and a
# frame opened are navigations, which open a page; a picture, a stylesheet and a script's fetch
# are not, nor is what a page puts in a plugin's place, though the browser navigates to it.
OPENED = {
    "a link followed": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
    "a frame opened": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"},
}
ASKED = {
    "a picture": {"Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"},
    "a stylesheet": {"Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "style"},
    "a script's fetch": {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
    "an embed": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "embed"},
    "an object": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "object"},
    "a request that tells no more": {},
}
OTHER_SITES = ("cross-site", "same-site")
OWN_SITES = ("same-origin", "none")
ASKING_METHODS = ("GET", "HEAD", "OPTIONS")


def is_refused_as_another_sites(answer: httpx2.Response) -> bool:
    # An answer to HEAD has no body to name the refusal by.
    told = answer.request.method == "HEAD" or answer.json()["detail"] == api.OTHER_SITE
    return answer.status_code == HTTPStatus.FORBIDDEN and told


def test_a_page_of_another_site_asks_nothing_of_infonium_but_to_open_a_page(app: App) -> None:
    for site in OTHER_SITES:
        for opened, told in OPENED.items():
            answer = app.client.get("/api/items", headers={"Sec-Fetch-Site": site, **told})
            assert answer.status_code == HTTPStatus.OK, f"{opened} from a {site} page was refused"
        for asked, told in ASKED.items():
            for method in ASKING_METHODS:
                headers = {"Sec-Fetch-Site": site, **told}
                answer = app.client.request(method, "/api/items", headers=headers)
                assert is_refused_as_another_sites(answer), (
                    f"{asked} of a {site} page by {method} was answered {answer.status_code}"
                )
    for site in OWN_SITES:
        for asked, told in (OPENED | ASKED).items():
            answer = app.client.get("/api/items", headers={"Sec-Fetch-Site": site, **told})
            assert answer.status_code == HTTPStatus.OK, f"{asked} of a {site} page was refused"
    assert app.client.get("/api/items").status_code == HTTPStatus.OK, (
        "a client that tells no site was refused"
    )


# Origins a browser may name where it tells no site, as it does not over plain HTTP to a named
# host: another host's, and one that cannot be read as any host's.
ORIGINS_ELSEWHERE = ("http://elsewhere.test:8000", "http://[::1")


@pytest.mark.parametrize("origin", ORIGINS_ELSEWHERE)
def test_where_no_site_is_told_another_origin_is_refused_only_what_would_change_the_library(
    app: App, origin: str
) -> None:
    read = app.client.get("/api/items", headers={"Origin": origin})
    assert read.status_code == HTTPStatus.OK, (
        f"a GET of a page of {origin} that tells no site was answered {read.status_code}"
    )
    sent = app.link(f"{SITE}/reader", Origin=origin)
    assert is_refused_as_another_sites(sent), (
        f"a POST of a page of {origin} that tells no site was answered {sent.status_code}"
    )
    assert app.client.get("/api/items").json() == [], "a refused request left an item"


def test_a_kept_page_is_opened_by_its_pass_whatever_page_asks_for_it(app: App) -> None:
    item_id = app.read("/reader")
    blocks = app.client.get(
        f"/api/items/{item_id}/page/blocks", params={"origin": "http://testserver"}
    ).json()
    opened = urlsplit(blocks["address"])
    page = f"{opened.path}?{opened.query}"
    for site in OTHER_SITES:
        for asked, told in (OPENED | ASKED).items():
            headers = {"Sec-Fetch-Site": site, **told}
            for method in api.PAGE_METHODS:
                answer = app.client.request(method, page, headers=headers)
                assert answer.status_code == HTTPStatus.OK, (
                    f"{asked} of the kept page by {method} from a {site} page was refused"
                )
            sent = app.client.post(page, headers=headers)
            assert is_refused_as_another_sites(sent), (
                f"{asked} that posts to the kept page from a {site} page was not refused"
            )


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("endless", "takes longer than infonium waits"),
        ("flood", "holds more than infonium fetches"),
    ],
)
def test_a_fetch_without_end_is_given_up(app: App, path: str, reason: str) -> None:
    ended = app.settled(app.link(f"{SITE}/{path}").json()["id"])
    assert ended["reading"]["attempt"].get("reason") == f"{SITE}/{path} {reason}", (
        f"a fetch without end was not given up: {ended['reading']}"
    )
    assert app.left_in(app.store.work) == [], "a reading left files in the work folder"


def test_a_pdf_upload_is_read_with_its_places(app: App) -> None:
    pdf = (PDF_DATA / "samples" / "trap.pdf").read_bytes()
    ended = app.settled(app.upload("trap.pdf", pdf).json()["id"])
    assert stand(ended) == "read/settled", f"a PDF was not read: {ended['reading']}"
    blocks = app.client.get(f"/api/items/{ended['id']}/document").json()["blocks"]
    assert blocks and all(
        block["places"] and {place["kind"] for place in block["places"]} == {"page"}
        for block in blocks
    ), "a block of a PDF has no place on a page"
    source = app.client.get(f"/api/items/{ended['id']}/source")
    assert (source.content, source.headers["content-type"]) == (pdf, "application/pdf"), (
        "the source of a PDF is not served as the file uploaded"
    )


def test_a_second_service_on_the_same_library_stops(app: App, tmp_path: Path) -> None:
    with pytest.raises(filelock.Timeout):
        LibraryStore(tmp_path / "data")


def test_readings_cut_off_begin_again_until_they_are_given_up(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    store = LibraryStore(tmp_path / "data")
    urls = [f"{SITE}/counted/cut{starts}" for starts in range(READING_STARTS + 1)]
    with store.library(LOCAL_OWNER) as library:
        for starts, url in enumerate(urls):
            library.keep_item(
                Item(
                    id=item_identity(LOCAL_OWNER, url),
                    origin=Link(url=url),
                    added=datetime.now(UTC),
                    reading=Unread(attempt=FirstUnderway(starts=starts)),
                )
            )
    (store.work / "leftover").mkdir()
    (store.uploads / "stray").write_bytes(b"left by a service that stopped")
    store.lock.release()
    started = start_app()
    ends = [started.settled(item_identity(LOCAL_OWNER, url)) for url in urls]
    assert [stand(end) for end in ends[:-1]] == ["read/settled"] * READING_STARTS, (
        "a reading cut off fewer times than allowed was not read again"
    )
    assert ends[-1]["reading"]["attempt"] == {
        "kind": "failed",
        "reason": CUT_OFF.format(starts=READING_STARTS),
    }, "a reading cut off as often as allowed was not given up with the reason"
    assert started.left_in(started.store.work) == [], "the work folder was not cleared at start"
    assert started.left_in(started.store.uploads) == [], "a stray upload was kept at start"
