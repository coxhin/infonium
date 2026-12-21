import shutil
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from threading import Barrier
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from infonium import api
from infonium.deletion import release_table
from infonium.flashes import asked_flash_table
from infonium.library import LIBRARY_FILE, LOCAL_OWNER, publication_table
from infonium.marks import reading_mark_table, trash_table
from infonium.note import deleted_citation_table, note_passage_table, note_pin_table, note_table
from infonium.pdf_collection import assessment_table, work_digest_table
from infonium.pdf_recognition import pending_table
from infonium.plugin_items import digest_budget, submission
from infonium.subscriptions.subscription import resumption_table
from tests.before_marks import entry_before_marks, note_before_deletions
from tests.library_before_digest_styles import DATA_FOLDER
from tests.library_before_pins import (
    ANSWERS,
    KEPT_FILE,
    OTHER_OWNER,
    AnswersBeforePins,
    OwnerNotes,
    owner_notes,
)
from tests.notebook import PINNED, SCRIPTS, instant, note_before_pins, passage, refusal
from tests.service import App, as_owner, keep_sources, new_owner
from tests.test_notes import (
    CLOCK_STEP_SECONDS,
    EXAMPLES,
    NOWHERE_NOTE,
    assert_failure,
    note_draft,
    note_of,
    notes,
    put,
    rewritten,
    written,
)
from tests.test_subscriptions_kept import (
    INDEX_TABLES,
    VIRTUAL_TABLE,
    library_file,
    rows_of,
    tables_of,
)

# The judgments of the pins brief's requirements (P1 to P5) through the service's endpoints: a
# note is pinned and unpinned apart from its writing, for its owner alone, and a library kept
# before notes could be pinned, by the service of commit 87940dc, opens with none pinned.
NOTES = 4
# The tables a note is kept in.
NOTE_TABLES = [note_table.name, note_passage_table.name, note_pin_table.name]
OWNERS = (LOCAL_OWNER, OTHER_OWNER)
# What a writer of a note does between two of its drafts, or sends as its next draft: the text
# it holds again, or another.
WRITER_STEPS = ("pin", "unpin", "the same text", "another text")
# Requests to pin that do not say, as true or false, whether the note is to be pinned.
MALFORMED_PINNINGS = [{}, {PINNED: "true"}, {PINNED: 1}, {PINNED: None}, [True], {"pin": True}]
# How many times a note is pinned twice and removed at the same moment, each time another note.
RACED_TRIALS = 30
RACED_PINNINGS = 2


def pin_path(note: str) -> str:
    return f"/api/notes/{note}/pinned"


def pinning(app: App, note: str, pinned: bool) -> httpx2.Response:
    return app.client.put(pin_path(note), json={PINNED: pinned})


def pinned_entry(app: App, note: str, pinned: bool) -> dict[str, Any]:
    # A note pinned or unpinned as a test needs; the test fails here when it is not.
    response = pinning(app, note, pinned)
    if response.status_code != HTTPStatus.OK:
        pytest.fail(f"a note a test needs pinned or unpinned was refused: {response.text}")
    entry: dict[str, Any] = response.json()
    return entry


def compared_refusals(app: App, note: str, pinned: bool) -> tuple[Any, Any]:
    # A pinning of the note given and of one that is not there, as each is refused.
    return (
        refusal(pinning(app, note, pinned), note),
        refusal(pinning(app, NOWHERE_NOTE, pinned), NOWHERE_NOTE),
    )


def assert_refused_as_none(refusals: dict[bool, tuple[Any, Any]], whose: str) -> None:
    for pinned, (of_note, of_none) in refusals.items():
        asked = "pinning" if pinned else "unpinning"
        assert of_note[0] == HTTPStatus.NOT_FOUND, f"{asked} {whose} was not refused as not found"
        assert of_note == of_none, (
            f"{asked} {whose} is told apart from a note that is not there: {of_note} against "
            f"{of_none}"
        )


def defined_tables(file: Path) -> dict[str, str]:
    # Each table of a library's file but the index's, which the index makes and fills as it
    # needs, with the statement that made it.
    return {
        table: made for table, made in tables_of(file).items() if not table.startswith(INDEX_TABLES)
    }


def kept_tables(file: Path) -> list[str]:
    # The tables of a library's file whose rows the service keeps as they are.
    return [
        table for table, made in defined_tables(file).items() if not made.startswith(VIRTUAL_TABLE)
    ]


