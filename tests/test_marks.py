import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy

from infonium import api
from infonium.accounts.account import AccountStore
from infonium.accounts.throttle import Throttle
from infonium.anchor import Anchor
from infonium.announcement import Announcement
from infonium.chat import Answer, CitedSource, Turn
from infonium.citing import Statement
from infonium.deletion import SWEEP_INTERVAL, TrashSweeper
from infonium.digest import Digest, RecipeChoice
from infonium.item_conversation import item_turns
from infonium.library import LIBRARY_FILE, LOCAL_OWNER, Library
from infonium.library_conversation import library_turns
from infonium.marks import TRASH_KEPT
from infonium.recipe import DigestStyle
from infonium.search import words_table_name
from infonium.shelf import Running, TranslationRecord, TranslationShelf, Unsurveyed
from infonium.speakers.given import GIVEN_NAME_FORMAT, GivenName, given_name_table
from infonium.speakers.namer import AwaitedNames, AwaitedNaming
from infonium.translation import Segment, TranslatedBlock
from tests.embedding_standin import EmbeddingStandin
from tests.feed_standin import Clock, FeedStandin
from tests.foldering import entries, made_folder, placed
from tests.library_before_digest_styles import DATA_FOLDER
from tests.library_before_pins import KEPT_FILE, OTHER_OWNER
from tests.notebook import document_of, marked_view, phrase_passage, refusal, reread
from tests.service import FILLER, SITE, App, article, as_owner
from tests.subscribing import (
    admissions_ended,
    every_posting,
    page_posting,
    poll_by_hand,
    polled,
    served_feed,
    subscribed,
    subscription_path,
    viewed,
)
from tests.test_accounts import ADMIN, PASSWORD, THERE, Served, registered
from tests.test_notes import note_draft, note_of, rewritten, written
from tests.test_pictures import PNG, drawing, name_of

# Reading marks, the trash and deleting for good, through the service's endpoints.
LATER = "later"
ARCHIVE = "archive"
ITEMS = "/api/items"
TRASH = "/api/trash"
# How long the trash's own deletions wait between rounds in a test that watches them go on.
QUICK_SWEEPS = timedelta(seconds=0.05)
SETTLE_SECONDS = 30
LOOK_SECONDS = 0.05
# Words no other page of a test holds, by which what is left of a page is looked for.
LANTERN = "The xylqzorb lantern of Brindlemoor burned blue on every winter evening of the year."
LANTERN_AGAIN = (
    "A later account says the xylqzorb lantern of Brindlemoor burned green, not blue, in spring."
)
HARBOUR = "The harbour of Quillmoor opened at dawn for the herring boats and closed at dusk."
UNIQUE_WORD = "xylqzorb"
# The tables that hold rows of an item read from a page, cited, marked, placed and moved to the
# trash, with digests, translations, speakers' names and conversations: all those that
# deletion.py lists but the postings, which no subscription of the test lists.
HELD_TABLES = (
    "item",
    "document",
    "revision",
    "media_type",
    "seen",
    "reading_mark",
    "trash",
    "item_placement",
    "digest",
    "translation",
    "translated_block",
    "given_name",
    "awaited_names",
    "highlight",
    "note_passage",
    "item_turn",
    "library_turn",
    "search_document",
    "search_block",
)


def marked_path(mark: str) -> str:
    return f"/api/marked/{mark}"


def answered(response: httpx2.Response, what: str) -> Any:
    assert response.status_code == HTTPStatus.OK, (
        f"{what} failed: {response.status_code} {response.text[:300]}"
    )
    return response.json()


def entry_of(app: App, item: str) -> dict[str, Any]:
    entry: dict[str, Any] = answered(app.client.get(f"{ITEMS}/{item}"), "reading an item")
    return entry


