import errno
import json
import logging
import os
import shutil
import socket
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from http import HTTPStatus
from itertools import pairwise
from pathlib import Path
from threading import Event, Thread
from typing import Any

import pytest
import sqlalchemy
from pydantic import SecretStr

from infonium import api, flashes, library
from infonium.flashes import AskedFlashes, asked_flash_table
from infonium.library import LIBRARY_FILE, LOCAL_OWNER, Library, digest_table, item_identity
from infonium.reasons import MODEL_ENDPOINT, MODEL_FAILED
from tests.feed_standin import FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER
from tests.library_before_pins import KEPT_FILE, OTHER_OWNER
from tests.model_standin import GLM_KEY, STANDIN_MODEL, Asked, Rejection, Reply, Responder
from tests.notebook import NOWHERE_ITEM
from tests.service import (
    LEDGER,
    SETTLE_SECONDS,
    SITE,
    USER_ROLE,
    App,
    article,
    as_owner,
    given_json,
    new_owner,
)
from tests.subscribing import (
    admissions_ended,
    page_posting,
    poll_by_hand,
    polled,
    served_feed,
    subscribed,
    waited_for,
)
from tests.test_preferences import changed, preferences

# The judgments of the flashes of items: each item's digest in the 快讯 style, which the lists
# of the reading space show under the items' titles. A flash asked for waits in a queue and is
# written in the background by the owner's model of digests, in the owner's reading language,
# one at a time, in the order asked for, owners taking turns; it fails with why, and is asked
# for again; it waits through a restart; and 自动写快讯 asks for the flash of each item a
# subscription brings.
FLASHES = "/api/flashes"
FLASH = "flash"
UNWRITTEN = "unwritten"
QUEUED = "queued"
WRITING = "writing"
WRITTEN = "written"
FAILED = "failed"
# How long a test waits to see that nothing more is asked of the model: a writer that had
# a flash to write would have asked within a few milliseconds.
QUIET_SECONDS = 0.5
# How many times a flash is asked of its model before it fails: once more than the queue
# pauses between them.
ATTEMPTS = len(flashes.ATTEMPT_PAUSES_SECONDS) + 1
# An endpoint that refuses every connection, as one whose service is down does.
NOWHERE_HOST = "nowhere.test"
NOWHERE_ENDPOINT = f"http://{NOWHERE_HOST}/v1"
# What GLM's endpoint is paced to in the judgment of its pace: one request a second.
GLM_REQUESTS_A_MINUTE = 60
# How much earlier than its turn a request may arrive at the stand-in, for the time the
# connection takes.
EARLY = 0.03
# How far the clock of the polls is moved on, for a poll to find a feed's new posting.
STEP = timedelta(seconds=1)


def title_of(name: str) -> str:
    # The title of a page of the stand-in site that a test reads, as page_posting names its
    # page's.
    return f"Page of {name}"


def read_items(app: App, *names: str) -> list[str]:
    # Items of pages of the stand-in site, read in, each of its own name and title.
    return [app.read_page(name, article(title_of(name), LEDGER)) for name in names]


def titled(asked: Asked) -> str:
    # The title of the document a request gives the model, by which a test tells which item's
    # flash it asks for.
    for role, text in asked.messages():
        given = given_json(text) if role == USER_ROLE else None
        if isinstance(given, dict) and isinstance(given.get("title"), str):
            return str(given["title"])
    return ""


def flash_text(title: str) -> str:
    return f"{title}: the night ferry left at a quarter past nine."


def flash_reply(asked: Asked) -> Reply:
    # A flash of one statement that names the title of the document asked about.
    statement = {"text": flash_text(titled(asked)), "citations": []}
    section = {"title": "快讯", "form": "paragraph", "statements": [statement]}
    return Reply(pieces=[json.dumps({"sections": [section]})])


def holding(gate: Event, held: Callable[[str], bool], answer: Responder = flash_reply) -> Responder:
    # The stand-in answers as the responder given, but holds each reply to a request about a
    # title held after its first piece, until the gate opens.
    def respond(asked: Asked) -> Reply | Rejection:
        reply = answer(asked)
        if isinstance(reply, Reply) and held(titled(asked)):
            return reply.model_copy(update={"gate": gate})
        return reply

    return respond


def failing(title: str, answer: Reply | Rejection) -> Responder:
    # The stand-in answers each request about the title given so, and writes every other flash.
    return lambda asked: answer if titled(asked) == title else flash_reply(asked)


def flash_states(app: App, item_ids: list[str]) -> list[dict[str, Any]]:
    response = app.client.get(FLASHES, params={"items": item_ids})
    assert response.status_code == HTTPStatus.OK, (
        f"the flashes of {len(item_ids)} items were not answered: {response.status_code} "
        f"{response.text[:300]}"
    )
    states: list[dict[str, Any]] = response.json()
    return states


def asked_for(app: App, item_ids: list[str]) -> list[dict[str, Any]]:
    response = app.client.post(FLASHES, json={"items": item_ids})
    assert response.status_code == HTTPStatus.OK, (
        f"asking for the flashes of {len(item_ids)} items failed: {response.status_code} "
        f"{response.text[:300]}"
    )
    states: list[dict[str, Any]] = response.json()
    return states


def kinds(states: list[dict[str, Any]]) -> list[str]:
    return [state["flash"]["kind"] for state in states]