@given(steps=st.lists(st.tuples(st.integers(0, NOTES - 1), st.booleans()), max_size=10))
@EXAMPLES
def test_a_note_is_pinned_and_unpinned_as_asked_and_says_when_it_was_pinned(
    app: App, steps: list[tuple[int, bool]]
) -> None:
    """P1, P3: each pinning answers the note's entry, saying when it was pinned as it was, or
    not pinned; a note newly pinned is pinned at the time it is asked, a note pinned again keeps
    that time, and an unpinned one is not pinned, unpinned again or not; the times put the
    pinned notes in the order they were pinned; and the list and each note say the same."""
    owner = new_owner()
    with as_owner(owner):
        made = [
            written(app, note_draft(f"Note {number}", f"text {number}", []))
            for number in range(NOTES)
        ]
        listed_before = notes(app)
        entry_of = {entry["id"]: entry for entry in listed_before}
        # When each pinned note was pinned, in the order they were pinned.
        pins: dict[str, str] = {}
        for index, pinned in steps:
            note = made[index]["id"]
            before = datetime.now(UTC)
            entry = pinned_entry(app, note, pinned)
            after = datetime.now(UTC)
            if pinned and note not in pins:
                assert entry[PINNED] is not None, "P1: a note pinned is not said to be pinned"
                assert before <= instant(entry[PINNED]) <= after, (
                    "P1: a note is not pinned at the time it was asked to be"
                )
                pins[note] = entry[PINNED]
            elif not pinned:
                pins.pop(note, None)
            assert entry == {**entry_of[note], PINNED: pins.get(note)}, (
                "P1, P3: a pinning does not answer the note's entry as it was, saying when it was "
                "first pinned, or that it is not pinned"
            )
            time.sleep(CLOCK_STEP_SECONDS)
        listed = notes(app)
        views = [note_of(app, view["id"]) for view in made]
    assert all(view[PINNED] is None for view in made), "P1: a new note is pinned"
    assert listed == [{**entry, PINNED: pins.get(entry["id"])} for entry in listed_before], (
        "P1, P2: the notes are not listed as they were, in their order, each saying when it was "
        "pinned or that it is not"
    )
    assert views == [{**view, PINNED: pins.get(view["id"])} for view in made], (
        "P1, P2: a note is not as it was written, saying when it was pinned or that it is not"
    )
    assert sorted(pins, key=lambda note: instant(pins[note]), reverse=True) == list(
        reversed(pins)
    ), "P1: the times of the pinned notes do not put the one pinned last first"


@given(steps=st.lists(st.sampled_from(WRITER_STEPS), min_size=1, max_size=8))
@EXAMPLES
def test_a_writer_holding_a_notes_edition_has_its_next_draft_taken_after_any_pinning(
    app: App, steps: list[str]
) -> None:
    """P2: pinning and unpinning change neither the note's text, nor its edition, nor when it
    was changed: a draft of the edition the writer holds is still stale, the next edition is
    taken, and a rewrite, of the same text or of another, leaves the pin as it was."""
    owner = new_owner()
    blocks = [SCRIPTS[0], SCRIPTS[1]]
    [source] = keep_sources(app.store, owner, [("Pinned", blocks)])
    linked = [("a", passage(source.document, blocks, [(0, 0, 3)]))]
    with as_owner(owner):
        # The note as its writer last had it answered.
        held = written(app, note_draft("Draft 0", "[it](passage:a)", linked))
        pin: str | None = None
        for number, step in enumerate(steps, start=1):
            time.sleep(CLOCK_STEP_SECONDS)
            if step in ("pin", "unpin"):
                entry = pinned_entry(app, held["id"], step == "pin")
                if step == "unpin":
                    pin = None
                elif pin is None:
                    pin = entry[PINNED]
                    assert pin is not None, "P1: a note pinned is not said to be pinned"
                assert entry[PINNED] == pin, (
                    f"P3: a {step} does not say when the note was first pinned, or that it is not"
                )
                assert note_of(app, held["id"]) == {**held, PINNED: pin}, (
                    f"P2: a {step} changed the note's text, its edition or when it was changed"
                )
                assert_failure(
                    put(app, held["id"], note_draft("Stale", "", [], held["edition"])),
                    HTTPStatus.PRECONDITION_FAILED,
                    f"a draft of the edition the note held before a {step}",
                )
                continue
            title = held["title"] if step == "the same text" else f"Draft {number}"
            response = put(
                app, held["id"], note_draft(title, held["markdown"], linked, held["edition"] + 1)
            )
            assert response.status_code == HTTPStatus.OK, (
                f"P2: the writer's next draft after {steps[: number - 1]} was refused: "
                f"{response.text}"
            )
            view = response.json()
            if step == "the same text":
                assert view == {**held, "edition": held["edition"] + 1, PINNED: pin}, (
                    "a draft of the same text changed more than the note's edition, or its pin"
                )
            else:
                assert (view["title"], view[PINNED]) == (title, pin), (
                    "P2: a rewrite was not taken, or changed the note's pin"
                )
                assert instant(view["changed"]) > instant(held["changed"]), (
                    "a rewrite of another text did not move when the note was changed"
                )
            held = view
        [entry] = notes(app)
    assert (entry["changed"], entry[PINNED]) == (held["changed"], pin), (
        "P2: the list does not give the note as it was last changed and pinned"
    )


