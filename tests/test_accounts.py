import json
import re
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http import HTTPStatus
from pathlib import Path
from statistics import median
from threading import Event, Lock
from typing import Any

import httpx2
import pytest
import sqlalchemy
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from infonium import api, plugin_auth
from infonium.accounts import console
from infonium.accounts.account import (
    MOST_PASSWORD_CHARACTERS,
    PASSWORDS,
    Accounts,
    AccountStore,
    proven,
)
from infonium.accounts.invite import InviteDraft
from infonium.accounts.refusal import RefusalKind
from infonium.accounts.session import (
    SECURE_SESSION_COOKIE,
    SESSION_COOKIE,
    SESSION_LASTS,
    Sessions,
    session_table,
)
from infonium.accounts.throttle import (
    FAILURE_WINDOW,
    FAILURES_HELD_BACK,
    UNDER_WAY,
    UNDER_WAY_SECONDS,
    Throttle,
)
from infonium.library import LOCAL_OWNER, timestamp_text
from infonium.reasons import MODEL_ENDPOINT
from tests.conversation import answered_turn, asking
from tests.feed_standin import Clock, FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER
from tests.model_standin import MODEL_HOST, Rejection
from tests.notebook import passage, refusal
from tests.service import OVERVIEW, SITE, App, article, keep_sources
from tests.subscribing import served_feed, subscribed
from tests.test_chat import conversation_path, says
from tests.test_pictures import PNG, drawing, name_of, pictured_page
from tests.test_preferences import defaults

# The service with accounts on: who may ask what, whose library each request reaches, and how
# sessions, invite codes and the admin's commands behave.
SESSION = "/api/session"
ACCOUNTS = "/api/accounts"
INVITES = "/api/invites"
PASSWORD_CHANGE = "/api/account/password"
ADMIN = "admin"
PASSWORD = "a ferry at nine"
NEW_PASSWORD = "a ferry at half past eight"
WRONG_PASSWORD = "a ferry at noon"
# The addresses browsers ask from, as the service counts failed attempts by them.
HERE = ("192.0.2.1", 50000)
THERE = ("192.0.2.2", 50000)
PATH_PARAMETER = re.compile(r"\{[^}]*\}")
# A path the server may be told it is served under, which the router takes off the paths.
ROOT_PATH = "/prefix"
# What sets a letter of ASCII apart from its fullwidth form, which NFKC makes it again.
FULLWIDTH_OFFSET = 0xFEE0
# Twice as long at most: a wrong name refused without proving a password takes a tenth of the
# time of one that proves it.
ALIKE_TIMES = 2.0
# How many browsers sign in at once with a wrong password, and how long the proofs that begin
# wait for the others' answers at most.
BURST = 40
BURST_WAIT_SECONDS = 20.0
POLL_SECONDS = 0.01
# How many browsers sign in at once with the right password, and how many times in a row one
# signs in while the library cannot be written.
TOGETHER = 12
IN_A_ROW = FAILURES_HELD_BACK + 2


class Served:
    # The service with accounts on, the store of its accounts, the clock its throttle reads, and
    # the admin's account, made before the service started as `infonium account add` makes it.
    def __init__(self, app: App, store: AccountStore, clock: Clock) -> None:
        self.app = app
        self.store = store
        self.clock = clock

    def browser(self, address: tuple[str, int] = HERE) -> TestClient:
        # Another browser of the same service, with cookies of its own.
        return TestClient(api.app, client=address)

    def code(self, made: datetime, days: int = InviteDraft().days) -> str:
        return self.store.make_invite(LOCAL_OWNER, InviteDraft(days=days), made).code


@pytest.fixture
def served(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Served]:
    monkeypatch.setattr(api.settings, "accounts", True)
    store = AccountStore(tmp_path / DATA_FOLDER)
    monkeypatch.setattr(api, "account_store", lambda: store)
    clock = Clock(datetime.now(UTC))
    throttle = Throttle(clock=clock)
    monkeypatch.setattr(api, "throttle", lambda: throttle)
    store.add(ADMIN, PASSWORD, datetime.now(UTC))
    yield Served(start_app(poller=feeds.poller), store, clock)
    store.close()


def signing_in(client: TestClient, name: str, password: str) -> httpx2.Response:
    return client.post(SESSION, json={"name": name, "password": password})


def signed_in(client: TestClient, name: str, password: str = PASSWORD) -> dict[str, Any]:
    answer = signing_in(client, name, password)
    assert answer.status_code == HTTPStatus.OK, f"{name} could not sign in: {answer.text}"
    account: dict[str, Any] = answer.json()
    return account


def registering(
    client: TestClient, code: str, name: str, password: str = PASSWORD, language: str = "zh"
) -> httpx2.Response:
    registration = {
        "invite": code,
        "name": name,
        "password": password,
        "interface_language": language,
    }
    return client.post(ACCOUNTS, json=registration)


def registered(client: TestClient, code: str, name: str) -> dict[str, Any]:
    answer = registering(client, code, name)
    assert answer.status_code == HTTPStatus.OK, f"{name} could not register: {answer.text}"
    account: dict[str, Any] = answer.json()
    return account


def fullwidth(name: str) -> str:
    return "".join(chr(ord(letter) + FULLWIDTH_OFFSET) for letter in name)