def settled_flashes(app: App, item_ids: list[str]) -> list[dict[str, Any]]:
    # The flashes of the items once none of them waits or is being written.
    return waited_for(
        lambda: flash_states(app, item_ids),
        lambda states: not {QUEUED, WRITING} & set(kinds(states)),
        f"the writing of the flashes of {len(item_ids)} items",
    )


def flashes_standing(app: App, item_ids: list[str], standing: list[str]) -> list[dict[str, Any]]:
    return waited_for(
        lambda: flash_states(app, item_ids),
        lambda states: kinds(states) == standing,
        f"the flashes of {len(item_ids)} items standing as {standing}",
    )


def asked_titles(app: App) -> list[str]:
    return [titled(asked) for asked in app.model.asked()]


def requests_made(app: App, count: int, what: str) -> list[str]:
    return waited_for(lambda: asked_titles(app), lambda titles: len(titles) >= count, what)


def written(title: str) -> dict[str, Any]:
    # How a list is told of the flash that flash_reply writes of the title.
    return {"kind": WRITTEN, "statements": [flash_text(title)]}


def queued_rows(app: App) -> list[tuple[str, str]]:
    # The flashes asked for and not written that the library keeps, of every owner, by owner
    # and item.
    with app.store.every_owner() as across:
        rows = across.rows(
            sqlalchemy.select(asked_flash_table.c.owner, asked_flash_table.c.item_id)
        )
    return sorted((owner, item_id) for owner, item_id in rows)


def statements_of(digest: dict[str, Any]) -> list[str]:
    return [
        statement["text"] for section in digest["sections"] for statement in section["statements"]
    ]


def side_flash(app: App, item_id: str) -> dict[str, Any]:
    # The item's 快讯 written in the column beside the reader; the test fails here where it is
    # not.
    response = app.client.post(f"/api/items/{item_id}/digest", json={"style": FLASH})
    assert response.status_code == HTTPStatus.OK, (
        f"a flash written beside the reader failed: {response.status_code} {response.text[:300]}"
    )
    digest: dict[str, Any] = response.json()
    return digest


def instructions_of(asked: Asked) -> str:
    return "\n".join(text for role, text in asked.messages() if role != USER_ROLE)


@pytest.fixture
def quick_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    # A flash whose model failed is asked again at once, so that its three attempts take no
    # time.
    monkeypatch.setattr(flashes, "ATTEMPT_PAUSES_SECONDS", (0.0, 0.0))


# What is written, by which model, in which language, and where it is shown.


def test_an_item_read_in_has_no_flash_until_one_is_asked_for_which_the_queue_writes(
    app: App,
) -> None:
    app.model.reset(flash_reply)
    changed(app, {"reading_language": "Deutsch"})
    item, beside = read_items(app, "ferry", "beside")
    assert flash_states(app, [item]) == [{"item": item, "flash": {"kind": UNWRITTEN}}], (
        "an item read in does not have its flash told as not written"
    )
    assert asked_for(app, [item]) == [{"item": item, "flash": {"kind": QUEUED}}], (
        "a flash asked for is not answered as waiting in the queue"
    )
    [settled] = settled_flashes(app, [item])
    assert settled["flash"] == written(title_of("ferry")), (
        f"the flash the queue wrote is not told as the model wrote it: {settled}"
    )
    [queued] = app.model.asked()
    assert queued.body["model"] == STANDIN_MODEL, (
        f"a flash was written by {queued.body['model']}, not the owner's model of digests"
    )
    assert "Deutsch" in instructions_of(queued), (
        "a flash was not written in the owner's reading language"
    )
    digests = app.client.get(f"/api/items/{item}/digests").json()
    kept = [digest for digest in digests if digest["style"] == FLASH]
    assert [(statements_of(digest), digest["model"]) for digest in kept] == [
        ([flash_text(title_of("ferry"))], STANDIN_MODEL)
    ], f"the flash the queue wrote is not the item's 快讯 kept beside the reader: {digests}"
    side_flash(app, beside)
    asked_beside = app.model.asked()[-1]
    assert instructions_of(asked_beside) == instructions_of(queued), (
        "the queue tells the model other instructions than the 快讯 written beside the reader"
    )


def test_a_flash_written_beside_the_reader_is_the_one_the_lists_show_and_said_to_be_written(
    app: App,
) -> None:
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    [item] = read_items(app, "beside-held")
    with ThreadPoolExecutor(max_workers=1) as pool:
        writing = pool.submit(side_flash, app, item)
        requests_made(app, 1, "the request of a flash written beside the reader")
        assert kinds(flash_states(app, [item])) == [WRITING], (
            "a flash being written beside the reader is not told as being written"
        )
        assert kinds(asked_for(app, [item])) == [WRITING], (
            "a flash being written beside the reader was asked for again in the queue"
        )
        gate.set()
        digest = writing.result()
    assert flash_states(app, [item]) == [
        {"item": item, "flash": {"kind": WRITTEN, "statements": statements_of(digest)}}
    ], "a flash written beside the reader is not the one the lists are told of"
    time.sleep(QUIET_SECONDS)
    assert len(app.model.asked()) == 1, "the queue wrote again a flash written beside the reader"
    assert queued_rows(app) == [], "a flash written beside the reader is still kept as asked for"


