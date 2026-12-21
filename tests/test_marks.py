import logging
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from threading import Event, Thread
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
from infonium.chat import Answer, AnswerStatement, CitedSource, Turn
from infonium.deletion import (
    LIBRARY_DELETING,
    SWEEP_INTERVAL,
    Deletion,
    Doomed,
    TrashSweeper,
    forget_rows,
    release_table,
)
from infonium.digest import Digest, RecipeChoice
from infonium.finding.index import finding_words
from infonium.item_conversation import item_turns
from infonium.library import (
    LIBRARY_FILE,
    LOCAL_OWNER,
    Item,
    Library,
    LibraryStore,
    OwnerTransaction,
)
from infonium.library_conversation import library_shelf, library_turns
from infonium.library_tools import ReadArguments, SearchAnswer, SearchArguments, ToolRefusal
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
from tests.service import FILLER, SITE, App, article, as_owner, keep_sources, new_owner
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
DELETIONS = "/api/trash/deletions"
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
    "publication",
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
    "finding_item",
    "finding_text",
)


def marked_path(mark: str) -> str:
    return f"/api/marked/{mark}"


def test_trash_hides_an_item_from_search_chat_and_all_highlights_until_restored(app: App) -> None:
    (source,) = keep_sources(app.store, LOCAL_OWNER, [("Lantern", [LANTERN])])
    marked_view(app, source.item, phrase_passage(app, source.item, [(LANTERN, UNIQUE_WORD)]))
    shelf = library_shelf(app.store, api.block_index(), LOCAL_OWNER)
    (handle,) = [entry.handle for entry in shelf.outline.sources]
    search = SearchArguments(query=UNIQUE_WORD)
    read = ReadArguments(document=handle, first_block=0, last_block=0)

    def find_items() -> list[str]:
        response = app.client.get("/api/search", params={"query": UNIQUE_WORD})
        return [entry["id"] for entry in answered(response, "library search")["found"]]

    assert find_items() == [source.item]
    assert SearchAnswer.model_validate_json(shelf.search_blocks(search)).results

    trashed(app, source.item)
    assert find_items() == []
    assert not library_shelf(app.store, api.block_index(), LOCAL_OWNER).outline.sources
    assert not SearchAnswer.model_validate_json(shelf.search_blocks(search)).results
    assert ToolRefusal.model_validate_json(shelf.read_blocks(read)).error
    assert answered(app.client.get("/api/highlights"), "library highlights") == []
    assert answered(app.client.get(f"{ITEMS}/{source.item}/highlights"), "item highlights")

    restored(app, source.item)
    assert find_items() == [source.item]
    assert SearchAnswer.model_validate_json(shelf.search_blocks(search)).results
    assert answered(app.client.get("/api/highlights"), "library highlights")


def answered(response: httpx2.Response, what: str) -> Any:
    assert response.status_code == HTTPStatus.OK, (
        f"{what} failed: {response.status_code} {response.text[:300]}"
    )
    return response.json()


def entry_of(app: App, item: str) -> dict[str, Any]:
    entry: dict[str, Any] = answered(app.client.get(f"{ITEMS}/{item}"), "reading an item")
    return entry


def marking(app: App, item: str, mark: str | None) -> dict[str, Any]:
    # The item as marking it left it, and its marking as it was before.
    answer: dict[str, Any] = answered(
        app.client.put(f"{ITEMS}/{item}/mark", json={"mark": mark}), f"marking an item {mark}"
    )
    return answer