def test_pinning_a_pinned_note_or_unpinning_an_unpinned_one_changes_nothing(
    app: App, tmp_path: Path
) -> None:
    """P3: a pinned note pinned again and a note that is not pinned unpinned are answered as
    they were, and the library's file holds what it held."""
    blocks = [SCRIPTS[0]]
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Linked", blocks)])
    pinned = written(
        app,
        note_draft(
            "Pinned", "[a](passage:a)", [("a", passage(source.document, blocks, [(0, 0, 3)]))]
        ),
    )
    loose = written(app, note_draft("Not pinned", "", []))
    first = pinned_entry(app, pinned["id"], True)
    file = library_file(tmp_path)
    held = rows_of(file, NOTE_TABLES)
    listed = notes(app)
    time.sleep(CLOCK_STEP_SECONDS)
    assert pinned_entry(app, pinned["id"], True) == first, "P3: pinning a pinned note changed it"
    assert pinned_entry(app, loose["id"], False) == next(
        entry for entry in listed if entry["id"] == loose["id"]
    ), "P3: unpinning a note that is not pinned changed it"
    assert notes(app) == listed, "P3: pinning again or unpinning again changed the list of notes"
    assert rows_of(file, NOTE_TABLES) == held, (
        "P3: pinning again or unpinning again changed what the library's file holds of notes"
    )
    assert len(held[note_pin_table.name]) == 1, "the library's file does not hold the one pin"


@pytest.mark.parametrize("body", MALFORMED_PINNINGS, ids=repr)
def test_a_pinning_that_does_not_say_true_or_false_is_refused_and_changes_nothing(
    app: App, body: object
) -> None:
    kept = written(app, note_draft("Kept", "", []))
    listed = notes(app)
    response = app.client.put(pin_path(kept["id"]), json=body)
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, (
        f"a pinning of {body!r} was not refused as malformed: {response.status_code}"
    )
    assert notes(app) == listed, f"a pinning of {body!r} that was refused changed the note"


def test_another_owner_can_neither_see_nor_change_a_notes_pin(app: App) -> None:
    """P4: another owner pinning or unpinning a note of the owner's is refused as a note that is
    not there is; neither owner is shown the other's notes or pins, and each pin stays as its
    owner left it."""
    mine = written(app, note_draft("Mine", "", []))
    my_entry = pinned_entry(app, mine["id"], True)
    other = new_owner()
    with as_owner(other):
        theirs = written(app, note_draft("Theirs", "", []))
        their_entry = pinned_entry(app, theirs["id"], True)
        refusals = {pinned: compared_refusals(app, mine["id"], pinned) for pinned in (True, False)}
        their_list = notes(app)
    assert my_entry[PINNED] and their_entry[PINNED], "P1: an owner's note was not pinned"
    assert_refused_as_none(refusals, "another owner's note")
    assert their_list == [their_entry], "P4: an owner's notes hold another owner's, or its pin"
    assert notes(app) == [my_entry], "P4: an owner's notes hold another owner's, or its pin"
    assert note_of(app, mine["id"])[PINNED] == my_entry[PINNED], "P4: another owner moved a pin"