def is_refused(answer: httpx2.Response, status: HTTPStatus, kind: RefusalKind) -> bool:
    return answer.status_code == status and answer.json()["kind"] == kind


def kept_sessions(served: Served) -> list[tuple[str, str]]:
    # The sessions the library keeps, by their tokens' hashes and their owners.
    with served.store.transaction() as connection:
        rows = connection.execute(sqlalchemy.select(session_table.c.token, session_table.c.owner))
        return sorted((token, owner) for token, owner in rows)


def last_used(served: Served, token: str, at: datetime) -> None:
    with served.store.transaction() as connection:
        connection.execute(
            sqlalchemy.update(session_table)
            .where(session_table.c.token == sha256(token.encode()).hexdigest())
            .values(used=timestamp_text(at))
        )


def test_every_route_requires_its_own_credentials_and_refuses_other_sites(
    served: Served,
) -> None:
    browser = served.browser()
    # Every route the app serves, as its own description of them lists them, those of the
    # routers it includes too.
    routes = sorted(
        (method.upper(), path)
        for path, operations in api.app.openapi()["paths"].items()
        for method in operations
    )
    assert {path for _, path in routes} >= {"/api/models", "/api/subscriptions", INVITES}, (
        f"the walk of the app's routes missed some: {routes}"
    )
    for method, path in routes:
        answer = browser.request(method, PATH_PARAMETER.sub("1", path))
        if (method, path) in plugin_auth.RESOURCE_SCOPES:
            assert answer.status_code == HTTPStatus.UNAUTHORIZED
            continue
        closed = is_refused(answer, HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN)
        # A kept page is opened by the pass in its address alone.
        by_pass = path == api.PAGE_PATH and method in api.PAGE_METHODS
        assert closed != ((method, path) in api.OPEN_REQUESTS or by_pass), (
            f"{method} {path} without a session was answered {answer.status_code} {answer.text}"
        )
    for method, path in (
        ("POST", "/api/items/1/page"),
        ("DELETE", "/api/items/1/page"),
        ("GET", "/api/items/1/page/"),
        ("GET", "/api/items/1/2/page"),
    ):
        answer = browser.request(method, path)
        assert is_refused(answer, HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN), (
            f"{method} {path}, which opens no kept page, was let through without a session"
        )
    assert is_refused(
        browser.get("/api/no-such-route"), HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN
    ), "a path under /api/ that no route serves is answered without a session"
    under_root = TestClient(api.app, client=HERE, root_path=ROOT_PATH)
    assert is_refused(
        under_root.get(f"{ROOT_PATH}/api/models"),
        HTTPStatus.UNAUTHORIZED,
        RefusalKind.NOT_SIGNED_IN,
    ), f"a route served under the root path {ROOT_PATH} is answered without a session"
    assert browser.get(SESSION).json() == {"kind": "signed_out"}, "nobody signed in is not told"
    for method, path in api.OPEN_REQUESTS:
        crossed = browser.request(method, path, headers={api.FETCH_SITE: "cross-site"})
        assert (crossed.status_code, crossed.json()["detail"]) == (
            HTTPStatus.FORBIDDEN,
            api.OTHER_SITE,
        ), f"{method} {path} asked by another site's page was not refused: {crossed.text}"


def test_a_request_of_another_sites_page_is_refused_before_its_session_is_read_or_renewed(
    served: Served,
) -> None:
    # As Safari asks for a picture of the app's that a kept page of the same site names, with the
    # reader's cookie.
    browser = served.browser()
    signed_in(browser, ADMIN)
    token = browser.cookies[SESSION_COOKIE]
    last_used(served, token, datetime.now(UTC) - timedelta(hours=2))
    pictured = {api.FETCH_SITE: "same-site", api.FETCH_MODE: "no-cors", api.FETCH_DEST: "image"}
    refused = browser.get("/api/items", headers=pictured)
    assert (refused.status_code, refused.json()["detail"]) == (
        HTTPStatus.FORBIDDEN,
        api.OTHER_SITE,
    ), f"a picture asked by another site's page was answered {refused.status_code}"
    assert "set-cookie" not in refused.headers, "a refused request gave its session again"
    renewed = browser.get("/api/items")
    assert SESSION_COOKIE in renewed.headers.get("set-cookie", ""), (
        "a refused request wrote that its session was used"
    )