def marked(app: App, item: str, mark: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = marking(app, item, mark)["entry"]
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
    """Undo: marking an item answers its mark and when it was seen as the service held them
    before; putting those back gives the item exactly those, an unseen item unseen again."""
    item = app.read_page("marks-undone", article("Undone mark", (HARBOUR,)))
    first = marking(app, item, ARCHIVE)
    assert first["before"] == {"mark": None, "seen": None}, (
        f"marking an unmarked, unseen item does not answer it as it was: {first['before']}"
    )
    archived = first["entry"]
    changed = marking(app, item, LATER)
    assert changed["before"] == {"mark": archived["mark"], "seen": archived["seen"]}, (
        f"marking an archived item does not answer it as the service held it: {changed['before']}"
    )
    later = changed["entry"]
    back = answered(
        app.client.put(f"{ITEMS}/{item}/marking", json=changed["before"]), "putting a mark back"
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
        assert instant(entry["trash"]["expires"]) - instant(entry["trash"]["trashed"]) == (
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
                AnswerStatement(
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
    waited(lambda: api.finder().catch_up(LOCAL_OWNER), "the items' new search index")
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
    assert set(rows_holding(file, lantern_needles)) - {"finding_change"} == {
        *HELD_TABLES,
        words_shards(),
        f"{finding_words(LOCAL_OWNER).name}_data",
    }, "the item to delete is not held in the tables an item's rows are in"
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
    is refused, and deleting the items of the trash named leaves that one; once its reading has
    ended it is deleted; a link to an item in the trash added again restores it."""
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
    left = answered(
        app.client.post(DELETIONS, json={"items": [held, other]}), "deleting the trash's items"
    )
    assert [entry["id"] for entry in left] == [held], (
        "deleting the trash's items did not delete what it could and leave the item being read"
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


def test_only_the_items_named_are_deleted_from_the_trash(app: App) -> None:
    """Requirement 7: the items of the trash that a question named are deleted for good, and no
    other: not one the list did not show, as of another type, not one moved to the trash after
    the question was asked, not one restored since, nor another owner's; the answer holds the
    items named that the library still holds, as they are now."""
    shown = app.read_page("marks-named-shown", article("Shown", (HARBOUR,)))
    since = app.read_page("marks-named-since", article("Restored since", (LANTERN,)))
    unshown = app.read_page("marks-named-unshown", article("Not shown", (LANTERN_AGAIN,)))
    other = new_owner()
    with as_owner(other):
        theirs = app.read_page("marks-named-theirs", article("Theirs", (HARBOUR,)))
        trashed(app, theirs)
    for item in (shown, since, unshown):
        trashed(app, item)
    # The question names the first two, as a list of one type shows them; then, from another
    # window, one of them is restored, and another item moved to the trash.
    restored(app, since)
    later = app.read_page("marks-named-later", article("Trashed later", (FILLER,)))
    trashed(app, later)
    stayed = answered(
        app.client.post(DELETIONS, json={"items": [shown, since, theirs, "e" * 64]}),
        "deleting the items of the trash named",
    )
    assert [(entry["id"], entry["trash"]) for entry in stayed] == [(since, None)], (
        f"the answer does not hold the items named that stayed, as they are: {stayed}"
    )
    assert gone(app, shown), "an item named was not deleted for good"
    assert not gone(app, since) and entry_of(app, since)["trash"] is None, (
        "an item named but restored since was deleted, or moved back to the trash"
    )
    assert set(ids(app, TRASH)) == {unshown, later}, (
        "an item of the trash that was not named was deleted for good"
    )
    with as_owner(other):
        assert ids(app, TRASH) == [theirs], "another owner's item named was deleted for good"


def test_a_deletion_keeps_a_later_visit_to_the_trash(app: App) -> None:
    item = app.read_page("marks-editions", article("First", (LANTERN,)))
    old = trashed(app, item)
    restored(app, item)
    assert app.read_page("marks-editions", article("Revised", (LANTERN_AGAIN,))) == item
    new = trashed(app, item)
    assert new["reading"]["document"] != old["reading"]["document"]
    assert new["trash"] != old["trash"]

    path = f"{ITEMS}/{item}"
    stale = app.client.delete(path, params={"trashed": old["trash"]["trashed"]})
    assert stale.status_code == HTTPStatus.PRECONDITION_FAILED
    assert entry_of(app, item) == new
    fresh = app.client.delete(path, params={"trashed": new["trash"]["trashed"]})
    assert fresh.status_code == HTTPStatus.NO_CONTENT
    assert gone(app, item)


def test_emptying_the_trash_rechecks_when_each_item_was_moved_there(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = app.read_page("marks-first", article("First", (HARBOUR,)))
    second = app.read_page("marks-second", article("Second", (LANTERN,)))
    shown = {item: trashed(app, item)["trash"]["trashed"] for item in (first, second)}
    forget = Deletion.forget

    def forgetting(deletion: Deletion, owner: str, doomed: Doomed) -> None:
        if doomed.item_id == second:
            # The request was accepted before another window restored and trashed this item.
            restored(app, second)
            trashed(app, second)
        forget(deletion, owner, doomed)

    monkeypatch.setattr(Deletion, "forget", forgetting)
    stayed = answered(app.client.post(DELETIONS, json={"items": shown}), "emptying the trash")
    assert gone(app, first)
    assert stayed == [entry_of(app, second)]
    assert stayed[0]["trash"]["trashed"] != shown[second]


def test_a_deletion_naming_too_many_items_or_what_is_no_items_id_is_refused(app: App) -> None:
    """Requirement 7: a request that names more items to delete for good than the service takes
    at once, or names one by what is not an item's id, is refused as malformed, and deletes
    nothing of what it names."""
    item = app.read_page("marks-capped", article("Capped", (HARBOUR,)))
    moved = trashed(app, item)["trash"]["trashed"]
    unknown = [f"{number:064x}" for number in range(api.MOST_DELETED_AT_ONCE)]
    for named, what in (
        (dict.fromkeys([item, *unknown], moved), "too many item times"),
        ({item: moved, "no-such-item": moved}, "a time for a malformed id"),
        ({item: moved, unknown[0]: None}, "a missing time"),
        ({item: moved, unknown[0]: "2026-01-01T00:00:00"}, "a time without its zone"),
        ([item, *unknown], "more items than the service takes at once"),
        ([item, "no-such-item"], "what is no item's id"),
        ([item, item.upper()], "an id in capitals"),
        ([item, f"{item}0"], "an id too long"),
    ):
        answer = app.client.post(DELETIONS, json={"items": named})
        assert answer.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, (
            f"a deletion naming {what} was answered {answer.status_code}: {answer.text[:200]}"
        )
    assert ids(app, TRASH) == [item], "a refused deletion deleted an item it named"
    assert (
        answered(
            app.client.post(DELETIONS, json={"items": unknown}), "deleting as many as are taken"
        )
        == []
    ), "a deletion naming as many items as the service takes at once was refused"
    assert ids(app, TRASH) == [item], "a deletion that did not name an item deleted it"


def test_an_item_restored_and_trashed_again_during_a_sweep_is_kept_its_time(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 6: the service deletes an item only as it was in the trash when its time
    there was found over: one restored and moved there again while a sweep deletes another is
    kept its whole thirty days from then."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, SWEEP_INTERVAL))
    items = [
        app.read_page("marks-race-first", article("First", (HARBOUR,))),
        app.read_page("marks-race-second", article("Second", (LANTERN,))),
    ]
    moved = [instant(trashed(app, item)["trash"]["trashed"]) for item in items]
    clock.move_to(max(moved) + TRASH_KEPT + timedelta(days=1))
    forget = Deletion.forget
    again: list[str] = []

    def forgetting(deletion: Deletion, owner: str, doomed: Doomed) -> None:
        # As the sweep deletes the first item it comes to, the reader restores the other and
        # moves it to the trash again.
        if not again:
            [other] = [item for item in items if item != doomed.item_id]
            again.append(other)
            restored(app, other)
            trashed(app, other)
        forget(deletion, owner, doomed)

    monkeypatch.setattr(Deletion, "forget", forgetting)
    deleted_by_sweep = api.trash_sweeper().sweep()
    [other] = again
    assert not gone(app, other) and entry_of(app, other)["trash"] is not None, (
        "an item restored and moved to the trash again during a sweep was deleted by it"
    )
    assert deleted_by_sweep == [item for item in items if item != other], (
        f"the sweep did not delete the item whose time was over: {deleted_by_sweep}"
    )


def release_records(app: App) -> int:
    with app.store.engine.connect() as connection:
        return connection.execute(
            sqlalchemy.select(sqlalchemy.func.count()).select_from(release_table)
        ).scalar_one()


def test_files_a_failed_release_left_are_released_by_the_next_sweep(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 5: an item deleted for good whose files the disk refused to give up is
    deleted all the same, and the next sweep of the trash releases its files."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, SWEEP_INTERVAL))
    item = app.read_page("marks-released-later", article("Released later", (HARBOUR,)))
    snapshot = app.store.snapshot(snapshot_of(app, entry_of(app, item)["reading"]["document"]))
    trashed(app, item)
    release = LibraryStore.release_files
    refusals = [OSError("the disk refuses to remove a file")]

    def releasing(store: LibraryStore, snapshots: set[str], pictures: set[str]) -> None:
        if refusals:
            raise refusals.pop()
        release(store, snapshots, pictures)

    monkeypatch.setattr(LibraryStore, "release_files", releasing)
    deleted(app, item)
    assert gone(app, item) and snapshot.exists(), (
        "an item whose files could not be released is not deleted, or its file went"
    )
    assert release_records(app) == 1, "the files left to release are not written down"
    api.trash_sweeper().sweep()
    assert not snapshot.exists(), "the next sweep did not release the files a failure left"
    assert release_records(app) == 0, "files released are still written down to release"


def test_files_written_down_under_names_that_cannot_be_read_hold_back_no_other_release(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Requirement 6: a release written down whose names cannot be read is logged with its cause
    and left; the sweep releases the files of the others and deletes what is due all the
    same."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, SWEEP_INTERVAL))
    item = app.read_page("marks-unread-names", article("Released", (HARBOUR,)))
    snapshot = app.store.snapshot(snapshot_of(app, entry_of(app, item)["reading"]["document"]))
    due = app.read_page("marks-due-past-names", article("Due", (LANTERN,)))
    trashed(app, item)
    release = LibraryStore.release_files
    refusals = [OSError("the disk refuses to remove a file")]

    def releasing(store: LibraryStore, snapshots: set[str], pictures: set[str]) -> None:
        if refusals:
            raise refusals.pop()
        release(store, snapshots, pictures)

    monkeypatch.setattr(LibraryStore, "release_files", releasing)
    deleted(app, item)
    with app.store.engine.begin() as connection:
        owner = connection.execute(sqlalchemy.select(release_table.c.owner)).scalar_one()
        unread = f"{0:064x}"
        connection.execute(
            sqlalchemy.insert(release_table).values(
                id=uuid4().hex,
                owner=owner,
                item_id=unread,
                snapshots="not a list of names",
                pictures="[]",
                format=1,
            )
        )
    moved = instant(trashed(app, due)["trash"]["trashed"])
    clock.move_to(moved + TRASH_KEPT)
    with caplog.at_level(logging.ERROR, logger="infonium.deletion"):
        assert api.trash_sweeper().sweep() == [due], (
            "a sweep past a release that cannot be read did not delete what is due"
        )
    assert not snapshot.exists(), "a release that cannot be read held back another's files"
    assert release_records(app) == 1, "a release that cannot be read was not left for later"
    assert any(
        unread in record.getMessage() and record.exc_info is not None for record in caplog.records
    ), "a release that cannot be read is not logged with its cause"


def test_one_items_failed_deletion_leaves_it_for_a_later_round_and_the_sweep_goes_on(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Requirement 6: an unforeseen failure of one item's deletion is logged with its cause, the
    item stays in the trash for a later round, and the sweep goes on to the owner's other items
    and to another owner's; once the failure is gone, a later round deletes the item."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, QUICK_SWEEPS))
    failing = app.read_page("marks-failing", article("Failing", (HARBOUR,)))
    mine = app.read_page("marks-mine", article("Mine", (LANTERN,)))
    other = new_owner()
    with as_owner(other):
        theirs = app.read_page("marks-theirs", article("Theirs", (HARBOUR,)))
        moved = [instant(trashed(app, theirs)["trash"]["trashed"])]
    moved += [instant(trashed(app, item)["trash"]["trashed"]) for item in (failing, mine)]
    broken = Event()
    broken.set()

    def forgetting_rows(transaction: OwnerTransaction, item: Item) -> Any:
        if broken.is_set() and item.id == failing:
            raise RuntimeError("an unforeseen fault")
        return forget_rows(transaction, item)

    monkeypatch.setattr("infonium.deletion.forget_rows", forgetting_rows)

    def theirs_gone() -> bool:
        with as_owner(other):
            return gone(app, theirs)

    with caplog.at_level(logging.INFO, logger="infonium.deletion"):
        clock.move_to(max(moved) + TRASH_KEPT)
        waited(lambda: gone(app, mine) and theirs_gone(), "the deletion of the other items")
        assert entry_of(app, failing)["trash"] is not None, (
            "an item whose deletion failed left the trash"
        )
        logged = [
            record
            for record in caplog.records
            if record.levelno == logging.ERROR and failing in record.getMessage()
        ]
        assert logged and logged[0].exc_info is not None, (
            "a failed deletion is not logged as an error with its cause"
        )
        broken.clear()
        waited(lambda: gone(app, failing), "the deletion of the item once its failure is gone")


def test_a_file_two_owners_keep_goes_with_the_last_item_that_names_it(
    start_app: Callable[..., App],
) -> None:
    """Requirement 5: the same page read by two owners is kept in one file; deleting one
    owner's item for good keeps the file for the other, whose item reads as before; a sweep over
    both owners deletes what is due of each, the file with the last item that names it."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, SWEEP_INTERVAL))
    other = new_owner()
    mine = app.read_page("marks-shared", article("Shared", (HARBOUR,)))
    kept = app.read_page("marks-mine-kept", article("Mine kept", (LANTERN,)))
    with as_owner(other):
        theirs = app.read_page("marks-shared", article("Shared", (HARBOUR,)))
        their_document = entry_of(app, theirs)["reading"]["document"]
        with app.store.library(other) as library:
            their_snapshot = library.owned_document(their_document).snapshot
    name = snapshot_of(app, entry_of(app, mine)["reading"]["document"])
    assert name == their_snapshot, "the same page read by two owners is kept in two files"
    snapshot = app.store.snapshot(name)
    trashed(app, mine)
    deleted(app, mine)
    assert snapshot.exists(), "deleting one owner's item took the file another owner's names"
    with as_owner(other):
        source = app.client.get(f"{ITEMS}/{theirs}/source")
        assert source.status_code == HTTPStatus.OK, (
            f"the other owner's item lost its source: {source.status_code}"
        )
        moved = [instant(trashed(app, theirs)["trash"]["trashed"])]
    moved.append(instant(trashed(app, kept)["trash"]["trashed"]))
    clock.move_to(max(moved) + TRASH_KEPT)
    assert set(api.trash_sweeper().sweep()) == {theirs, kept}, (
        "a sweep over two owners did not delete what was due of each"
    )
    assert not snapshot.exists(), "the file went not with the last item that named it"


def test_a_deletion_under_way_is_told_as_such(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement 8: while an item of the owner's is being deleted for good, deleting another
    is refused, told that an item of the library is being deleted, not that a question is being
    answered."""
    first = app.read_page("marks-under-way", article("Under way", (HARBOUR,)))
    second = app.read_page("marks-waiting", article("Waiting", (LANTERN,)))
    trashed(app, first)
    trashed(app, second)
    entered, ended = Event(), Event()

    def held_rows(transaction: OwnerTransaction, item: Item) -> Any:
        entered.set()
        ended.wait(SETTLE_SECONDS)
        return forget_rows(transaction, item)

    monkeypatch.setattr("infonium.deletion.forget_rows", held_rows)
    answers: list[httpx2.Response] = []
    under_way = Thread(target=lambda: answers.append(app.client.delete(f"{ITEMS}/{first}")))
    under_way.start()
    try:
        assert entered.wait(SETTLE_SECONDS), "the first deletion did not begin"
        refused = app.client.delete(f"{ITEMS}/{second}")
    finally:
        ended.set()
        under_way.join()
    assert refused.status_code == HTTPStatus.CONFLICT, (
        f"a deletion while another is under way was not refused: {refused.status_code}"
    )
    assert refused.json()["detail"] == LIBRARY_DELETING, (
        f"a deletion refused while another is under way is told otherwise: {refused.text[:200]}"
    )
    assert [answer.status_code for answer in answers] == [HTTPStatus.NO_CONTENT]
    assert gone(app, first) and not gone(app, second)


def test_a_sweep_stops_between_items_once_the_service_stops(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 6: a sweep under way as the service stops ends the deletion it is at, and
    begins no other."""
    clock = Clock(datetime.now(UTC))
    app = start_app(sweeper=sweeping(clock, SWEEP_INTERVAL))
    items = [
        app.read_page(f"marks-stopping-{number}", article(f"Stopping {number}", (HARBOUR,)))
        for number in range(3)
    ]
    moved = [instant(trashed(app, item)["trash"]["trashed"]) for item in items]
    clock.move_to(max(moved) + TRASH_KEPT)
    sweeper = api.trash_sweeper()
    forget = Deletion.forget

    def forgetting(deletion: Deletion, owner: str, doomed: Doomed) -> None:
        forget(deletion, owner, doomed)
        sweeper.stopped.set()

    monkeypatch.setattr(Deletion, "forget", forgetting)
    [deleted_first] = sweeper.sweep()
    assert gone(app, deleted_first) and set(ids(app, TRASH)) == set(items) - {deleted_first}, (
        "a sweep went on deleting after the service stopped"
    )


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
    named = theirs.post(DELETIONS, json={"items": [later, trashed_one]})
    assert answered(named, "another account deleting the first's items") == [], (
        "another account deleting the first's items is shown them"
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