def test_a_flash_waiting_in_the_queue_and_written_beside_the_reader_meanwhile_is_not_written_again(
    app: App,
) -> None:
    gate = Event()
    ahead_title = title_of("ahead")
    app.model.reset(holding(gate, lambda title: title == ahead_title))
    ahead, behind = read_items(app, "ahead", "behind")
    asked_for(app, [ahead, behind])
    requests_made(app, 1, "the request of the first flash")
    digest = side_flash(app, behind)
    assert flash_states(app, [behind])[0]["flash"] == {
        "kind": WRITTEN,
        "statements": statements_of(digest),
    }, "a flash that waited and was written beside the reader is not told as written"
    gate.set()
    settled_flashes(app, [ahead, behind])
    time.sleep(QUIET_SECONDS)
    assert asked_titles(app) == [ahead_title, title_of("behind")], (
        "the queue wrote a flash that was written beside the reader while it waited"
    )


# Asking for flashes.


def test_asking_again_for_a_flash_that_waits_is_being_written_or_is_written_adds_nothing(
    app: App,
) -> None:
    gate = Event()
    first_title = title_of("first")
    app.model.reset(holding(gate, lambda title: title == first_title))
    first, second = read_items(app, "first", "second")
    asked_for(app, [first, second])
    flashes_standing(app, [first, second], [WRITING, QUEUED])
    assert kinds(asked_for(app, [second, first, second])) == [QUEUED, WRITING], (
        "asking again is not answered with how each flash stands, once each, in the order named"
    )
    gate.set()
    settled_flashes(app, [first, second])
    assert kinds(asked_for(app, [first, second])) == [WRITTEN, WRITTEN], (
        "asking for flashes written is not answered with them as written"
    )
    time.sleep(QUIET_SECONDS)
    assert asked_titles(app) == [first_title, title_of("second")], (
        "asking again for flashes that waited, were being written or were written asked more of "
        "the model"
    )
    assert queued_rows(app) == [], "a flash written is still kept as asked for"


def test_flashes_are_written_one_at_a_time_in_the_order_they_were_asked_for(app: App) -> None:
    gate = Event()
    names = ["p1", "p2", "p3", "p4"]
    app.model.reset(holding(gate, lambda title: title == title_of("p3")))
    items = dict(zip(names, read_items(app, *names), strict=True))
    asked_for(app, [items["p3"], items["p1"]])
    requests_made(app, 1, "the request of the first flash asked for")
    asked_for(app, [items["p4"], items["p2"]])
    time.sleep(QUIET_SECONDS)
    assert asked_titles(app) == [title_of("p3")], (
        "a flash was asked of the model while another was being written"
    )
    gate.set()
    settled_flashes(app, list(items.values()))
    assert asked_titles(app) == [title_of(name) for name in ["p3", "p1", "p4", "p2"]], (
        "the flashes were not written in the order they were asked for"
    )


def test_only_the_owners_items_that_are_read_in_have_flashes_to_tell_or_ask_for(
    app: App,
) -> None:
    app.model.reset(flash_reply)
    [mine] = read_items(app, "mine")
    unread = app.settled(app.link(f"{SITE}/page/nowhere").json()["id"])
    assert unread["reading"]["kind"] == "unread", f"a page that is not served was read: {unread}"
    named = [mine, unread["id"], NOWHERE_ITEM]
    assert flash_states(app, named) == [{"item": mine, "flash": {"kind": UNWRITTEN}}], (
        "an item not read in, or not in the library, is told of with a flash"
    )
    assert asked_for(app, [unread["id"], NOWHERE_ITEM]) == [], (
        "a flash was asked for an item not read in, or not in the library"
    )
    other = new_owner()
    with as_owner(other):
        [theirs] = read_items(app, "theirs")
        assert flash_states(app, [mine]) == [], "an owner is told of another's flash"
        assert asked_for(app, [mine]) == [], "an owner asked for the flash of another's item"
        assert kinds(asked_for(app, [theirs])) == [QUEUED]
        settled_flashes(app, [theirs])
    assert flash_states(app, [theirs]) == [], "an owner is told of the flash another asked for"
    assert asked_for(app, [theirs]) == []
    assert kinds(flash_states(app, [mine])) == [UNWRITTEN], (
        "another owner's asking reached the flash of an owner's item"
    )
    assert asked_titles(app) == [title_of("theirs")]
    assert queued_rows(app) == []


def test_owners_whose_flashes_wait_for_the_same_model_take_turns(app: App) -> None:
    gate = Event()
    app.model.reset(holding(gate, lambda title: title == title_of("a1")))
    mine = read_items(app, "a1", "a2", "a3")
    asked_for(app, mine)
    requests_made(app, 1, "the request of the first owner's first flash")
    other = new_owner()
    with as_owner(other):
        theirs = read_items(app, "b1", "b2")
        asked_for(app, theirs)
    gate.set()
    settled_flashes(app, mine)
    with as_owner(other):
        settled_flashes(app, theirs)
    assert asked_titles(app) == [title_of(name) for name in ["a1", "b1", "a2", "b2", "a3"]], (
        "an owner's flashes waited behind all of another's that were asked for first"
    )


def test_a_request_that_names_more_than_a_hundred_items_is_refused(app: App) -> None:
    most = [NOWHERE_ITEM] * api.MOST_FLASHES_ASKED
    assert flash_states(app, most) == [] and asked_for(app, most) == []
    too_many = [*most, NOWHERE_ITEM]
    told = app.client.get(FLASHES, params={"items": too_many})
    asked = app.client.post(FLASHES, json={"items": too_many})
    assert (told.status_code, asked.status_code) == (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ), f"a request that names {len(too_many)} items was answered {told.status_code}"


