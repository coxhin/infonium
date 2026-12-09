import re
from http import HTTPStatus
from urllib.parse import urlsplit

import httpx2
import pytest
from pydantic import ValidationError

from infonium import api
from infonium.settings import Settings
from tests.service import App

# A host of its own that serves kept pages (INFONIUM_PAGE_ORIGIN): there the page route alone is
# answered, and the app's own host does not answer it.
PAGE_ORIGIN = "https://orig.infonium.test"
PAGE_HOST = "orig.infonium.test"
APP_ORIGIN = "http://testserver"
PATH_PARAMETER = re.compile(r"\{[^}]*\}")


@pytest.fixture
def apart(app: App, monkeypatch: pytest.MonkeyPatch) -> App:
    monkeypatch.setattr(api.settings, "page_origin", PAGE_ORIGIN)
    return app


def page_address(app: App, item_id: str) -> str:
    placing = app.client.get(
        f"/api/items/{item_id}/page/blocks", params={"origin": APP_ORIGIN}
    ).json()
    address: str = placing["address"]
    return address


def is_not_here(answer: httpx2.Response) -> bool:
    return answer.status_code == HTTPStatus.NOT_FOUND and answer.json()["detail"] == api.NOT_HERE


def test_the_page_host_answers_the_page_alone_and_the_apps_host_does_not(apart: App) -> None:
    item_id = apart.read("/reader")
    address = page_address(apart, item_id)
    served_at = urlsplit(address)
    assert f"{served_at.scheme}://{served_at.netloc}" == PAGE_ORIGIN, (
        f"the page's address is not on the page host: {address}"
    )
    on_page_host = {"host": PAGE_HOST}
    opened = f"{served_at.path}?{served_at.query}"
    page = apart.client.get(opened, headers=on_page_host)
    assert page.status_code == HTTPStatus.OK, "the page host refused the page"
    head = apart.client.head(opened, headers=on_page_host)
    assert head.status_code == HTTPStatus.OK, "the page host refused HEAD of the page"
    assert is_not_here(apart.client.get(opened)), "the app's host serves a kept page"
    routes = sorted(
        (method.upper(), path)
        for path, operations in api.app.openapi()["paths"].items()
        for method in operations
    )
    others = [(method, path) for method, path in routes if path != api.PAGE_PATH]
    asked = [
        *((method, PATH_PARAMETER.sub("1", path)) for method, path in others),
        ("POST", api.PAGE_PATH.format(item_id=item_id)),
        ("GET", "/"),
        ("GET", "/index.html"),
        ("GET", "/api/no-such-route"),
        ("GET", api.SESSION_PATH),
    ]
    for method, path in asked:
        answer = apart.client.request(method, path, headers=on_page_host)
        assert is_not_here(answer), (
            f"the page host answered {method} {path} with {answer.status_code} {answer.text[:200]}"
        )
    assert apart.client.get("/api/items").status_code == HTTPStatus.OK, (
        "the app's host no longer answers the app"
    )


def spellings(host: str) -> list[str]:
    # A host told by its name, as a browser keeps cookies: in either case, with the trailing dot
    # that names the same host, and with any port, the scheme's own among them.
    return [host.upper(), f"{host}.", f"{host}:443", f"{host}:80", f"{host}.:8443"]


@pytest.mark.parametrize("named", spellings(PAGE_HOST))
def test_the_page_host_is_told_by_its_name_however_a_request_spells_it(
    apart: App, named: str
) -> None:
    item_id = apart.read("/reader")
    served_at = urlsplit(page_address(apart, item_id))
    on_page_host = {"host": named}
    page = apart.client.get(f"{served_at.path}?{served_at.query}", headers=on_page_host)
    assert page.status_code == HTTPStatus.OK, f"the page host named {named} refused the page"
    for path in ("/api/items", api.SESSION_PATH, "/"):
        answer = apart.client.get(path, headers=on_page_host)
        assert is_not_here(answer), (
            f"the page host named {named} answered {path} with {answer.status_code}"
        )


@pytest.mark.parametrize("named", ["127.0.0.1:9977", "127.0.0.1", "127.0.0.1:80"])
def test_a_page_host_given_with_a_port_is_told_by_its_name_alone(
    app: App, monkeypatch: pytest.MonkeyPatch, named: str
) -> None:
    monkeypatch.setattr(api.settings, "page_origin", "http://127.0.0.1:9977")
    item_id = app.read("/reader")
    served_at = urlsplit(page_address(app, item_id))
    on_page_host = {"host": named}
    page = app.client.get(f"{served_at.path}?{served_at.query}", headers=on_page_host)
    assert page.status_code == HTTPStatus.OK, f"the page host named {named} refused the page"
    answer = app.client.get("/api/items", headers=on_page_host)
    assert is_not_here(answer), f"the page host named {named} answered the app"


@pytest.mark.parametrize("named", spellings(urlsplit(APP_ORIGIN).netloc))
def test_the_apps_host_is_told_by_its_name_however_a_request_spells_it(
    apart: App, named: str
) -> None:
    item_id = apart.read("/reader")
    served_at = urlsplit(page_address(apart, item_id))
    on_apps_host = {"host": named}
    page = apart.client.get(f"{served_at.path}?{served_at.query}", headers=on_apps_host)
    assert is_not_here(page), f"the app's host named {named} served a kept page"
    items = apart.client.get("/api/items", headers=on_apps_host)
    assert items.status_code == HTTPStatus.OK, f"the app's host named {named} refused the app"


@pytest.mark.parametrize(
    ("given", "taken"),
    [
        ("https://orig.example.com", "https://orig.example.com"),
        ("https://ORIG.example.com:443/", "https://orig.example.com"),
        ("http://127.0.0.1:5891", "http://127.0.0.1:5891"),
    ],
)
def test_the_page_host_is_taken_as_the_origin_a_browser_names_it(given: str, taken: str) -> None:
    assert Settings(page_origin=given).page_origin == taken


@pytest.mark.parametrize(
    "given",
    [
        "orig.example.com",
        "ftp://orig.example.com",
        "https://orig.example.com/pages",
        "https://orig.example.com?q",
        "https://user@orig.example.com",
        "https://orig.example.com:0",
    ],
)
def test_the_service_does_not_start_with_a_page_host_that_is_no_origin(given: str) -> None:
    with pytest.raises(ValidationError, match="origin of a web site"):
        Settings(page_origin=given)