def marked(app: App, item: str, mark: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = answered(
        app.client.put(f"{ITEMS}/{item}/mark", json={"mark": mark}), f"marking an item {mark}"
    )
    return entry


def trashed(app: App, item: str) -> dict[str, Any]:
    entry: dict[str, Any] = answered(
        app.client.put(f"{ITEMS}/{item}/trash"), "moving an item to the trash"
    )
    return entry


def restored(app: App, item: str) -> dict[str, Any]:
    entry: dict[str, Any] = answered(
        app.client.delete(f"{ITEMS}/{item}/trash"), "restoring an item from the trash"
    )
    return entry


def deleted(app: App, item: str) -> None:
    response = app.client.delete(f"{ITEMS}/{item}")
    assert response.status_code == HTTPStatus.NO_CONTENT, (
        f"deleting an item in the trash for good was refused: {response.status_code} "
        f"{response.text[:300]}"
    )


def ids(app: App, path: str) -> list[str]:
    return [entry["id"] for entry in answered(app.client.get(path), f"listing {path}")]


def instant(text: str) -> datetime:
    return datetime.fromisoformat(text)


def gone(app: App, item: str) -> bool:
    return app.client.get(f"{ITEMS}/{item}").status_code == HTTPStatus.NOT_FOUND


def waited(done: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + SETTLE_SECONDS
    while not done():
        if time.monotonic() > deadline:
            pytest.fail(f"{what} did not happen in {SETTLE_SECONDS} seconds")
        time.sleep(LOOK_SECONDS)


def test_an_item_has_one_mark_at_most_and_marking_it_sees_it(app: App) -> None:
    """Marks 1 and 2: an item is marked later or archive, or not at all; marking an item later
    moves it out of the archive and the other way round; marking it as it is marked keeps the
    time it was marked, which orders each mark's list, the one marked last first; marking sees
    it, and clearing its mark leaves it as seen as it was."""
    first = app.read_page("marks-first", article("First of the marks", (HARBOUR,)))
    second = app.read_page("marks-second", article("Second of the marks", (LANTERN,)))
    before = entry_of(app, first)
    assert (before["mark"], before["trash"], before["seen"]) == (None, None, None), (
        "an item just read is marked, in the trash or seen"
    )
    later = marked(app, first, LATER)
    assert later["mark"]["kind"] == LATER and later["seen"] is not None, (
        "marking an item later did not mark it, or did not see it"
    )
    marked(app, second, LATER)
    assert ids(app, marked_path(LATER)) == [second, first], (
        "the items marked later are not listed the one marked last first"
    )
    archived = marked(app, first, ARCHIVE)
    assert archived["mark"]["kind"] == ARCHIVE, "marking a later item archive did not archive it"
    assert instant(archived["mark"]["marked"]) >= instant(later["mark"]["marked"]), (
        "an item marked anew keeps the time of its earlier mark"
    )
    assert ids(app, marked_path(LATER)) == [second], "an archived item is still in later"
    assert ids(app, marked_path(ARCHIVE)) == [first], "an archived item is not in the archive"
    again = marked(app, first, ARCHIVE)
    assert again["mark"] == archived["mark"], "marking an item as it is marked changed its time"
    moved_back = marked(app, first, LATER)
    assert ids(app, marked_path(ARCHIVE)) == [] and moved_back["mark"]["kind"] == LATER, (
        "marking an archived item later did not move it out of the archive"
    )
    cleared = marked(app, first, None)
    assert cleared["mark"] is None, "clearing an item's mark left it marked"
    assert cleared["seen"] == later["seen"], "clearing an item's mark changed when it was seen"
    assert ids(app, marked_path(LATER)) == [second], "an item whose mark was cleared is listed"
    assert [entry["mark"] for entry in entries(app) if entry["id"] == first] == [None], (
        "the list of items does not say an item's mark as the item does"
    )


def test_a_mark_is_put_back_exactly_as_it_was(app: App) -> None:
    """Undo: putting an item's mark and when it was seen back gives the item exactly those,
    an unseen item unseen again."""
    item = app.read_page("marks-undone", article("Undone mark", (HARBOUR,)))
    archived = marked(app, item, ARCHIVE)
    later = marked(app, item, LATER)
    back = answered(
        app.client.put(
            f"{ITEMS}/{item}/marking", json={"mark": archived["mark"], "seen": archived["seen"]}
        ),
        "putting a mark back",
    )
    assert (back["mark"], back["seen"]) == (archived["mark"], archived["seen"]), (
        f"a mark put back is not as it was: {back['mark']} after {later['mark']}"
    )
    unseen = answered(
        app.client.put(f"{ITEMS}/{item}/marking", json={"mark": None, "seen": None}),
        "putting an unmarked, unseen item back",
    )
    assert (unseen["mark"], unseen["seen"]) == (None, None), (
        "an item put back as unmarked and never seen is marked or seen"
    )


def test_marks_and_the_trash_leave_folders_alone_and_restoring_brings_an_item_back_as_it_was(
    app: App,
) -> None:
    """Marks 3 and 4: a marked item stays in its folder and in the list of every item; an item
    moved to the trash leaves every list but the trash's, which lists it with when it is to be
    deleted, takes no mark, and is seen; restoring it brings it back with its mark, in its folder,
    and unseen again if it was unseen."""
    kept = app.read_page("marks-kept", article("Kept in a folder", (HARBOUR,)))
    unseen = app.read_page("marks-unseen", article("Never seen", (LANTERN,)))
    folder = made_folder(app, "Harbours")["id"]
    placed(app, folder, [], [kept, unseen])
    later = marked(app, kept, LATER)
    assert later["folder"] == folder and kept in ids(app, ITEMS), (
        "a marked item left its folder or the list of every item"
    )
    first = trashed(app, unseen)
    second = trashed(app, kept)
    for entry in (first, second):
        assert entry["trash"] is not None and entry["seen"] is not None, (
            "an item moved to the trash is not said to be there, or was not seen"
        )
        assert instant(entry["trash"]["deleted"]) - instant(entry["trash"]["trashed"]) == (
            TRASH_KEPT
        ), "an item in the trash is not to be deleted thirty days after it was moved there"
    assert timedelta(days=30) == TRASH_KEPT, "the trash keeps an item for another time than 30 days"
    assert not {kept, unseen} & set(ids(app, ITEMS)), "an item in the trash is listed"
    assert ids(app, marked_path(LATER)) == [], "an item in the trash is listed as later"
    assert ids(app, TRASH) == [kept, unseen], (
        "the trash does not list its items, the one moved there last first"
    )
    again = trashed(app, unseen)
    assert again["trash"] == first["trash"], "moving an item to the trash again changed its time"
    refused = app.client.put(f"{ITEMS}/{kept}/mark", json={"mark": ARCHIVE})
    assert refused.status_code == HTTPStatus.CONFLICT, (
        f"an item in the trash was marked: {refused.status_code} {refused.text[:200]}"
    )
    back = restored(app, unseen)
    assert (back["trash"], back["seen"], back["folder"]) == (None, None, folder), (
        "an unseen item restored from the trash is not back unseen in its folder"
    )
    back = restored(app, kept)
    assert (back["mark"], back["seen"], back["folder"]) == (later["mark"], later["seen"], folder), (
        "an item restored from the trash is not back with its mark, seen as it was, in its folder"
    )
    assert {kept, unseen} <= set(ids(app, ITEMS)) and ids(app, TRASH) == [], (
        "restored items are not back in the list of every item, or still in the trash"
    )
    assert restored(app, kept) == back, "restoring an item not in the trash changed it"


def test_marking_or_trashing_a_new_item_takes_it_off_its_subscriptions_count(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    """Marks 2: an item a subscription brought that is marked, or moved to the trash, is seen,
    so that the subscription counts it unseen no longer; restored, an unseen one counts again."""
    app = subscribing_app
    postings = [page_posting(app, name) for name in ("count-one", "count-two")]
    view = subscribed(app, served_feed(feeds, "marks-count", postings), admit=2)
    admitted = admissions_ended(app, view["id"])
    items = [posting["admission"]["item"]["id"] for posting in admitted]
    assert viewed(app, view["id"])["unseen"] == 2, "the subscription does not count its new items"
    marked(app, items[0], LATER)
    assert viewed(app, view["id"])["unseen"] == 1, "a new item marked later is still counted"
    unseen_path = f"{subscription_path(view['id'])}/unseen"
    assert answered(app.client.get(unseen_path), "listing unseen items") == [items[1]], (
        "a new item marked later is still among the subscription's unseen items"
    )
    trashed(app, items[1])
    assert viewed(app, view["id"])["unseen"] == 0, "a new item in the trash is still counted"
    restored(app, items[1])
    assert viewed(app, view["id"])["unseen"] == 1, "an unseen item restored is not counted again"


def repolled(app: App, feeds: FeedStandin, subscription: str) -> None:
    # A poll of the subscription by hand, a minute later than the one before, settled.
    feeds.clock.advance(timedelta(minutes=1))
    poll_by_hand(app, subscription)
    polled(app, subscription, feeds.clock.time())


def test_a_subscription_reads_neither_a_trashed_item_nor_one_deleted_for_good_again(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    """Marks 5, requirement 7: while its feed still lists an entry, a subscription's poll and
    another subscription listing the entry read neither the entry's item in the trash nor, once
    it is deleted for good, the entry again; the postings say the item is in the trash, then
    that it was deleted; read at the reader's word, a deleted one is read anew."""
    app = subscribing_app
    name = "marks-again-entry"
    page = f"/page/{name}"
    view = subscribed(app, served_feed(feeds, "marks-again", [page_posting(app, name)]), admit=1)
    [posting] = admissions_ended(app, view["id"])
    item = posting["admission"]["item"]["id"]
    hits = app.site.hits[page]
    trashed(app, item)
    repolled(app, feeds, view["id"])
    [posting] = every_posting(app, view["id"])
    assert posting["admission"]["kind"] == "admitted", "a posting of a trashed item is unadmitted"
    assert posting["admission"]["item"]["trash"] is not None, (
        "a posting does not say its item is in the trash"
    )
    other = subscribed(
        app, served_feed(feeds, "marks-again-too", [page_posting(app, name)]), admit=1
    )
    [theirs] = admissions_ended(app, other["id"])
    assert theirs["admission"]["item"]["id"] == item, (
        "another subscription listing the entry of a trashed item did not admit it as that item"
    )
    read = app.client.post(f"{subscription_path(view['id'])}/postings/{posting['number']}/reading")
    assert answered(read, "reading a posting")["admission"]["item"]["trash"] is not None, (
        "reading a posting of a trashed item at the reader's word took it out of the trash"
    )
    assert app.site.hits[page] == hits, "the entry of an item in the trash was read again"
    deleted(app, item)
    for subscription in (view["id"], other["id"]):
        [left] = every_posting(app, subscription)
        assert left["admission"] == {"kind": "deleted"}, (
            f"a posting of an item deleted for good does not say so: {left['admission']}"
        )
    repolled(app, feeds, view["id"])
    repolled(app, feeds, other["id"])
    assert app.site.hits[page] == hits, "the entry of an item deleted for good was read again"
    assert [entry["id"] for entry in entries(app)] == [], "an item deleted for good is listed"
    read = app.client.post(f"{subscription_path(view['id'])}/postings/{posting['number']}/reading")
    assert answered(read, "reading a deleted posting")["admission"]["kind"] == "admitted", (
        "a posting of a deleted item read at the reader's word was not admitted anew"
    )
    waited(lambda: app.site.hits[page] > hits, "the reading anew of a deleted posting")


def words_shards() -> str:
    # The table in which the index keeps the local owner's words, as SQLite's full-text search
    # keeps them.
    return f"{words_table_name(LOCAL_OWNER)}_data"


def library_file(app: App) -> Path:
    return Path(str(app.store.engine.url.database))


def rows_holding(file: Path, needles: list[str]) -> dict[str, list[tuple[Any, ...]]]:
    # The rows of every table of the library's file, those of SQLite's own and of the index's
    # words among them, that hold one of the strings given, in a cell of text or of bytes.
    found: dict[str, list[tuple[Any, ...]]] = {}
    with closing(sqlite3.connect(file)) as connection:
        tables = [
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        ]
        for table in tables:
            for row in connection.execute(f'SELECT * FROM "{table}"').fetchall():
                if any(holds(cell, needle) for cell in row for needle in needles):
                    found.setdefault(table, []).append(row)
    return {table: sorted(rows, key=repr) for table, rows in found.items()}


def holds(cell: object, needle: str) -> bool:
    match cell:
        case str():
            return needle in cell
        case bytes():
            return needle.encode() in cell
        case _:
            return False


def pictured_article(title: str, words: str, pictures: list[str]) -> bytes:
    figures = "".join(
        f"<figure><img src='{SITE}/picture/{name}' alt='{title}, picture {number}'></figure>"
        for number, name in enumerate(pictures)
    )
    return (
        f"<html><head><title>{title}</title></head><body><article><h1>{title}</h1>"
        f"<p>{words}</p>{figures}{FILLER}</article></body></html>"
    ).encode()


def indexed_whole(app: App, item: str) -> bool:
    # Whether every block of the item's that the index gives a vector has one.
    with closing(sqlite3.connect(library_file(app))) as connection:
        waiting, embedded = connection.execute(
            "SELECT count(*) FILTER (WHERE embedding IS NULL),"
            " count(*) FILTER (WHERE embedding IS NOT NULL)"
            " FROM search_block WHERE item_id = ? AND meaningful",
            (item,),
        ).fetchone()
    return bool(waiting == 0 and embedded > 0)


def snapshot_of(app: App, document: str) -> str:
    with app.store.library(LOCAL_OWNER) as library:
        return library.owned_document(document).snapshot


def citing_turn(documents: list[tuple[str, str, str, str]]) -> Turn:
    # A turn whose answer has a statement resting on the first words of each document given, by
    # its id, item, title and words.
    return Turn(
        question="Which lantern burned blue?",
        answer=Answer(
            model="made-up",
            written=datetime.now(UTC),
            input_tokens=1,
            output_tokens=1,
            statements=[
                Statement(
                    text=f"Said in {title}.",
                    anchors=[
                        Anchor(
                            document_id=document, block_number=1, start=0, end=10, quote=text[:10]
                        )
                    ],
                )
                for document, _, title, text in documents
            ],
            sources=[
                CitedSource(document=document, item=item, title=title)
                for document, item, title, _ in documents
            ],
        ),
    )


def kept_of_item(app: App, item: str, document: str, title: str, text: str) -> None:
    # Rows of the item that no reading keeps: a digest, a translation and one of its blocks, a
    # name given to a speaker, a naming awaited, and a turn of the item's conversation.
    now = datetime.now(UTC)
    with app.store.transaction(LOCAL_OWNER) as transaction:
        Library(transaction).keep_digest(
            Digest(
                document_id=document,
                chosen=RecipeChoice(style=DigestStyle.OVERVIEW),
                model="made-up",
                written=now,
                input_tokens=1,
                output_tokens=1,
                sections=[],
            )
        )
        shelf = TranslationShelf(transaction)
        shelf.keep_record(
            TranslationRecord(
                document_id=document,
                item_id=item,
                language="English",
                title=title,
                survey=Unsurveyed(),
                run=1,
                course=Running(),
                input_tokens=1,
                output_tokens=1,
            )
        )
        shelf.keep_block(
            document,
            "English",
            TranslatedBlock(
                block_number=1,
                model="made-up",
                segments=[Segment(start=0, end=10, text=text[:10], marks=[])],
            ),
        )
        transaction.connection.execute(
            sqlalchemy.insert(given_name_table).values(
                document_id=document,
                owner=LOCAL_OWNER,
                format=GIVEN_NAME_FORMAT,
                body=GivenName(
                    document=document, speaker="speaker_0", name="Odalys"
                ).model_dump_json(),
            )
        )
        AwaitedNames(transaction).keep(
            AwaitedNaming(
                id=uuid4().hex,
                document=document,
                told=Announcement(title=title, channel="", description=""),
            )
        )
        item_turns(transaction, item).keep_turn(citing_turn([(document, item, title, text)]))


def test_deleting_an_item_for_good_leaves_nothing_of_it_and_everything_of_another(
    start_app: Callable[..., App], embedder: EmbeddingStandin
) -> None:
    """Requirement 5: once an item in the trash is deleted for good, no row of any table of the
    library holds its id, its documents' ids, the names of its files, its address or its words,
    and its files are gone, but for a picture another item's document shows; every row of
    another item's is as it was, as are its files. A note that cited both keeps its text, cites
    the other still, and says its citation of the deleted item lost its source; drafts of it
    written before are taken. The library's conversation keeps the other's citation."""
    embedder.bring_up()
    app = start_app()
    own, shared = drawing((200, 40, 40), kind="PNG"), drawing((40, 40, 200), kind="PNG")
    app.site.pictures |= {"own.png": (own, PNG), "shared.png": (shared, PNG)}
    lantern = app.read_page(
        "marks-lantern", pictured_article("Lantern", LANTERN, ["own.png", "shared.png"])
    )
    first_document = entry_of(app, lantern)["reading"]["document"]
    first_snapshot = snapshot_of(app, first_document)
    reread(app, lantern, "marks-lantern", pictured_article("Lantern", LANTERN_AGAIN, ["own.png"]))
    harbour = app.read_page("marks-harbour", pictured_article("Harbour", HARBOUR, ["shared.png"]))
    lantern_document, harbour_document = (document_of(app, item) for item in (lantern, harbour))
    snapshot, harbour_snapshot = (
        snapshot_of(app, document["id"]) for document in (lantern_document, harbour_document)
    )
    waited(
        lambda: indexed_whole(app, lantern) and indexed_whole(app, harbour),
        "the vectors of both pages",
    )
    for item, document, title, text in (
        (lantern, lantern_document["id"], "Lantern", LANTERN_AGAIN),
        (lantern, first_document, "Lantern", LANTERN),
        (harbour, harbour_document["id"], "Harbour", HARBOUR),
    ):
        kept_of_item(app, item, document, title, text)
    with app.store.transaction(LOCAL_OWNER) as transaction:
        library_turns(transaction).keep_turn(
            citing_turn(
                [
                    (lantern_document["id"], lantern, "Lantern", LANTERN_AGAIN),
                    (harbour_document["id"], harbour, "Harbour", HARBOUR),
                ]
            )
        )
    lit = phrase_passage(app, lantern, [(LANTERN_AGAIN, "burned green")])
    dawn = phrase_passage(app, harbour, [(HARBOUR, "opened at dawn")])
    marked_view(app, lantern, lit, "Green, then.")
    marked_view(app, harbour, dawn, "Early.")
    draft = note_draft(
        "Two harbours",
        "The lantern [burned green](passage:lit); the harbour [opened at dawn](passage:dawn).",
        [("lit", lit), ("dawn", dawn)],
    )
    note = written(app, draft)
    citing = answered(app.client.get(f"{ITEMS}/{lantern}/citing"), "listing citing notes")
    assert [entry["id"] for entry in citing] == [note["id"]], "the citing note is not listed"
    folder = made_folder(app, "Lights")["id"]
    placed(app, folder, [], [lantern, harbour])
    marked(app, lantern, LATER)
    marked(app, harbour, ARCHIVE)
    trashed(app, lantern)
    file = library_file(app)
    files = [app.store.snapshot(name) for name in (first_snapshot, snapshot)]
    harbour_needles = [harbour, harbour_document["id"], harbour_snapshot]
    harbour_rows = rows_holding(file, harbour_needles)
    harbour_rows.pop("library_turn")
    lantern_needles = [
        lantern,
        first_document,
        lantern_document["id"],
        first_snapshot,
        snapshot,
        name_of(own),
        "marks-lantern",
        UNIQUE_WORD,
    ]
    assert set(rows_holding(file, lantern_needles)) == {*HELD_TABLES, words_shards()}, (
        "the item to delete is not held in the tables an item's rows are in"
    )
    assert all(kept.exists() for kept in files), "the files of the page to delete are missing"
    deleted(app, lantern)
    assert rows_holding(file, lantern_needles) == {}, (
        f"rows of the library still hold something of an item deleted for good: "
        f"{sorted(rows_holding(file, lantern_needles))}"
    )
    assert not any(kept.exists() for kept in files), "a file of a deleted item's sources is kept"
    assert not app.store.picture(name_of(own)).exists(), "a deleted item's own picture is kept"
    assert app.store.picture(name_of(shared)).exists(), (
        "a picture that another item's document shows was deleted with the item"
    )
    assert app.store.snapshot(harbour_snapshot).exists(), "another item's file went"
    after = rows_holding(file, harbour_needles)
    turn = after.pop("library_turn")
    assert after == harbour_rows, "deleting an item for good changed another item's rows"
    assert harbour_document["id"] in str(turn) and lantern_document["id"] not in str(turn), (
        "the library's conversation lost another item's citation, or kept the deleted one's"
    )
    assert gone(app, lantern), "an item deleted for good is still found"
    view = note_of(app, note["id"])
    assert view["markdown"] == draft["markdown"], "a note citing a deleted item lost its text"
    assert [passage["id"] for passage in view["passages"]] == ["dawn"], (
        "a note citing a deleted item does not cite the other item as it did"
    )
    assert view["deleted"] == ["lit"], "a note does not say which of its citations was deleted"
    listing = answered(app.client.get("/api/notes"), "listing notes")
    assert listing[0]["items"] == [harbour], "a note's entry still names an item deleted for good"
    again = rewritten(app, note["id"], {**draft, "edition": 2})
    assert (again["deleted"], [passage["id"] for passage in again["passages"]]) == (
        ["lit"],
        ["dawn"],
    ), "a draft written before the deletion was not taken as the note without the deleted passage"
    plain = rewritten(
        app,
        note["id"],
        note_draft(
            "Two harbours", "The harbour [opened at dawn](passage:dawn).", [("dawn", dawn)], 3
        ),
    )
    assert plain["deleted"] == [], "a note that no longer links a deleted citation still says it"
    found = app.index.search(LOCAL_OWNER, UNIQUE_WORD, 10)
    assert not [block for block in found if block.item == lantern], "a deleted item is found"


def test_only_an_item_in_the_trash_that_is_not_being_read_is_deleted_for_good(app: App) -> None:
    """Requirement 8: deleting an item that is not in the trash, or whose reading is under way,
    is refused, and emptying the trash leaves that one; once its reading has ended it is deleted;
    a link to an item in the trash added again restores it."""
    kept = app.read_page("marks-not-trashed", article("Not in the trash", (HARBOUR,)))
    refused = app.client.delete(f"{ITEMS}/{kept}")
    assert refused.status_code == HTTPStatus.CONFLICT, (
        f"an item not in the trash was deleted: {refused.status_code}"
    )
    name = "marks-held"
    app.site.pages[name] = article("Held page", (LANTERN,))
    app.site.held[name] = Event()
    held = answered(app.link(f"{SITE}/page/{name}"), "adding a held page")["id"]
    other = app.read_page("marks-emptied", article("Emptied", (HARBOUR, LANTERN)))
    trashed(app, held)
    trashed(app, other)
    underway = app.client.delete(f"{ITEMS}/{held}")
    assert underway.status_code == HTTPStatus.CONFLICT, (
        f"an item being read was deleted for good: {underway.status_code}"
    )
    left = answered(app.client.delete(TRASH), "emptying the trash")
    assert [entry["id"] for entry in left] == [held], (
        "emptying the trash did not delete what it could and leave the item being read"
    )
    assert gone(app, other), "an item emptied from the trash is still found"
    app.site.held[name].set()
    app.settled(held)
    deleted(app, held)
    assert gone(app, held) and ids(app, TRASH) == [], "an item read since was not deleted"
    trashed(app, kept)
    again = answered(app.link(f"{SITE}/page/marks-not-trashed"), "adding a trashed link again")
    assert again["trash"] is None and kept in ids(app, ITEMS), (
        "a link to an item in the trash added again did not restore it"
    )


def sweeping(clock: Clock, interval: timedelta) -> Callable[[], TrashSweeper]:
    # The trash's own deletions on the library of the service being started, by the clock given.
    def made() -> TrashSweeper:
        return TrashSweeper(
            store=api.library_store(), deletion=api.deletion, clock=clock, interval=interval
        )

    return made


def test_an_item_in_the_trash_thirty_days_is_deleted_for_good_by_the_service_on_its_own(
    start_app: Callable[..., App],
) -> None:
    """Requirement 6: the service deletes an item for good once it has been in the trash thirty
    days, by itself between requests, and not a second before; a service started after that time
    deletes it as it starts, though its next round is an hour away."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, QUICK_SWEEPS))
    item = app.read_page("marks-thirty", article("Thirty days", (HARBOUR,)))
    other = app.read_page("marks-thirty-one", article("Thirty-one days", (LANTERN,)))
    moved = instant(trashed(app, item)["trash"]["trashed"])
    clock.move_to(moved + TRASH_KEPT - timedelta(seconds=1))
    reads = clock.read_count()
    waited(lambda: clock.read_count() > reads + 2, "the trash's rounds")
    assert not gone(app, item), "an item was deleted before its thirty days in the trash"
    clock.move_to(moved + TRASH_KEPT)
    waited(lambda: gone(app, item), "the deletion of an item thirty days in the trash")
    later = instant(trashed(app, other)["trash"]["trashed"])
    app.stop()
    clock.move_to(later + TRASH_KEPT + timedelta(days=1))
    again = start_app(sweeper=sweeping(clock, SWEEP_INTERVAL))
    waited(lambda: gone(again, other), "the deletion as the service starts")
    assert timedelta(hours=1) == SWEEP_INTERVAL, "the trash is not looked at hourly"


@pytest.fixture
def accounts(
    start_app: Callable[..., App], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Served]:
    # The service with accounts on, as tests/test_accounts.py starts it.
    monkeypatch.setattr(api.settings, "accounts", True)
    store = AccountStore(tmp_path / DATA_FOLDER)
    monkeypatch.setattr(api, "account_store", lambda: store)
    clock = Clock(datetime.now(UTC))
    throttle = Throttle(clock=clock)
    monkeypatch.setattr(api, "throttle", lambda: throttle)
    store.add(ADMIN, PASSWORD, datetime.now(UTC))
    yield Served(start_app(), store, clock)
    store.close()


def test_one_accounts_marks_and_trash_are_neither_seen_nor_changed_by_another(
    accounts: Served,
) -> None:
    """Requirement 8: with accounts on, another account marking, putting back, trashing,
    restoring or deleting the first account's item, or asking for the notes that cite it, is
    refused as an item that is not there is; it lists none of the first's marked or trashed
    items; and the first's item stays as it was left."""
    app, now = accounts.app, datetime.now(UTC)
    mine, theirs = app.client, accounts.browser(THERE)
    registered(mine, accounts.code(now), "ada")
    registered(theirs, accounts.code(now), "bea")
    later = app.read_page("marks-hers", article("Hers", (HARBOUR,)))
    trashed_one = app.read_page("marks-her-trash", article("Her trash", (LANTERN,)))
    marked(app, later, LATER)
    trashed(app, trashed_one)
    before = {item: entry_of(app, item) for item in (later, trashed_one)}
    for item in (later, trashed_one):
        for method, path, body in (
            ("PUT", f"{ITEMS}/{item}/mark", {"mark": ARCHIVE}),
            ("PUT", f"{ITEMS}/{item}/marking", {"mark": None, "seen": None}),
            ("PUT", f"{ITEMS}/{item}/trash", None),
            ("DELETE", f"{ITEMS}/{item}/trash", None),
            ("DELETE", f"{ITEMS}/{item}", None),
            ("GET", f"{ITEMS}/{item}/citing", None),
        ):
            answer = theirs.request(method, path, json=body)
            nowhere = theirs.request(method, path.replace(item, "e" * 64), json=body)
            assert refusal(answer, item) == refusal(nowhere, "e" * 64), (
                f"another account's {method} {path} is told apart from one of an item that is "
                f"not there: {answer.status_code} {answer.text[:200]}"
            )
            assert answer.status_code == HTTPStatus.NOT_FOUND, (
                f"another account's {method} of the first's item was answered {answer.status_code}"
            )
    for path in (TRASH, marked_path(LATER), marked_path(ARCHIVE), ITEMS):
        assert answered(theirs.get(path), f"another account listing {path}") == [], (
            f"another account is shown the first's {path}"
        )
    assert {item: entry_of(app, item) for item in (later, trashed_one)} == before, (
        "another account changed the first's marks or trash"
    )


def test_a_library_kept_before_marks_opens_with_no_marks_and_nothing_in_the_trash(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    """Requirement 9: the library that 87940dc kept, before reading marks and the trash, lists
    nothing marked later or archive and nothing in the trash for either owner; the rest of what
    it answers is held to what it answered then in tests/test_pins.py."""
    data = tmp_path / DATA_FOLDER
    data.mkdir()
    shutil.copyfile(KEPT_FILE, data / LIBRARY_FILE)
    app = start_app()
    for owner in (LOCAL_OWNER, OTHER_OWNER):
        with as_owner(owner):
            assert entries(app), f"the library kept holds no items of {owner}"
            for path in (TRASH, marked_path(LATER), marked_path(ARCHIVE)):
                assert ids(app, path) == [], f"a library kept before marks lists {path}"
            assert all(
                entry["mark"] is None and entry["trash"] is None for entry in entries(app)
            ), "an item of a library kept before marks is marked or in the trash"