def test_what_one_account_keeps_and_asks_is_out_of_anothers_reach(
    served: Served, feeds: FeedStandin
) -> None:
    app, now = served.app, datetime.now(UTC)
    mine, theirs = app.client, served.browser(THERE)
    registered(mine, served.code(now), "ada")
    registered(theirs, served.code(now), "bea")
    rain = drawing((40, 90, 200), kind="PNG")
    app.site.pictures["rain.png"] = (rain, PNG)
    item = app.read_page("weather", pictured_page(f"{SITE}/picture/rain.png"))
    document = mine.get(f"/api/items/{item}/document").json()
    blocks = [block.get("text", "") for block in document["blocks"]]
    marked = passage(document["id"], blocks, [(0, 0, 5)])
    linked = [{"id": "rain", "passage": marked}]
    draft = {"edition": 1, "title": "Rain", "markdown": "[it](passage:rain)", "passages": linked}
    note = mine.post("/api/notes", json=draft).json()["id"]
    highlight = mine.post(f"/api/items/{item}/highlights", json={"passage": marked})
    folder = mine.post("/api/folders", json={"name": "Weather"}).json()["id"]
    subscription = subscribed(app, served_feed(feeds, "rain", []))["id"]
    mine.patch(
        "/api/preferences", json={"translate_on_opening": True, "reading_language": "English"}
    )
    mine.post(f"/api/items/{item}/digest", json=OVERVIEW)
    app.model.reset(says(["It rained in the valley."]))
    answered_turn(asking(mine, conversation_path(item), "Did it rain?"))
    mine.put(f"/api/items/{item}/translation")
    asked = {
        "item": ("GET", f"/api/items/{item}"),
        "document": ("GET", f"/api/items/{item}/document"),
        "source": ("GET", f"/api/items/{item}/source"),
        # What gives the pass that opens the page.
        "page": ("GET", f"/api/items/{item}/page/blocks?origin=http://testserver"),
        "picture": ("GET", f"/api/documents/{document['id']}/pictures/{name_of(rain)}"),
        "digests": ("GET", f"/api/items/{item}/digests"),
        "translation": ("GET", f"/api/items/{item}/translation"),
        "conversation": ("GET", conversation_path(item)),
        "note": ("GET", f"/api/notes/{note}"),
        "highlights": ("GET", f"/api/items/{item}/highlights"),
        "folder": ("DELETE", f"/api/folders/{folder}"),
        "subscription": ("GET", f"/api/subscriptions/{subscription}"),
    }
    assert highlight.status_code == HTTPStatus.OK, f"a highlight was refused: {highlight.text}"
    for name, (method, path) in asked.items():
        answer = theirs.request(method, path)
        assert answer.status_code == HTTPStatus.NOT_FOUND, (
            f"another account asking for the {name} of the first was answered "
            f"{answer.status_code} {answer.text[:200]}"
        )
        assert mine.request(method, path).status_code in (HTTPStatus.OK, HTTPStatus.NO_CONTENT), (
            f"the {name} of the first account is not its own: a test's fault"
        )
    for listed in ("/api/items", "/api/notes", "/api/highlights", "/api/folders"):
        assert theirs.get(listed).json() == [], f"another account lists the first's {listed}"
    assert theirs.get("/api/subscriptions").json() == [], "another account lists subscriptions"
    assert theirs.get("/api/conversation").json()["turns"] == [], "another account's questions"
    assert theirs.get("/api/preferences").json() == defaults(), (
        "another account does not have the default preferences"
    )


def test_one_accounts_pin_is_neither_seen_nor_changed_by_another(served: Served) -> None:
    """P4 of the pins brief: an account pinning or unpinning a note of another's library is
    refused as a note that is not there is, and is shown neither that note nor its pin; each
    account's pin stays as it was left."""
    app, now = served.app, datetime.now(UTC)
    mine, theirs = app.client, served.browser(THERE)
    registered(mine, served.code(now), "ada")
    registered(theirs, served.code(now), "bea")

    def note_of(browser: TestClient, title: str) -> str:
        draft = {"edition": 1, "title": title, "markdown": "", "passages": []}
        written = browser.post("/api/notes", json=draft)
        assert written.status_code == HTTPStatus.OK, f"a note was refused: {written.text}"
        return str(written.json()["id"])

    def pinned(browser: TestClient, note: str, pin: bool) -> httpx2.Response:
        return browser.put(f"/api/notes/{note}/pinned", json={"pinned": pin})

    hers, own = note_of(mine, "Hers"), note_of(theirs, "Theirs")
    her_entry = pinned(mine, hers, True).json()
    their_entry = pinned(theirs, own, True).json()
    assert her_entry["pinned"] and their_entry["pinned"], "an account could not pin its note"
    for pin in (True, False):
        of_hers = refusal(pinned(theirs, hers, pin), hers)
        of_none = refusal(pinned(theirs, "nowhere", pin), "nowhere")
        assert of_hers[0] == HTTPStatus.NOT_FOUND, (
            f"another account {'pinning' if pin else 'unpinning'} the first's note was answered "
            f"{of_hers}"
        )
        assert of_hers == of_none, (
            "another account's pinning of the first's note is told apart from a note that is not "
            f"there: {of_hers} against {of_none}"
        )
    assert theirs.get("/api/notes").json() == [their_entry], (
        "another account is shown the first's note or pin, or its own pin changed"
    )
    assert mine.get("/api/notes").json() == [her_entry], (
        "another account changed the first's pin, or is shown among its notes"
    )


def test_a_search_finds_what_the_account_that_asks_keeps_and_nothing_of_anothers(
    served: Served,
) -> None:
    app, now = served.app, datetime.now(UTC)
    mine, theirs = app.client, served.browser(THERE)
    registered(mine, served.code(now), "ada")
    registered(theirs, served.code(now), "bea")
    item = app.read_page("tides", article("Quillmoor tides", ("The tide tables of Quillmoor.",)))
    draft = {"edition": 1, "title": "Quillmoor", "markdown": "Tides at noon.", "passages": []}
    note = mine.post("/api/notes", json=draft).json()["id"]
    own = theirs.post("/api/notes", json={**draft, "title": "Quillmoor too"}).json()["id"]

    def found(browser: TestClient) -> list[str]:
        answer = browser.get("/api/search", params={"query": "quillmoor"})
        assert answer.status_code == HTTPStatus.OK, f"a search failed: {answer.text}"
        return sorted(found["id"] for found in answer.json()["found"])

    assert found(mine) == sorted([item, note]), "an account's search missed what it keeps"
    assert found(theirs) == [own], "an account's search found what another account keeps"
    assert served.browser().get("/api/search", params={"query": "quillmoor"}).status_code == (
        HTTPStatus.UNAUTHORIZED
    ), "a search was answered without a session"


