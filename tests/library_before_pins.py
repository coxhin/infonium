import shutil
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from infonium.library import LIBRARY_FILE, LOCAL_OWNER
from tests.library_before_digest_styles import DATA_FOLDER, HARBOUR, WRITE_AHEAD_LOG, answered
from tests.notebook import marked_view, phrase_passage, reread
from tests.service import LEDGER, App, article, as_owner
from tests.test_notes import note_draft, rewritten, written

# A library that the service of commit 87940dc kept, the last before notes could be pinned, for
# the judgments that open it in tests/test_pins.py. Its folder holds the library's file alone,
# and in answers.json what that service answered each owner of their notes, items, highlights
# and folders. The snapshots are left out: no judgment of it asks for a source. The local owner
# has a note of passages in two pages, written again at a later edition; a note without a title,
# text or passages; a note whose passages lie in a page read again since, one of them lost in its
# new reading; a highlight with a comment; and a folder that holds a page. Another owner has a
# page and a note of their own. The folder was made by running this file alone,
# `uv run pytest tests/library_before_pins.py`, at that commit: it is not collected otherwise,
# for its name is not that of a test module.
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "library_before_pins"
KEPT_FILE = FIXTURE / LIBRARY_FILE
ANSWERS = FIXTURE / "answers.json"
# The owner beside the local one, by a name the judgments ask as.
OTHER_OWNER = "d37a02c27d0d43e1b1dda653bc7ae5ec"
# Long enough for the clock to move between two writings, so that the notes are listed in the
# order they were last changed.
CLOCK_STEP_SECONDS = 0.01
LEDGER_PAGE = "pins-ledger"
HARBOUR_PAGE = "pins-harbour"
THEIR_PAGE = "pins-their-ledger"
FERRY = LEDGER[:4]
# What the ledger says the second time it is read, in place of the paragraph about its keeper.
RETOLD = (
    "Nobody wrote down who kept the ledger in those winters, says a later chronicle of the harbour."
)


class OwnerNotes(BaseModel):
    # What the service answered one owner: the list of notes, each note by its id, and beside
    # them the list of items, the highlights of the library and the folders.
    notes: list[dict[str, Any]]
    note_views: dict[str, dict[str, Any]]
    items: list[dict[str, Any]]
    highlights: list[dict[str, Any]]
    folders: list[dict[str, Any]]


class AnswersBeforePins(BaseModel):
    owners: dict[str, OwnerNotes]


def owner_notes(app: App) -> OwnerNotes:
    notes = answered(app, "/api/notes")
    return OwnerNotes(
        notes=notes,
        note_views={note["id"]: answered(app, f"/api/notes/{note['id']}") for note in notes},
        items=answered(app, "/api/items"),
        highlights=answered(app, "/api/highlights"),
        folders=answered(app, "/api/folders"),
    )


def test_make_the_library_kept_before_pins(app: App, tmp_path: Path) -> None:
    ledger = app.read_page(LEDGER_PAGE, article("Quillmoor ledger", FERRY))
    harbour = app.read_page(HARBOUR_PAGE, article("Quillmoor harbour book", HARBOUR))
    late = phrase_passage(app, ledger, [(FERRY[2], "forty-one nights")])
    quay = phrase_passage(app, harbour, [(HARBOUR[1], "the new quay")])
    crossings = written(
        app,
        note_draft("渡船为何晚点", "第三个冬季有[四十一个夜晚](passage:a)晚点。", [("a", late)]),
    )
    time.sleep(CLOCK_STEP_SECONDS)
    written(app, note_draft("", "", []))
    time.sleep(CLOCK_STEP_SECONDS)
    keeper = phrase_passage(app, ledger, [(FERRY[1], "Odalys Brenn")])
    later = phrase_passage(app, ledger, [(FERRY[3], "half past eight")])
    written(
        app,
        note_draft(
            "Who kept the ledger",
            "[She](passage:k) kept it, and the ferry left at [half past eight](passage:e) later.",
            [("k", keeper), ("e", later)],
        ),
    )
    time.sleep(CLOCK_STEP_SECONDS)
    rewritten(
        app,
        crossings["id"],
        note_draft(
            "渡船为何晚点",
            "第三个冬季有[四十一个夜晚](passage:a)晚点\N{FULLWIDTH COMMA}"
            "货运后来搬到了[新码头](passage:b)。",
            [("a", late), ("b", quay)],
            edition=2,
        ),
    )
    marked_view(
        app,
        harbour,
        phrase_passage(app, harbour, [(HARBOUR[0], "salt herring")]),
        "盐渍鲱鱼数了两遍。",
    )
    folder = app.client.post("/api/folders", json={"name": "Harbour"})
    assert folder.status_code == HTTPStatus.OK, f"the folder was not made: {folder.text}"
    placed = app.client.put(
        "/api/placements", json={"folder": folder.json()["id"], "items": [harbour]}
    )
    assert placed.status_code == HTTPStatus.NO_CONTENT, f"the page was not placed: {placed.text}"
    reread(
        app,
        ledger,
        LEDGER_PAGE,
        article("Quillmoor ledger, retold", (FERRY[0], RETOLD, FERRY[2], FERRY[3])),
    )
    with as_owner(OTHER_OWNER):
        theirs = app.read_page(THEIR_PAGE, article("Quillmoor ledger of theirs", LEDGER[:2]))
        nine = phrase_passage(app, theirs, [(LEDGER[0], "a quarter past nine")])
        written(app, note_draft("Theirs", "It left at [nine](passage:n).", [("n", nine)]))
    owners: dict[str, OwnerNotes] = {}
    for owner in (LOCAL_OWNER, OTHER_OWNER):
        with as_owner(owner):
            owners[owner] = owner_notes(app)
    assert [len(owners[owner].notes) for owner in owners] == [3, 1], (
        "the owners do not hold the notes written for them"
    )
    lost = [
        linked["id"]
        for view in owners[LOCAL_OWNER].note_views.values()
        for linked in view["passages"]
        if linked["standing"]["kind"] == "lost"
    ]
    assert lost == ["k"], f"the keeper's passage alone is not lost in the new reading: {lost}"
    app.stop()
    app.store.close()
    data = tmp_path / DATA_FOLDER
    assert not (data / WRITE_AHEAD_LOG).exists(), "the library's log was left beside its file"
    FIXTURE.mkdir(parents=True)
    shutil.copyfile(data / LIBRARY_FILE, KEPT_FILE)
    ANSWERS.write_text(
        AnswersBeforePins(owners=owners).model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