# Failures.

# What the model answers about a flash that fails, why it is told to have failed, how many
# times it is asked, and whether the reason it is told names the model's endpoint.
FAILURES: dict[str, tuple[Reply | Rejection, str, int]] = {
    "asked too often": (
        Rejection(status=HTTPStatus.TOO_MANY_REQUESTS, body='{"error": "too many requests"}'),
        "busy",
        ATTEMPTS,
    ),
    "out of capacity": (
        Rejection(status=HTTPStatus.SERVICE_UNAVAILABLE, body='{"error": "no capacity"}'),
        "busy",
        ATTEMPTS,
    ),
    "refused": (
        Rejection(status=HTTPStatus.BAD_REQUEST, body='{"error": "the request is refused"}'),
        "refused",
        1,
    ),
    "failing": (
        Rejection(status=HTTPStatus.INTERNAL_SERVER_ERROR, body='{"error": "it broke"}'),
        "failed",
        ATTEMPTS,
    ),
    "unusable": (Reply(pieces=["Here is the flash you asked for."]), "unusable", ATTEMPTS),
    "of no statements": (
        Reply(
            pieces=[
                json.dumps({"sections": [{"title": "快讯", "form": "paragraph", "statements": []}]})
            ]
        ),
        "unusable",
        ATTEMPTS,
    ),
}


@pytest.mark.usefixtures("quick_attempts")
@pytest.mark.parametrize("failure", sorted(FAILURES))
def test_a_flash_whose_model_fails_says_why_and_the_queue_goes_on(app: App, failure: str) -> None:
    answer, cause, attempts = FAILURES[failure]
    failing_title = title_of("failing")
    app.model.reset(failing(failing_title, answer))
    failed, after = read_items(app, "failing", "after")
    asked_for(app, [failed, after])
    states = settled_flashes(app, [failed, after])
    told = states[0]["flash"]
    assert (told["kind"], told.get("cause")) == (FAILED, cause), (
        f"a flash whose model's answer was {failure} is not told as failed for being {cause}: "
        f"{told}"
    )
    assert told["reason"] and "model.test" not in told["reason"], (
        f"a flash that failed is not told why, or its reason names the endpoint: {told}"
    )
    if isinstance(answer, Rejection):
        assert MODEL_ENDPOINT in told["reason"], f"the reason does not say who failed: {told}"
    assert asked_titles(app).count(failing_title) == attempts, (
        f"a flash whose model's answer was {failure} was asked "
        f"{asked_titles(app).count(failing_title)} times, not {attempts}"
    )
    assert states[1]["flash"] == written(title_of("after")), (
        f"the queue did not go on after a flash failed: {states[1]}"
    )