# E11: a failure of the model, in a question's lines and in an answer of the service, tells the
# admin alone what the endpoint answered, and nobody the endpoint's address.
MODEL_DOWN = "the model is down behind the relay"


def test_a_failure_of_the_model_tells_the_admin_alone_what_its_endpoint_answered(
    served: Served,
) -> None:
    app = served.app
    admin, theirs = app.client, served.browser(THERE)
    signed_in(admin, ADMIN)
    registered(theirs, served.code(datetime.now(UTC)), "bea")
    owners = {account.name: account.owner for account in served.store.accounts()}
    down = Rejection(status=HTTPStatus.INTERNAL_SERVER_ERROR, body=MODEL_DOWN)
    app.model.reset(lambda asked: down)
    told: dict[str, list[str]] = {}
    for name, client in ((ADMIN, admin), ("bea", theirs)):
        [source] = keep_sources(app.store, owners[name], [("Ferries", ["The ferry left at 9."])])
        asked = asking(client, conversation_path(source.item), "When did the ferry leave?")
        digest = client.post(f"/api/items/{source.item}/digest", json=OVERVIEW)
        assert asked.events[-1]["kind"] == "unanswered" and digest.status_code == (
            HTTPStatus.BAD_GATEWAY
        ), f"a failure of the model was not told to {name}: {asked.events} {digest.text}"
        told[name] = [asked.events[-1]["reason"], digest.json()["detail"]]
    for reason in told[ADMIN]:
        assert MODEL_HOST not in reason and MODEL_ENDPOINT in reason and MODEL_DOWN in reason, (
            f"the admin was told a failure of the model as {reason!r}"
        )
    for reason in told["bea"]:
        assert MODEL_HOST not in reason and MODEL_DOWN not in reason, (
            f"another account was told a failure of the model as {reason!r}"
        )


def test_a_session_begins_with_signing_in_and_ends_with_signing_out_the_clock_or_a_new_password(
    served: Served,
) -> None:
    first, second, third = served.browser(), served.browser(), served.browser()
    signed_in(first, ADMIN)
    given = first.cookies[SESSION_COOKIE]
    cookie = signing_in(second, ADMIN, PASSWORD).headers["set-cookie"].lower()
    assert (
        all(
            part in cookie
            for part in (
                "httponly",
                "samesite=lax",
                "path=/",
                f"max-age={SESSION_LASTS.days * 86400}",
            )
        )
        and "secure" not in cookie
    ), f"the session's cookie is not as asked over HTTP: {cookie}"
    assert len(given) >= 43 and (sha256(given.encode()).hexdigest(), LOCAL_OWNER) in (
        kept_sessions(served)
    ), "the library keeps no hash of the token, or the token is shorter than 32 bytes"
    assert given not in str(kept_sessions(served)), "the library keeps a token itself"
    session = first.get(SESSION).json()
    assert session == {
        "kind": "signed_in",
        "account": {"owner": LOCAL_OWNER, "name": ADMIN, "admin": True, "welcomed": False},
    }, f"the session is not told: {session}"
    signed_out = first.delete(SESSION)
    assert signed_out.status_code == HTTPStatus.NO_CONTENT and SESSION_COOKIE not in first.cookies
    assert signed_out.headers["clear-site-data"] == '"cache"', "the browser keeps its answers"
    assert is_refused(first.get("/api/items"), HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN)
    kept = second.cookies[SESSION_COOKIE]
    last_used(served, kept, datetime.now(UTC) - timedelta(hours=2))
    renewed = second.get("/api/items")
    assert renewed.status_code == HTTPStatus.OK and SESSION_COOKIE in renewed.headers.get(
        "set-cookie", ""
    ), "a session used after an hour does not have its cookie given again"
    assert "set-cookie" not in second.get("/api/items").headers, "a cookie is given each request"
    last_used(served, kept, datetime.now(UTC) - SESSION_LASTS)
    ended = second.get("/api/items")
    assert is_refused(ended, HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN), (
        "a session unused for its whole length still lets a request through"
    )
    assert SESSION_COOKIE not in second.cookies, "the cookie of a session that ended stays"
    signed_in(first, ADMIN)
    signed_in(third, ADMIN)
    change = {"current": PASSWORD, "new": NEW_PASSWORD}
    assert first.put(PASSWORD_CHANGE, json=change).status_code == HTTPStatus.NO_CONTENT
    assert is_refused(third.get("/api/items"), HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN)
    assert first.get("/api/items").status_code == HTTPStatus.OK, "a change ended its own session"
    assert is_refused(
        signing_in(third, ADMIN, PASSWORD), HTTPStatus.UNAUTHORIZED, RefusalKind.WRONG_DETAILS
    ), "the old password still signs in"
    signed_in(third, ADMIN, NEW_PASSWORD)
    with served.store.transaction() as connection:
        Accounts(connection).keep_password_hash(
            LOCAL_OWNER, PasswordHasher(time_cost=1).hash(NEW_PASSWORD)
        )
    signed_in(third, ADMIN, NEW_PASSWORD)
    assert not PASSWORDS.check_needs_rehash(served.store.account(LOCAL_OWNER).password_hash), (
        "a hash made with other parameters was not made again at the sign-in"
    )