def test_a_removed_pinned_note_takes_its_pin_with_it(app: App, tmp_path: Path) -> None:
    """P3: a pinned note removed is gone with its pin: pinning or unpinning it is refused as a
    note that is not there is, the library's file names it nowhere, and the other notes keep
    their pins."""
    blocks = [SCRIPTS[0]]
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Linked", blocks)])
    gone = written(
        app, note_draft("Gone", "", [("a", passage(source.document, blocks, [(0, 0, 3)]))])
    )
    kept = written(app, note_draft("Kept", "", []))
    pinned_entry(app, gone["id"], True)
    kept_entry = pinned_entry(app, kept["id"], True)
    file = library_file(tmp_path)
    tables = kept_tables(file)
    naming = [
        table
        for table, rows in rows_of(file, tables).items()
        if any(gone["id"] in repr(row) for row in rows)
    ]
    assert set(naming) == set(NOTE_TABLES), f"the note is not kept in the tables of notes: {naming}"
    assert app.client.delete(f"/api/notes/{gone['id']}").status_code == HTTPStatus.NO_CONTENT, (
        "a pinned note was not removed"
    )
    assert_refused_as_none(
        {pinned: compared_refusals(app, gone["id"], pinned) for pinned in (True, False)},
        "a removed note",
    )
    assert notes(app) == [kept_entry], "P3: removing a pinned note changed another's pin"
    naming = [
        table
        for table, rows in rows_of(file, tables).items()
        if any(gone["id"] in repr(row) for row in rows)
    ]
    assert naming == [], f"P3: the library's file still names a removed note in {naming}"


def test_a_note_pinned_as_it_is_removed_is_pinned_or_gone_and_never_fails(
    app: App, tmp_path: Path
) -> None:
    """P3: pinnings of a note sent at the same moment as its removal, many times over: each pinning
    is answered as taken or as for a note that is not there, never as a fault, each removal is
    taken, and the notes are gone with their pins."""
    # A client that is answered a fault of the service as a browser is.
    racing = TestClient(api.app, raise_server_exceptions=False)
    barrier = Barrier(RACED_PINNINGS + 1)

    def sent(request: tuple[str, str]) -> int:
        method, path = request
        barrier.wait()
        body = {PINNED: True} if method == "PUT" else None
        return racing.request(method, path, json=body).status_code

    answered: list[list[int]] = []
    with ThreadPoolExecutor(max_workers=RACED_PINNINGS + 1) as pool:
        for trial in range(RACED_TRIALS):
            note = written(app, note_draft(f"Raced {trial}", "", []))["id"]
            pinning = ("PUT", pin_path(note))
            removal = ("DELETE", f"/api/notes/{note}")
            answered.append(list(pool.map(sent, [*[pinning] * RACED_PINNINGS, removal])))
    pinnings = Counter(status for statuses in answered for status in statuses[:RACED_PINNINGS])
    assert set(pinnings) <= {HTTPStatus.OK, HTTPStatus.NOT_FOUND}, (
        f"P3: pinnings sent as their note was removed were answered {dict(pinnings)}"
    )
    removals = Counter(statuses[RACED_PINNINGS] for statuses in answered)
    assert removals == {HTTPStatus.NO_CONTENT: RACED_TRIALS}, (
        f"P3: removals sent as their note was pinned were answered {dict(removals)}"
    )
    assert notes(app) == [], "P3: a note pinned as it was removed is still listed"
    left = rows_of(library_file(tmp_path), NOTE_TABLES)
    assert left == {table: [] for table in NOTE_TABLES}, (
        f"P3: the library's file keeps a note pinned as it was removed, or its pin: {left}"
    )


# P5: a library kept before notes could be pinned.


def opened_before_pins(
    start_app: Callable[..., App], tmp_path: Path
) -> tuple[App, AnswersBeforePins]:
    # The service started on a copy of the library kept before pins, and what the service of
    # 87940dc answered about it.
    answers = AnswersBeforePins.model_validate_json(ANSWERS.read_text(encoding="utf-8"))
    data = tmp_path / DATA_FOLDER
    data.mkdir()
    shutil.copyfile(KEPT_FILE, data / LIBRARY_FILE)
    return start_app(), answers


def answered_as_before(now: OwnerNotes) -> OwnerNotes:
    # What an owner is answered now, as it was answered before pins: no note pinned, and none
    # saying when it was; no item marked or in the trash, and no note citing a deleted item.
    return now.model_copy(
        update={
            "notes": [note_before_pins(entry) for entry in now.notes],
            "note_views": {
                note: note_before_deletions(note_before_pins(view))
                for note, view in now.note_views.items()
            },
            "items": [entry_before_marks(entry) for entry in now.items],
        }
    )


def answered_owners(app: App) -> dict[str, OwnerNotes]:
    answers: dict[str, OwnerNotes] = {}
    for owner in OWNERS:
        with as_owner(owner):
            answers[owner] = owner_notes(app)
    return answers