@pytest.mark.usefixtures("quick_attempts")
def test_a_flash_whose_model_cannot_be_reached_fails_so(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = socket.create_connection

    def connection(address: tuple[str, int], *arguments: Any, **options: Any) -> socket.socket:
        if address[0] == NOWHERE_HOST:
            raise ConnectionRefusedError(errno.ECONNREFUSED, os.strerror(errno.ECONNREFUSED))
        return made(address, *arguments, **options)

    monkeypatch.setattr(socket, "create_connection", connection)
    monkeypatch.setenv("OPENAI_BASE_URL", NOWHERE_ENDPOINT)
    [item] = read_items(app, "unreached")
    asked_for(app, [item])
    [state] = settled_flashes(app, [item])
    assert (state["flash"]["kind"], state["flash"].get("cause")) == (FAILED, "unreachable"), (
        f"a flash whose model's endpoint did not answer is not told as unreachable: {state}"
    )
    reason = state["flash"]["reason"]
    assert MODEL_ENDPOINT in reason and NOWHERE_HOST not in reason, (
        f"the reason of an unreachable endpoint does not say so, or names its address: {reason}"
    )


@pytest.mark.usefixtures("quick_attempts")
def test_another_owners_flash_that_failed_is_told_why_in_the_words_shared_with_every_reader(
    app: App,
) -> None:
    app.model.reset(lambda asked: Rejection(status=HTTPStatus.BAD_REQUEST, body="{}"))
    with as_owner(new_owner()):
        [item] = read_items(app, "theirs-failing")
        asked_for(app, [item])
        [state] = settled_flashes(app, [item])
    assert (state["flash"]["kind"], state["flash"]["reason"]) == (FAILED, MODEL_FAILED), (
        f"a reader other than the admin is told more of a model's failure than it failed: {state}"
    )


@pytest.mark.usefixtures("quick_attempts")
def test_a_flash_that_failed_is_written_once_it_is_asked_for_again(app: App) -> None:
    app.model.reset(lambda asked: Rejection(status=HTTPStatus.BAD_REQUEST, body="{}"))
    [item] = read_items(app, "again")
    asked_for(app, [item])
    assert kinds(settled_flashes(app, [item])) == [FAILED]
    app.model.reset(flash_reply)
    assert kinds(asked_for(app, [item])) == [QUEUED], (
        "a flash that failed is not answered as waiting once it is asked for again"
    )
    [state] = settled_flashes(app, [item])
    assert state["flash"] == written(title_of("again")), (
        f"a flash that failed and was asked for again was not written: {state}"
    )


def test_a_fault_of_infoniums_own_in_making_the_model_fails_the_flash_as_failed(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    def made(name: str) -> None:
        raise TypeError("a fault of infonium's own")

    monkeypatch.setattr(api.flash_queue(), "models", made)
    [item] = read_items(app, "unmade")
    asked_for(app, [item])
    [state] = settled_flashes(app, [item])
    assert (state["flash"]["kind"], state["flash"].get("cause")) == (FAILED, "failed"), (
        f"a fault of infonium's own in making the model is not told as a failure: {state}"
    )


# Faults the writers meet.


def flash_log(caplog: pytest.LogCaptureFixture, said: str) -> list[logging.LogRecord]:
    # What the queue logged in the words given, as it logged it.
    return [record for record in caplog.records if record.msg == said]


def kept_flash_documents(app: App) -> list[str]:
    # The documents that the library keeps a flash of, of every owner.
    with app.store.every_owner() as across:
        rows = across.rows(
            sqlalchemy.select(digest_table.c.document_id).where(digest_table.c.style == FLASH)
        )
    return sorted(document for (document,) in rows)


def held_document(app: App, item_id: str) -> str:
    return str(app.client.get(f"/api/items/{item_id}").json()["reading"]["document"])


def test_a_flash_written_while_the_librarys_file_is_busy_is_kept_once_it_is_free(
    start_app: Callable[..., App],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Another writer holds the library's file past the wait as the first flash is to be kept:
    # the flash waits, as written, and is kept once the file is free, without being asked of
    # the model again; then the queue goes on.
    monkeypatch.setattr(library, "AWAIT_WRITER", "PRAGMA busy_timeout = 100")
    monkeypatch.setattr(flashes, "FILE_BUSY_PAUSE_SECONDS", 0.2)
    app = start_app()
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    items = read_items(app, "busy", "after-busy")
    asked_for(app, items)
    requests_made(app, 1, "the request of the flash kept while the file is busy")
    with closing(
        sqlite3.connect(tmp_path / DATA_FOLDER / LIBRARY_FILE, timeout=0, isolation_level=None)
    ) as other:
        other.execute("BEGIN IMMEDIATE")
        gate.set()
        waited_for(
            lambda: len(flash_log(caplog, flashes.FILE_BUSY)),
            lambda busy: busy >= 2,
            "the writer meeting the busy file twice",
        )
        assert kinds(flash_states(app, items)) == [WRITING, QUEUED], (
            "a flash written while the library's file is busy is not told as being written"
        )
        other.execute("COMMIT")
    states = settled_flashes(app, items)
    assert [state["flash"] for state in states] == [
        written(title_of("busy")),
        written(title_of("after-busy")),
    ], f"the flashes were not written once the library's file was free: {states}"
    assert asked_titles(app) == [title_of("busy"), title_of("after-busy")], (
        "a flash kept late for the busy file was asked of the model again"
    )


def test_a_failure_met_while_the_librarys_file_is_busy_is_kept_once_it_is_free(
    start_app: Callable[..., App],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The model refuses the flash as another writer holds the library's file past the wait: the
    # failure waits to be kept until the file is free, and the model is asked once.
    monkeypatch.setattr(library, "AWAIT_WRITER", "PRAGMA busy_timeout = 100")
    monkeypatch.setattr(flashes, "FILE_BUSY_PAUSE_SECONDS", 0.2)
    app = start_app()
    gate = Event()

    def refusing(asked: Asked) -> Rejection:
        gate.wait(SETTLE_SECONDS)
        return Rejection(status=HTTPStatus.BAD_REQUEST, body='{"error": "the request is refused"}')

    app.model.reset(refusing)
    [item] = read_items(app, "refused-busy")
    asked_for(app, [item])
    requests_made(app, 1, "the request of the flash refused while the file is busy")
    with closing(
        sqlite3.connect(tmp_path / DATA_FOLDER / LIBRARY_FILE, timeout=0, isolation_level=None)
    ) as other:
        other.execute("BEGIN IMMEDIATE")
        gate.set()
        waited_for(
            lambda: len(flash_log(caplog, flashes.FILE_BUSY)),
            lambda busy: busy >= 3,
            "the writer meeting the busy file three times",
        )
        other.execute("COMMIT")
    [state] = settled_flashes(app, [item])
    assert (state["flash"]["kind"], state["flash"].get("cause")) == (FAILED, "refused"), (
        f"a refusal met while the library's file was busy is not kept once it is free: {state}"
    )
    assert len(app.model.asked()) == 1, (
        f"a flash whose failure waited for the busy file was asked of the model "
        f"{len(app.model.asked())} times"
    )


def test_a_flash_that_could_not_be_kept_as_failed_is_written_once_asked_for_anew(
    app: App, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A flash fails and cannot be kept as failed, so it stalls; its item's 快讯 is written beside
    # the reader, the item is read again, and its new document's flash asked for is written.
    monkeypatch.setattr(flashes, "FAULT_PAUSE_SECONDS", 0.1)
    fail = AskedFlashes.fail

    def unkept(self: AskedFlashes, item_id: str, flash: Any) -> None:
        raise RuntimeError("a fault of infonium's own")

    monkeypatch.setattr(AskedFlashes, "fail", unkept)
    app.model.reset(
        lambda asked: (
            Rejection(status=HTTPStatus.BAD_REQUEST, body="{}")
            if titled(asked) == "Quillmoor ledger"
            else flash_reply(asked)
        )
    )
    item = app.read("/revised")
    asked_for(app, [item])
    waited_for(
        lambda: len(flash_log(caplog, flashes.UNFAILED)),
        lambda logged: logged == 1,
        "the flash that could not be kept as failed stalling",
    )
    monkeypatch.setattr(AskedFlashes, "fail", fail)
    app.model.reset(flash_reply)
    side_flash(app, item)
    response = app.client.post(f"/api/items/{item}/reading")
    assert response.status_code == HTTPStatus.OK, response.text
    app.settled(item)
    assert kinds(asked_for(app, [item])) == [QUEUED]
    [state] = settled_flashes(app, [item])
    assert state["flash"] == written("Quillmoor revised"), (
        f"the flash of an item that stalled before was not written once asked for anew: {state}"
    )


def test_a_fault_of_infoniums_own_in_keeping_a_flash_fails_it_and_the_queue_goes_on(
    app: App, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    keep_digest = Library.keep_digest
    faults: list[str] = []

    def keeping(self: Library, digest: Any) -> None:
        if not faults:
            faults.append(digest.document_id)
            raise RuntimeError("a fault of infonium's own")
        keep_digest(self, digest)

    monkeypatch.setattr(Library, "keep_digest", keeping)
    app.model.reset(flash_reply)
    items = read_items(app, "unkept", "after-unkept")
    asked_for(app, items)
    states = settled_flashes(app, items)
    told = states[0]["flash"]
    assert (told["kind"], told.get("cause")) == (FAILED, "failed"), (
        f"a flash that could not be kept for a fault of infonium's own is not told as failed: "
        f"{told}"
    )
    assert states[1]["flash"] == written(title_of("after-unkept")), (
        f"the queue did not go on after a fault of infonium's own: {states[1]}"
    )
    [logged] = flash_log(caplog, flashes.FAULT)
    assert logged.levelno == logging.ERROR and logged.exc_info is not None, (
        "a fault of infonium's own is not logged as an error with its traceback"
    )
    asked_for(app, items[:1])
    assert settled_flashes(app, items[:1])[0]["flash"] == written(title_of("unkept")), (
        "a flash that failed for a fault of infonium's own was not written once asked for again"
    )


def test_a_flash_whose_item_is_gone_by_the_time_its_model_answers_is_let_go_quietly(
    start_app: Callable[..., App], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The item is deleted for good while its flash is written, as the library is left once it
    # is: no item, no document, no flash asked for.
    app = start_app()
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    gone, after = read_items(app, "gone", "after-gone")
    asked_for(app, [gone, after])
    requests_made(app, 1, "the request of the flash whose item goes")
    with closing(
        sqlite3.connect(tmp_path / DATA_FOLDER / LIBRARY_FILE, isolation_level=None)
    ) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM asked_flash WHERE item_id = ?", (gone,))
        connection.execute("DELETE FROM document WHERE item_id = ?", (gone,))
        connection.execute("DELETE FROM item WHERE id = ?", (gone,))
        connection.execute("COMMIT")
    gate.set()
    [state] = settled_flashes(app, [after])
    assert state["flash"] == written(title_of("after-gone")), (
        f"the queue did not go on after the item of a flash being written was gone: {state}"
    )
    assert kept_flash_documents(app) == [held_document(app, after)], (
        "a flash was kept of a document that is gone"
    )
    assert len(flash_log(caplog, flashes.GONE)) == 1, "the flash of a gone item was not let go"
    assert not [
        record
        for record in caplog.records
        if record.name == flashes.__name__ and record.levelno >= logging.WARNING
    ], "a flash whose item was gone was told as a fault or a failure"


def test_trashed_flashes_pause_and_resume_after_restore(app: App) -> None:
    gate = Event()
    first, paused, next_item = read_items(app, "first", "paused", "next")
    app.model.reset(holding(gate, lambda title: title == title_of("first")))
    try:
        asked_for(app, [first, paused, next_item])
        requests_made(app, 1, "the flash ahead of the paused item")
        assert app.client.put(f"/api/items/{paused}/trash").status_code == HTTPStatus.OK
        assert flash_states(app, [paused]) == []
        assert asked_for(app, [paused]) == []
        assert (
            app.client.post(f"/api/items/{paused}/digest", json={"style": FLASH}).status_code
            == HTTPStatus.CONFLICT
        )
    finally:
        gate.set()

    flashes_standing(app, [first, next_item], [WRITTEN, WRITTEN])
    assert asked_titles(app) == [title_of("first"), title_of("next")]
    assert app.client.delete(f"/api/items/{paused}/trash").status_code == HTTPStatus.OK
    flashes_standing(app, [paused], [WRITTEN])
    assert asked_titles(app) == [title_of("first"), title_of("next"), title_of("paused")]

    assert app.client.put(f"/api/items/{paused}/trash").status_code == HTTPStatus.OK
    assert flash_states(app, [paused]) == [{"item": paused, "flash": written(title_of("paused"))}]


def test_trash_discards_an_in_flight_flash_and_permanent_deletion_removes_the_job(
    app: App,
) -> None:
    gate = Event()
    doomed, next_item = read_items(app, "doomed", "next")
    app.model.reset(holding(gate, lambda title: title == title_of("doomed")))
    try:
        asked_for(app, [doomed, next_item])
        requests_made(app, 1, "the flash of the item moved to the trash")
        assert app.client.put(f"/api/items/{doomed}/trash").status_code == HTTPStatus.OK
    finally:
        gate.set()

    flashes_standing(app, [next_item], [WRITTEN])
    assert flash_states(app, [doomed]) == []
    assert kept_flash_documents(app) == [held_document(app, next_item)]
    assert queued_rows(app) == [(LOCAL_OWNER, doomed)]
    assert app.client.delete(f"/api/items/{doomed}").status_code == HTTPStatus.NO_CONTENT
    assert queued_rows(app) == []
    assert asked_titles(app) == [title_of("doomed"), title_of("next")]


def test_a_writer_that_ended_is_replaced_once_flashes_wait_again(app: App) -> None:
    app.model.reset(flash_reply)
    ended = Thread(target=lambda: None)
    ended.start()
    ended.join()
    queue = api.flash_queue()
    with queue.turn:
        queue.writers[STANDIN_MODEL] = ended
    [item] = read_items(app, "replaced")
    asked_for(app, [item])
    [state] = settled_flashes(app, [item])
    assert state["flash"] == written(title_of("replaced")), (
        f"a flash waiting for a model whose writer ended was not written: {state}"
    )


def test_an_item_read_again_while_its_flash_is_written_has_both_flashes_in_its_place(
    app: App,
) -> None:
    # The flash written of the document the item held is kept for that document; the flash of
    # the document it holds now is written next, before the flashes asked for after it.
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    item = app.read("/revised")
    before = held_document(app, item)
    [after] = read_items(app, "after-revised")
    asked_for(app, [item, after])
    requests_made(app, 1, "the request of the flash of the item read again")
    response = app.client.post(f"/api/items/{item}/reading")
    assert response.status_code == HTTPStatus.OK, response.text
    app.settled(item)
    now = held_document(app, item)
    assert now != before, "the item read again holds the document it held"
    gate.set()
    states = settled_flashes(app, [item, after])
    assert [state["flash"] for state in states] == [
        written("Quillmoor revised"),
        written(title_of("after-revised")),
    ], f"the item read again is not told the flash of the document it holds now: {states}"
    assert asked_titles(app) == [
        "Quillmoor ledger",
        "Quillmoor revised",
        title_of("after-revised"),
    ], "the flash of the item read again did not keep its place in the queue"
    assert kept_flash_documents(app) == sorted([before, now, held_document(app, after)]), (
        "the flash written of the document the item held is not kept for it"
    )


# The service stopping and starting again.


def test_flashes_that_wait_when_the_service_stops_are_written_once_it_starts_again(
    start_app: Callable[..., App],
) -> None:
    app = start_app()
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    items = read_items(app, "before-stop", "after-stop")
    asked_for(app, items)
    requests_made(app, 1, "the request of the flash being written as the service stops")
    app.stop()
    app.model.reset(flash_reply)
    again = start_app()
    states = settled_flashes(again, items)
    assert [state["flash"] for state in states] == [
        written(title_of("before-stop")),
        written(title_of("after-stop")),
    ], f"the flashes that waited as the service stopped were not written: {states}"
    assert asked_titles(again) == [title_of("before-stop"), title_of("after-stop")], (
        "the flashes that waited were not written in the order they were asked for"
    )


@pytest.mark.usefixtures("quick_attempts")
def test_a_flash_whose_model_cannot_be_made_after_a_start_fails_as_unreachable_and_is_asked_again(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The flashes are asked of one of GLM's models, and the service starts again without GLM's
    # key: the one that waited fails, and asked for again it is written by the model of digests
    # the owner has now.
    app = start_app()
    monkeypatch.setattr(api.settings, "glm_api_key", SecretStr(GLM_KEY))
    changed(app, {"answering_model": api.settings.glm_models[0]})
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    items = read_items(app, "glm-written", "glm-waiting")
    asked_for(app, items)
    requests_made(app, 1, "the request of the first flash asked of GLM's model")
    app.stop()
    app.model.reset(flash_reply)
    again = start_app()
    monkeypatch.setattr(api.settings, "glm_api_key", None)
    states = settled_flashes(again, items)
    assert [(state["flash"]["kind"], state["flash"].get("cause")) for state in states] == [
        (FAILED, "unreachable"),
        (FAILED, "unreachable"),
    ], f"flashes whose model cannot be made are not told as unreachable: {states}"
    assert "INFONIUM_GLM_API_KEY" in states[0]["flash"]["reason"], (
        f"the admin is not told what the model lacks: {states[0]}"
    )
    assert again.model.asked() == [], "a model was asked that could not be made"
    asked_for(again, items)
    assert [state["flash"] for state in settled_flashes(again, items)] == [
        written(title_of("glm-written")),
        written(title_of("glm-waiting")),
    ], "flashes that failed for their model were not written by the owner's model now"
    assert {asked.body["model"] for asked in again.model.asked()} == {STANDIN_MODEL}


# 自动写快讯.


def test_auto_flash_is_off_until_turned_on_and_then_writes_the_flash_of_what_subscriptions_bring(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    app = subscribing_app
    app.model.reset(flash_reply)
    assert preferences(app)["auto_flash"] is False, "自动写快讯 is not off for a new owner"
    old = page_posting(app, "auto-old")
    feed = served_feed(feeds, "auto", [old])
    view = subscribed(app, feed, admit=1)
    admissions_ended(app, view["id"])
    old_item = item_identity(LOCAL_OWNER, old.address)
    assert kinds(flash_states(app, [old_item])) == [UNWRITTEN], (
        "the flash of an item a subscription brought was asked for with 自动写快讯 off"
    )
    assert changed(app, {"auto_flash": True})["auto_flash"] is True
    [by_hand] = read_items(app, "auto-by-hand")
    new = page_posting(app, "auto-new")
    served_feed(feeds, "auto", [new, old])
    at = feeds.clock.advance(STEP)
    poll_by_hand(app, view["id"])
    polled(app, view["id"], at)
    admissions_ended(app, view["id"])
    new_item = item_identity(LOCAL_OWNER, new.address)
    [state] = settled_flashes(app, [new_item])
    assert state["flash"] == written(new.title), (
        f"the flash of an item a subscription brought with 自动写快讯 on was not written: {state}"
    )
    assert kinds(flash_states(app, [old_item, by_hand])) == [UNWRITTEN, UNWRITTEN], (
        "自动写快讯 wrote the flash of an item imported by hand, or brought before it was on"
    )
    assert asked_titles(app) == [new.title]


def test_turning_auto_flash_off_leaves_the_flashes_it_asked_for_to_be_written(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    app = subscribing_app
    gate = Event()
    app.model.reset(holding(gate, lambda title: True))
    changed(app, {"auto_flash": True})
    postings = [page_posting(app, "off-new"), page_posting(app, "off-old")]
    view = subscribed(app, served_feed(feeds, "off", postings), admit=2)
    admissions_ended(app, view["id"])
    items = [item_identity(LOCAL_OWNER, posting.address) for posting in postings]
    waited_for(
        lambda: sorted(kinds(flash_states(app, items))),
        lambda standing: standing == [QUEUED, WRITING],
        "one flash 自动写快讯 asked for being written and the other waiting",
    )
    changed(app, {"auto_flash": False})
    assert sorted(kinds(flash_states(app, items))) == [QUEUED, WRITING], (
        "turning 自动写快讯 off changed the flashes it asked for"
    )
    gate.set()
    assert kinds(settled_flashes(app, items)) == [WRITTEN, WRITTEN], (
        "a flash that waited as 自动写快讯 was turned off was not written"
    )


# Libraries kept before flashes.


def test_a_library_kept_before_flashes_tells_none_written_and_writes_one_asked_for(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    data = tmp_path / DATA_FOLDER
    data.mkdir()
    shutil.copyfile(KEPT_FILE, data / LIBRARY_FILE)
    app = start_app()
    app.model.reset(flash_reply)
    read = {}
    for owner in (LOCAL_OWNER, OTHER_OWNER):
        with as_owner(owner):
            entries = app.client.get("/api/items").json()
            read[owner] = [entry["id"] for entry in entries if entry["reading"]["kind"] == "read"]
            states = flash_states(app, read[owner])
        assert read[owner] and kinds(states) == [UNWRITTEN] * len(read[owner]), (
            f"the items of a library kept before flashes are not told as without one: {states}"
        )
    first = read[LOCAL_OWNER][0]
    asked_for(app, [first])
    [state] = settled_flashes(app, [first])
    assert state["flash"]["kind"] == WRITTEN, f"a flash asked for was not written: {state}"


def test_preferences_kept_before_auto_flash_have_it_off_and_take_it_on(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    app = start_app()
    changed(app, {"reading_language": "English"})
    app.stop()
    # The row is kept as a service before 自动写快讯 kept it, without a word of it.
    library = tmp_path / DATA_FOLDER / LIBRARY_FILE
    with closing(sqlite3.connect(library)) as connection, connection:
        [(body,)] = connection.execute("SELECT body FROM preference").fetchall()
        chosen = json.loads(body)
        del chosen["auto_flash"]
        connection.execute("UPDATE preference SET body = ?", (json.dumps(chosen),))
    again = start_app()
    view = preferences(again)
    assert (view["auto_flash"], view["reading_language"]) == (False, "English"), (
        f"preferences kept before 自动写快讯 are not read with it off and as chosen: {view}"
    )
    assert changed(again, {"auto_flash": True})["auto_flash"] is True


# The pace of GLM's endpoint.


@pytest.mark.pace
def test_flashes_of_a_glm_model_keep_its_pace_and_a_readers_digest_goes_before_them(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api.settings, "glm_api_key", SecretStr(GLM_KEY))
    monkeypatch.setattr(api.settings, "glm_requests_per_minute", GLM_REQUESTS_A_MINUTE)
    changed(app, {"answering_model": api.settings.glm_models[0]})
    arrivals: list[tuple[str, float]] = []

    def respond(asked: Asked) -> Reply:
        arrivals.append((titled(asked), time.monotonic()))
        return flash_reply(asked)

    app.model.reset(respond)
    queued = read_items(app, "g1", "g2", "g3")
    [reader] = read_items(app, "reader")
    asked_for(app, queued)
    requests_made(app, 1, "the request of the first flash")
    digest = app.client.post(f"/api/items/{reader}/digest", json={"style": "overview"})
    assert digest.status_code == HTTPStatus.OK, f"a reader's digest failed: {digest.text}"
    settled_flashes(app, queued)
    assert [title for title, _ in arrivals] == [
        title_of(name) for name in ["g1", "reader", "g2", "g3"]
    ], "a reader's digest waited behind flashes asked of the same endpoint"
    interval = 60 / GLM_REQUESTS_A_MINUTE
    gaps = [later - earlier for (_, earlier), (_, later) in pairwise(arrivals)]
    assert min(gaps) >= interval - EARLY, (
        f"requests to GLM's endpoint came {gaps} s apart, at a pace of one every {interval} s"
    )