def cookie_parts(given: str) -> tuple[str, set[str]]:
    # A cookie's name, and its attributes as a browser reads them, without its value.
    first, *attributes = given.split(";")
    return first.partition("=")[0].strip(), {part.strip().lower() for part in attributes}


def test_the_session_is_carried_over_https_by_a_cookie_that_the_apps_own_host_alone_can_set(
    served: Served,
) -> None:
    # Over HTTPS the cookie's name begins with __Host-, by which a browser takes it only from the
    # host that sends it, over HTTPS, for every path and for no domain: no other host under the
    # app's domain, as one that serves kept pages, can set it. The plain cookie is not read there.
    secure = TestClient(api.app, client=HERE, base_url="https://testserver")
    name, attributes = cookie_parts(signing_in(secure, ADMIN, PASSWORD).headers["set-cookie"])
    lasts = f"max-age={SESSION_LASTS.days * 86400}"
    assert name == SECURE_SESSION_COOKIE, f"the session's cookie over HTTPS is {name}"
    assert {"secure", "httponly", "path=/", "samesite=lax", lasts} <= attributes, (
        f"the session's cookie over HTTPS is not as asked: {attributes}"
    )
    assert not any(part.startswith("domain") for part in attributes), "the cookie names a domain"
    token = secure.cookies[SECURE_SESSION_COOKIE]
    assert secure.get("/api/items").status_code == HTTPStatus.OK, (
        "the secure cookie signs nobody in"
    )
    last_used(served, token, datetime.now(UTC) - timedelta(hours=2))
    name, attributes = cookie_parts(secure.get("/api/items").headers["set-cookie"])
    assert name == SECURE_SESSION_COOKIE and {"secure", "httponly", lasts} <= attributes, (
        f"a session used over HTTPS after an hour is given again as {name} with {attributes}"
    )
    for base, given in (
        ("https://testserver", SESSION_COOKIE),
        ("http://testserver", SECURE_SESSION_COOKIE),
    ):
        other = TestClient(api.app, client=HERE, base_url=base)
        answer = other.get("/api/items", headers={"cookie": f"{given}={token}"})
        assert is_refused(answer, HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN), (
            f"over {base.partition(':')[0]} the cookie {given} signs its session in"
        )
    plain = TestClient(api.app, client=HERE)
    name, attributes = cookie_parts(signing_in(plain, ADMIN, PASSWORD).headers["set-cookie"])
    assert (name, "secure" in attributes) == (SESSION_COOKIE, False), (
        f"the session's cookie over HTTP is {name} with {attributes}"
    )
    name, attributes = cookie_parts(secure.delete(SESSION).headers["set-cookie"])
    assert name == SECURE_SESSION_COOKIE and {"max-age=0", "secure", "path=/"} <= attributes, (
        f"signing out over HTTPS clears {name} with {attributes}"
    )
    # Behind a proxy the service trusts, the scheme is the one the proxy says it was asked by.
    # uvicorn wraps the app in this middleware as it serves it; its types of an ASGI app are
    # uvicorn's own, which Starlette's do not match.
    behind = ProxyHeadersMiddleware(api.app, trusted_hosts=HERE[0])  # type: ignore[arg-type]
    proxied = TestClient(behind, client=HERE)  # type: ignore[arg-type]
    for told, expected in (("https", SECURE_SESSION_COOKIE), ("http", SESSION_COOKIE)):
        answer = proxied.post(
            SESSION,
            json={"name": ADMIN, "password": PASSWORD},
            headers={"x-forwarded-proto": told},
        )
        name, attributes = cookie_parts(answer.headers["set-cookie"])
        assert (name, "secure" in attributes) == (expected, told == "https"), (
            f"behind a proxy asked over {told}, the cookie is {name} with {attributes}"
        )


def test_a_page_drawn_for_one_account_writes_nothing_once_its_browser_signs_in_another(
    served: Served,
) -> None:
    # Two windows of one browser share its cookie: one was drawn for ada, and bea then signed in
    # in the other, before the first heard of it.
    now, browser = datetime.now(UTC), served.browser()
    ada = registered(browser, served.code(now), "ada")
    bea = registered(browser, served.code(now), "bea")
    folder = {"name": "Weather"}
    stale = browser.post("/api/folders", json=folder, headers={api.PAGE_ACCOUNT: ada["owner"]})
    assert is_refused(stale, HTTPStatus.UNAUTHORIZED, RefusalKind.NOT_SIGNED_IN), (
        f"a page drawn for ada wrote with bea's session: {stale.status_code} {stale.text}"
    )
    assert SESSION_COOKIE not in stale.headers.get(api.SET_COOKIE, ""), "bea's cookie was let go"
    hers = {api.PAGE_ACCOUNT: bea["owner"]}
    assert browser.get("/api/folders", headers=hers).json() == [], "ada's folder went to bea"
    made = browser.post("/api/folders", json=folder, headers=hers)
    assert made.status_code == HTTPStatus.OK, f"a page drawn for bea could not write: {made.text}"