def test_a_library_kept_before_pins_opens_with_no_note_pinned_and_answers_as_it_did(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    """P5: the library that 87940dc kept answers both owners their notes, each note, their
    items, highlights and folders as it did, with no note pinned."""
    app, answers = opened_before_pins(start_app, tmp_path)
    assert set(answers.owners) == set(OWNERS), "the library kept is not of the owners judged"
    for owner, now in answered_owners(app).items():
        before = answers.owners[owner]
        assert before.notes, f"the library kept holds no notes of {owner}"
        assert [entry[PINNED] for entry in now.notes] == [None] * len(before.notes), (
            "P5: a note of a library kept before pins is pinned"
        )
        as_before = answered_as_before(now)
        for part in OwnerNotes.model_fields:
            assert getattr(as_before, part) == getattr(before, part), (
                f"P5: the {part} of a library kept before pins are not answered as they were, "
                "apart from when a note was pinned"
            )


def test_a_library_kept_before_pins_opened_twice_is_as_it_was_opened_once(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    """P5: once the service has opened the library that 87940dc kept, every table it held is
    defined as it was and holds the rows it held, the index's aside, and the one table added
    holds no pin; opening it again leaves its tables and rows as they were and answers as the
    first opening did."""
    file = library_file(tmp_path)
    file.parent.mkdir()
    shutil.copyfile(KEPT_FILE, file)
    tables = defined_tables(file)
    compared = kept_tables(file)
    held = rows_of(file, compared)
    assert held[note_table.name] and held[note_passage_table.name], "the library holds no notes"
    app = start_app()
    first = answered_owners(app)
    app.stop()
    app.store.close()
    once = defined_tables(file)
    assert set(once) - set(tables) == {
        note_pin_table.name,
        resumption_table.name,
        publication_table.name,
        reading_mark_table.name,
        trash_table.name,
        deleted_citation_table.name,
        release_table.name,
        asked_flash_table.name,
        assessment_table.name,
        pending_table.name,
        work_digest_table.name,
        digest_budget.name,
        submission.name,
    }, f"P5: unexpected tables added to the old library: {sorted(set(once) - set(tables))}"
    assert {table: once[table] for table in tables} == tables, (
        "P5: opening a library kept before pins changed how one of its tables is defined"
    )
    rows = rows_of(file, kept_tables(file))
    assert {table: rows[table] for table in compared} == held, (
        "P5: opening a library kept before pins changed the rows of one of its tables"
    )
    assert rows[note_pin_table.name] == [], "P5: a library kept before pins was given a pin"
    assert (
        rows[assessment_table.name]
        == rows[work_digest_table.name]
        == rows[pending_table.name]
        == []
    )
    assert rows[digest_budget.name] == rows[submission.name] == []
    again = start_app()
    second = answered_owners(again)
    again.stop()
    again.store.close()
    assert defined_tables(file) == once, "P5: opening the library again changed its tables"
    assert rows_of(file, kept_tables(file)) == rows, "P5: opening the library again changed rows"
    assert second == first, "P5: the library opened again does not answer as it did once"


def test_a_library_kept_before_pins_takes_pins_that_its_notes_keep_through_a_rewrite(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    """P1, P2, P3, P5: in the library that 87940dc kept, each of the owner's notes is pinned;
    one, written again at its next edition, stays pinned; another, removed, is gone with its
    pin; the pins are kept over a restart; and the other owner's note is not pinned."""
    app, answers = opened_before_pins(start_app, tmp_path)
    views = answers.owners[LOCAL_OWNER].note_views
    pins = {note: pinned_entry(app, note, True)[PINNED] for note in views}
    assert all(pins.values()), "P1, P5: a note of a library kept before pins was not pinned"
    rewrite = next(view for view in views.values() if view["edition"] > 1)
    empty = next(view for view in views.values() if not view["title"] and not view["passages"])
    later = rewritten(
        app, rewrite["id"], note_draft(rewrite["title"], "改写过了。", [], rewrite["edition"] + 1)
    )
    assert (later["markdown"], later[PINNED]) == ("改写过了。", pins[rewrite["id"]]), (
        "P2, P5: a pinned note of a library kept before pins was not rewritten, or lost its pin"
    )
    assert app.client.delete(f"/api/notes/{empty['id']}").status_code == HTTPStatus.NO_CONTENT, (
        "P3, P5: a pinned note of a library kept before pins was not removed"
    )
    del pins[empty["id"]]
    listed = notes(app)
    assert {entry["id"]: entry[PINNED] for entry in listed} == pins, (
        "P1, P5: the notes of a library kept before pins do not say when they were pinned"
    )
    app.stop()
    again = start_app()
    assert notes(again) == listed, "the pins of the notes are not as they were after a restart"
    with as_owner(OTHER_OWNER):
        assert [entry[PINNED] for entry in notes(again)] == [None], (
            "P4, P5: pinning the owner's notes pinned another owner's"
        )