def test_a_sign_in_whose_password_is_reset_while_it_is_proven_begins_no_session(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    def proven_then_reset(hashed: str, password: str) -> bool:
        right = proven(hashed, password)
        served.store.reset_password(ADMIN, NEW_PASSWORD)
        return right

    with monkeypatch.context() as patched:
        patched.setattr("infonium.accounts.account.proven", proven_then_reset)
        answer = signing_in(served.browser(), ADMIN, PASSWORD)
    assert is_refused(answer, HTTPStatus.UNAUTHORIZED, RefusalKind.WRONG_DETAILS), (
        f"a sign-in by a password reset while it was proven was answered {answer.text}"
    )
    assert kept_sessions(served) == [], "a sign-in by a password reset while it was proven began"
    signed_in(served.browser(), ADMIN, NEW_PASSWORD)


def test_a_wrong_name_and_a_wrong_password_are_answered_alike_and_held_back_after_five(
    served: Served,
) -> None:
    def timed(name: str, password: str, number: int) -> tuple[float, int, str]:
        browser = served.browser((f"198.51.100.{number}", 50000))
        began = time.perf_counter()
        answer = signing_in(browser, name, password)
        return time.perf_counter() - began, answer.status_code, answer.text

    wrong_names = [timed(f"nobody{number}", PASSWORD, number) for number in range(4)]
    wrong_passwords = [timed(ADMIN, WRONG_PASSWORD, 10 + number) for number in range(4)]
    assert {answer[1:] for answer in wrong_names} == {answer[1:] for answer in wrong_passwords}, (
        f"a wrong name and a wrong password are answered apart: {wrong_names[0][1:]} "
        f"{wrong_passwords[0][1:]}"
    )
    by_name = median(answer[0] for answer in wrong_names)
    by_password = median(answer[0] for answer in wrong_passwords)
    assert max(by_name, by_password) < ALIKE_TIMES * min(by_name, by_password), (
        f"a wrong name took {by_name:.3f} s and a wrong password {by_password:.3f} s"
    )
    here, there = served.browser(HERE), served.browser(THERE)
    assert is_refused(
        signing_in(here, ADMIN, WRONG_PASSWORD), HTTPStatus.UNAUTHORIZED, RefusalKind.WRONG_DETAILS
    ), "the fifth wrong password of a name was not refused as the others"
    held = signing_in(there, ADMIN, PASSWORD)
    assert is_refused(held, HTTPStatus.TOO_MANY_REQUESTS, RefusalKind.TOO_MANY_ATTEMPTS), (
        f"a name with {FAILURES_HELD_BACK} failed sign-ins is not held back: {held.text}"
    )
    assert held.headers["retry-after"] == str(int(FAILURE_WINDOW.total_seconds())), held.headers
    for number in range(FAILURES_HELD_BACK):
        signing_in(there, f"stranger{number}", PASSWORD)
    code = served.code(datetime.now(UTC))
    assert is_refused(
        registering(there, code, "cleo"),
        HTTPStatus.TOO_MANY_REQUESTS,
        RefusalKind.TOO_MANY_ATTEMPTS,
    ), "an address with five failed sign-ins may register"
    served.clock.advance(FAILURE_WINDOW)
    signed_in(here, ADMIN)
    registered(there, code, "cleo")


def test_a_burst_of_wrong_passwords_has_no_more_than_five_of_them_proven(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The proofs that begin wait until the other sign-ins are answered, so that every sign-in of
    # the burst has arrived before any proof ends.
    proofs: list[str] = []
    counting, others_answered = Lock(), Event()

    def held_proof(hashed: str, password: str) -> bool:
        with counting:
            proofs.append(password)
            held = len(proofs) <= FAILURES_HELD_BACK
        if held:
            others_answered.wait(BURST_WAIT_SECONDS)
        return proven(hashed, password)

    monkeypatch.setattr("infonium.accounts.account.proven", held_proof)
    browsers = [served.browser() for _ in range(BURST)]
    with ThreadPoolExecutor(BURST) as pool:
        asked = [pool.submit(signing_in, browser, ADMIN, WRONG_PASSWORD) for browser in browsers]
        deadline = time.monotonic() + BURST_WAIT_SECONDS
        while (
            sum(each.done() for each in asked) < BURST - FAILURES_HELD_BACK
            and time.monotonic() < deadline
        ):
            time.sleep(POLL_SECONDS)
        others_answered.set()
        statuses = sorted(each.result().status_code for each in asked)
    assert len(proofs) <= FAILURES_HELD_BACK, (
        f"of {BURST} wrong passwords for one name from one address at once, {len(proofs)} were "
        "proven"
    )
    assert statuses == sorted(
        [HTTPStatus.UNAUTHORIZED] * FAILURES_HELD_BACK
        + [HTTPStatus.TOO_MANY_REQUESTS] * (BURST - FAILURES_HELD_BACK)
    ), f"a burst of wrong passwords was answered {statuses}"


def test_attempts_under_way_hold_others_back_for_a_moment_and_a_fault_is_no_failure(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The right password, from browsers at one address at once: the proofs that begin wait until
    # the other sign-ins are answered.
    proofs = 0
    counting, others_answered = Lock(), Event()

    def held_proof(hashed: str, password: str) -> bool:
        nonlocal proofs
        with counting:
            proofs += 1
            held = proofs <= FAILURES_HELD_BACK
        if held:
            others_answered.wait(BURST_WAIT_SECONDS)
        return proven(hashed, password)

    with monkeypatch.context() as patched:
        patched.setattr("infonium.accounts.account.proven", held_proof)
        browsers = [served.browser() for _ in range(TOGETHER)]
        with ThreadPoolExecutor(TOGETHER) as pool:
            asked = [pool.submit(signing_in, browser, ADMIN, PASSWORD) for browser in browsers]
            deadline = time.monotonic() + BURST_WAIT_SECONDS
            while (
                sum(each.done() for each in asked) < TOGETHER - FAILURES_HELD_BACK
                and time.monotonic() < deadline
            ):
                time.sleep(POLL_SECONDS)
            others_answered.set()
            answers = [each.result() for each in asked]
    statuses = sorted(answer.status_code for answer in answers)
    assert statuses == sorted(
        [HTTPStatus.OK] * FAILURES_HELD_BACK
        + [HTTPStatus.TOO_MANY_REQUESTS] * (TOGETHER - FAILURES_HELD_BACK)
    ), f"the right password from {TOGETHER} browsers at once was answered {statuses}"
    told = {
        (answer.json()["detail"], answer.headers["retry-after"])
        for answer in answers
        if answer.status_code == HTTPStatus.TOO_MANY_REQUESTS
    }
    assert told == {(UNDER_WAY, str(UNDER_WAY_SECONDS))}, (
        f"sign-ins held back by sign-ins under way were told {told}"
    )
    signed_in(served.browser(), ADMIN)

    # The right password while the library cannot be written: each sign-in ends in a fault, and
    # none is held back for it, then or after.
    def unwritable(self: Sessions, owner: str, token: str, now: datetime) -> None:
        raise sqlalchemy.exc.OperationalError("INSERT", {}, Exception("database is locked"))

    with monkeypatch.context() as patched:
        patched.setattr(Sessions, "start", unwritable)
        faulty = TestClient(api.app, client=HERE, raise_server_exceptions=False)
        faults = [signing_in(faulty, ADMIN, PASSWORD).status_code for _ in range(IN_A_ROW)]
    assert faults == [HTTPStatus.INTERNAL_SERVER_ERROR] * IN_A_ROW, (
        f"{IN_A_ROW} sign-ins in a row that met a fault were answered {faults}"
    )
    signed_in(served.browser(), ADMIN)


def strict_json(text: str) -> Any:
    # JSON as its grammar has it, which writes no number that is not finite.
    def refused(constant: str) -> None:
        raise ValueError(f"{constant} is not JSON")

    return json.loads(text, parse_constant=refused)


def test_a_refusal_of_malformed_values_is_json_and_gives_none_of_them_back(
    served: Served,
) -> None:
    browser = served.browser()
    too_long = "p" * (MOST_PASSWORD_CHARACTERS + 44)
    refused = signing_in(browser, ADMIN, too_long)
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, refused.text
    assert too_long not in refused.text, "a refusal of a password gave the password back"
    signed_in(browser, ADMIN)
    not_a_number = browser.post(
        INVITES, content=b'{"days": NaN}', headers={"content-type": "application/json"}
    )
    assert not_a_number.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, not_a_number.text
    problems = strict_json(not_a_number.text)["detail"]
    assert [problem["loc"] for problem in problems] == [["body", "days"]], problems
    assert all("input" not in problem for problem in problems), problems


def test_an_invite_code_makes_one_account_until_it_expires_or_is_revoked(served: Served) -> None:
    now = datetime.now(UTC)
    admin, browser = served.browser(), served.browser(THERE)
    signed_in(admin, ADMIN)
    made = admin.post(INVITES, json={"note": "for Ada"}).json()
    code, invite = made["code"], made["invite"]
    assert re.fullmatch(r"([0-9A-HJKMNP-TV-Z]{4}-){3}[0-9A-HJKMNP-TV-Z]{4}", code), code
    assert (invite["note"], invite["state"]) == ("for Ada", {"kind": "open"}), invite
    contenders = [served.browser((f"203.0.113.{number}", 50000)) for number in range(2)]
    read_as_typed = code.lower().replace("-", " ").replace("0", "O")
    with ThreadPoolExecutor(len(contenders)) as pool:
        answers = list(
            pool.map(
                lambda pair: registering(pair[0], read_as_typed, pair[1]),
                zip(contenders, ("ada", "abe"), strict=True),
            )
        )
    assert sorted(answer.status_code for answer in answers) == [HTTPStatus.OK, HTTPStatus.FORBIDDEN]
    assert [answer.json()["kind"] for answer in answers if answer.status_code != HTTPStatus.OK] == [
        RefusalKind.INVITE_USED
    ], f"a second registration with one code was not refused as used: {answers}"
    [winner] = [answer.json()["name"] for answer in answers if answer.status_code == HTTPStatus.OK]
    listed = admin.get(INVITES).json()
    assert listed[0]["state"]["kind"] == "used" and listed[0]["state"]["name"] == winner, listed
    expired = served.code(now - timedelta(days=2), days=1)
    revoked = served.store.make_invite(LOCAL_OWNER, InviteDraft(), now)
    revoking = f"{INVITES}/{revoked.invite.id}"
    assert admin.delete(revoking).status_code == HTTPStatus.NO_CONTENT
    refusals = {
        "unknown": ("0000-0000-0000-0000", RefusalKind.INVITE_UNKNOWN),
        "used": (code, RefusalKind.INVITE_USED),
        "expired": (expired, RefusalKind.INVITE_EXPIRED),
        "revoked": (revoked.code, RefusalKind.INVITE_REVOKED),
    }
    for state, (typed, kind) in refusals.items():
        answer = registering(browser, typed, "cleo")
        assert is_refused(answer, HTTPStatus.FORBIDDEN, kind), f"a {state} code: {answer.text}"
    assert is_refused(admin.delete(revoking), HTTPStatus.CONFLICT, RefusalKind.INVITE_NOT_OPEN), (
        "a code revoked already was revoked again"
    )
    assert admin.delete(f"{INVITES}/nothing").status_code == HTTPStatus.NOT_FOUND
    member = contenders[[answer.status_code for answer in answers].index(HTTPStatus.OK)]
    for method, path in (("GET", INVITES), ("POST", INVITES), ("DELETE", revoking)):
        assert is_refused(
            member.request(method, path, json={}), HTTPStatus.FORBIDDEN, RefusalKind.NOT_ADMIN
        ), f"an account that is not the admin's may {method} {path}"


def test_names_and_passwords_are_held_to_their_rules(served: Served) -> None:
    browser = served.browser()
    code = served.code(datetime.now(UTC))
    refused = {
        "a name taken in another case": ("ADMIN", PASSWORD, RefusalKind.NAME_TAKEN),
        "a name taken in another form": (fullwidth(ADMIN), PASSWORD, RefusalKind.NAME_TAKEN),
        "a name of one character": ("a", PASSWORD, RefusalKind.NAME_NOT_ALLOWED),
        "a name with a space": ("ada lovelace", PASSWORD, RefusalKind.NAME_NOT_ALLOWED),
        "a password of 7 characters": ("ada", "x" * 7, RefusalKind.PASSWORD_TOO_SHORT),
    }
    for case, (name, password, kind) in refused.items():
        answer = registering(browser, code, name, password)
        assert answer.json()["kind"] == kind, f"{case} was answered {answer.text}"
        served.clock.advance(FAILURE_WINDOW)
    too_long = {
        "a name of 33 characters": ("a" * 33, PASSWORD),
        "a password of 257 characters": ("ada", "x" * 257),
    }
    for case, (name, password) in too_long.items():
        answer = registering(browser, code, name, password)
        assert answer.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, f"{case}: {answer.text}"
    assert registered(browser, code, "李白_Ōda-1.x")["name"] == "李白_Ōda-1.x"


def test_the_admins_commands_make_the_admin_who_holds_the_library_and_invite_others(
    start_app: Callable[..., App],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(api.settings, "accounts", True)
    folder = tmp_path / DATA_FOLDER
    store = AccountStore(folder)
    monkeypatch.setattr(api, "account_store", lambda: store)
    monkeypatch.setattr(api, "throttle", lambda: Throttle(clock=lambda: datetime.now(UTC)))
    app = start_app()
    [kept] = keep_sources(app.store, LOCAL_OWNER, [("Kept before accounts", ["A paragraph."])])
    monkeypatch.setenv("INFONIUM_DATA_DIR", str(folder))
    monkeypatch.setattr(console, "getpass", lambda prompt: PASSWORD)

    def run(*arguments: str) -> str:
        monkeypatch.setattr(sys, "argv", [console.PROGRAM, *arguments])
        console.main()
        return capsys.readouterr().out

    run("account", "add", ADMIN)
    assert [(account.owner, account.admin) for account in store.accounts()] == [
        (LOCAL_OWNER, True)
    ], "the first account does not take the owner id local as the admin"
    browser = TestClient(api.app, client=HERE)
    signed_in(browser, ADMIN)
    assert [entry["id"] for entry in browser.get("/api/items").json()] == [kept.item], (
        "the admin does not hold the items the library held before accounts"
    )
    code = run("invite", "--note", "for Bea").strip()
    registered(TestClient(api.app, client=THERE), code, "bea")
    assert "bea" in run("invite", "list") and "bea" in run("account", "list")
    store.close()


def test_with_accounts_off_nobody_signs_in_and_the_account_routes_say_so(app: App) -> None:
    assert app.client.get(SESSION).json() == {"kind": "single_user"}
    assert app.client.get("/api/items").status_code == HTTPStatus.OK
    for method, path in (
        ("POST", SESSION),
        ("DELETE", SESSION),
        ("POST", ACCOUNTS),
        ("PUT", PASSWORD_CHANGE),
        ("POST", "/api/account/welcomed"),
        ("GET", INVITES),
        ("POST", INVITES),
        ("DELETE", f"{INVITES}/1"),
    ):
        answer = app.client.request(method, path, json={})
        assert is_refused(answer, HTTPStatus.FORBIDDEN, RefusalKind.ACCOUNTS_OFF), (
            f"{method} {path} with accounts off was answered {answer.text}"
        )
