import sqlite3
import tempfile
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from infonium.document import HTML_MEDIA_TYPE, Paragraph, document_of
from infonium.finding import finder as finder_module
from infonium.finding.finder import Finder
from infonium.finding.found import Findings, FoundItem, FoundNote
from infonium.finding.index import indexed_text_table
from infonium.finding.ranking import Sought
from infonium.library import LIBRARY_FILE, LOCAL_OWNER, LibraryStore, Read, Settled
from infonium.note import NoteDraft, Notes
from infonium.shelf import TranslationShelf
from infonium.translation import Segment, TranslatedBlock
from tests.service import App, Source, article, as_owner, keep_sources, new_owner
from tests.translation_standin import Passage, kept_document, plain, translated_whole, translating

# The library's reading language where no owner chose one, and so the language of its
# translations.
READING_LANGUAGE = "简体中文"
# More than any library a test makes holds.
EVERYTHING = 10_000
# A search may take as long as a test runs to take in the changes that wait, so that a property
# never sees a library that is still being taken in.
UNHURRIED_SECONDS = 60.0
WAIT_SECONDS = 20.0
POLL_SECONDS = 0.05
EXAMPLES = settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
UNSPACED_SAMPLE = "日本語港帳簿町図書館保管渡船雨風山川海空花鳥月星ひらがなカタカナ"
LETTERS = "abcdefghijklmnopqrstuvwxyz"
VOWELS = {"a": "á", "e": "é", "i": "í", "o": "ö", "u": "ü"}
# What stands around a drawn word in a text: no letter of a spaced writing, so that no other
# word of the text begins with what is sought.
AROUND = ("№1 ", " №2.")
# The tables, the triggers and the words tables of the search, as a library kept before there
# was a search has none of them.
SEARCH_TABLES = "finding_%"
# How long a search may take, the taking in of what it finds among it, whatever one note or one
# text holds: what costs the square of its length takes several times as long at the lengths
# the tests give.
LONGEST_SEARCH_SECONDS = 1.0


def searched(app: App, query: str, **asked: str | int) -> dict[str, Any]:
    answer = app.client.get("/api/search", params={"query": query, **asked})
    assert answer.status_code == HTTPStatus.OK, f"a search failed: {answer.text}"
    found: dict[str, Any] = answer.json()
    return found


def found_ids(answer: dict[str, Any], kind: str) -> list[str]:
    return [str(found["id"]) for found in answer["found"] if found["kind"] == kind]


def ids_of(findings: Findings, kind: str) -> list[str]:
    return [found.id for found in findings.found if found.kind == kind]


def write_note(store: LibraryStore, title: str, markdown: str, owner: str = LOCAL_OWNER) -> str:
    draft = NoteDraft(edition=1, title=title, markdown=markdown, passages=[])
    with store.transaction(owner) as transaction:
        return Notes(transaction).write(draft, datetime.now(UTC)).text.id


@pytest.fixture
def library_alone(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[LibraryStore, Finder]]:
    # A library and its finder without the service or its worker, for the examples of a property
    # to fill: each search takes in what was written before it.
    monkeypatch.setattr(finder_module, "CATCH_UP_SECONDS", UNHURRIED_SECONDS)
    with tempfile.TemporaryDirectory() as directory:
        store = LibraryStore(Path(directory))
        try:
            yield store, Finder(store=store)
        finally:
            store.close()
            store.lock.release()


def search_all(finder: Finder, query: str, owner: str = LOCAL_OWNER) -> Findings:
    return finder.search(owner, query, Sought.ALL, READING_LANGUAGE, 0, EVERYTHING)


@st.composite
def unspaced_runs(draw: st.DrawFn) -> tuple[str, str, str]:
    # A run of Chinese and Japanese letters, two to four of them side by side as a query, and a
    # run that holds the same letters apart.
    run = draw(st.text(alphabet=UNSPACED_SAMPLE, min_size=4, max_size=20))
    start = draw(st.integers(min_value=0, max_value=len(run) - 2))
    end = draw(st.integers(min_value=start + 2, max_value=min(len(run), start + 4)))
    query = run[start:end]
    return run, query, "、".join(query)


@given(drawn=unspaced_runs())
@EXAMPLES
def test_chinese_letters_side_by_side_find_the_items_and_notes_that_hold_them_so(
    library_alone: tuple[LibraryStore, Finder], drawn: tuple[str, str, str]
) -> None:
    store, finder = library_alone
    run, query, apart = drawn
    side, scattered = keep_sources(store, LOCAL_OWNER, [("Side", [f"{run}。"]), ("Apart", [apart])])
    noted = write_note(store, "Side", run)
    unnoted = write_note(store, "Apart", apart)
    findings = search_all(finder, query)
    items, notes = ids_of(findings, "item"), ids_of(findings, "note")
    assert side.item in items and noted in notes, (
        f"what holds the letters {query!r} side by side was not found: {findings}"
    )
    assert scattered.item not in items and unnoted not in notes, (
        f"what holds the letters of {query!r} only apart was found: {findings}"
    )


def styled(word: str, style: int) -> str:
    # The word as a text may write it: in capitals, with a capital first, or with an accent on
    # its first vowel.
    match style:
        case 0:
            return word.upper()
        case 1:
            return word.capitalize()
        case _:
            at = next((at for at, letter in enumerate(word) if letter in VOWELS), None)
            return word if at is None else f"{word[:at]}{VOWELS[word[at]]}{word[at + 1 :]}"


@given(
    word=st.text(alphabet=LETTERS, min_size=5, max_size=10),
    cut=st.integers(min_value=2, max_value=10),
    style=st.integers(min_value=0, max_value=2),
    before=st.sampled_from(LETTERS),
)
@EXAMPLES
def test_a_word_finds_its_forms_by_its_start_whatever_their_case_and_accents(
    library_alone: tuple[LibraryStore, Finder], word: str, cut: int, style: int, before: str
) -> None:
    assume(before != word[0])
    store, finder = library_alone
    query = word[: min(cut, len(word))]
    inside = f"{before}{word}"
    written = styled(word, style)
    starting, within = keep_sources(
        store,
        LOCAL_OWNER,
        [("Starting", [f"{AROUND[0]}{written}{AROUND[1]}"]), ("Within", [f"{inside}."])],
    )
    findings = search_all(finder, query)
    items = {found.id: found for found in findings.found if isinstance(found, FoundItem)}
    assert starting.item in items, f"{query!r} did not find the form {written!r}: {findings}"
    assert within.item not in items, (
        f"{query!r} found the word {inside!r} that holds it only inside: {findings}"
    )
    passage = items[starting.item].passage
    assert passage is not None, f"no passage was given of the text that holds {query!r}"
    marked = [passage.words.text[hit.start : hit.end] for hit in passage.words.found]
    assert marked == [written], (
        f"the words marked of {query!r} are {marked}, not the word {written!r} it is the start of"
    )


@given(
    words=st.lists(
        st.text(alphabet=LETTERS, min_size=6, max_size=9), min_size=2, max_size=2, unique=True
    )
)
@EXAMPLES
def test_a_query_of_several_words_finds_what_holds_every_one_of_them_anywhere(
    library_alone: tuple[LibraryStore, Finder], words: list[str]
) -> None:
    store, finder = library_alone
    first, second = words
    both, one, other = keep_sources(
        store,
        LOCAL_OWNER,
        [
            (f"On {first}", [f"{AROUND[0]}{second}{AROUND[1]}"]),
            ("One", [f"{AROUND[0]}{first}{AROUND[1]}"]),
            ("Other", [f"{AROUND[0]}{second}{AROUND[1]}"]),
        ],
    )
    noted = write_note(store, second, first)
    findings = search_all(finder, f"{first} {second}")
    items, notes = ids_of(findings, "item"), ids_of(findings, "note")
    assert both.item in items and noted in notes, (
        f"what holds {first!r} and {second!r} between its title and text was not found: {findings}"
    )
    assert one.item not in items and other.item not in items, (
        f"an item that holds one of {first!r} and {second!r} alone was found: {findings}"
    )


def test_what_holds_every_word_in_its_title_comes_before_what_holds_them_in_its_text(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    texted, titled = keep_sources(
        store,
        LOCAL_OWNER,
        [
            ("Ferries", ["The quillmoor quillmoor quillmoor."]),
            ("The quillmoor ledger", ["A long account of the harbour and of its many boats."]),
        ],
    )
    findings = search_all(finder, "quillmoor")
    assert ids_of(findings, "item") == [titled.item, texted.item], (
        f"the item whose title holds the word did not come first: {findings}"
    )


def test_alike_items_come_the_one_added_last_first(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    alike = ("Tidewater", ["The tidewater ledger of the harbour."])
    added = [keep_sources(store, LOCAL_OWNER, [alike])[0].item for _ in range(3)]
    findings = search_all(finder, "tidewater")
    assert ids_of(findings, "item") == added[::-1], (
        f"items found alike did not come the one added last first: {findings}"
    )


def test_pages_of_a_search_together_are_its_whole_answer_and_a_filter_keeps_its_order(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    keep_sources(
        store,
        LOCAL_OWNER,
        [(f"Marsh {number}", ["marshland " * (1 + number % 4)]) for number in range(7)],
    )
    for number in range(5):
        write_note(store, f"Note {number}", "marshland " * (1 + number % 3))
    whole = search_all(finder, "marsh")
    assert (whole.items, whole.notes, len(whole.found)) == (7, 5, 12), (
        f"a search did not count or give every item and note that holds its word: {whole}"
    )
    for sought, kinds in [
        (Sought.ALL, {"item", "note"}),
        (Sought.ITEMS, {"item"}),
        (Sought.NOTES, {"note"}),
    ]:
        paged: list[str] = []
        more = True
        while more:
            page = finder.search(LOCAL_OWNER, "marsh", sought, READING_LANGUAGE, len(paged), 3)
            paged.extend(found.id for found in page.found)
            more = page.more
        expected = [found.id for found in whole.found if found.kind in kinds]
        assert paged == expected, (
            f"the pages of the search for {sought} are not its whole answer in order: "
            f"{paged} against {expected}"
        )


def test_a_search_finds_nothing_of_another_owners_library(start_app: Callable[..., App]) -> None:
    app = start_app()
    other = new_owner()
    (own,) = keep_sources(app.store, LOCAL_OWNER, [("Own lantern", ["A lantern of mine."])])
    (theirs,) = keep_sources(app.store, other, [("Their lantern", ["A lantern of theirs."])])
    own_note = app.client.post(
        "/api/notes", json={"edition": 1, "title": "lantern", "markdown": "", "passages": []}
    ).json()["id"]
    with as_owner(other):
        their_note = app.client.post(
            "/api/notes", json={"edition": 1, "title": "lantern", "markdown": "", "passages": []}
        ).json()["id"]
        theirs_found = searched(app, "lantern")
    own_found = searched(app, "lantern")
    assert set(found_ids(own_found, "item")) == {own.item}, (
        f"a search found items of another owner's library: {own_found}"
    )
    assert set(found_ids(own_found, "note")) == {own_note}, (
        f"a search found notes of another owner's library: {own_found}"
    )
    assert set(found_ids(theirs_found, "item")) == {theirs.item}, (
        f"an account's search found items not its own: {theirs_found}"
    )
    assert set(found_ids(theirs_found, "note")) == {their_note}, (
        f"an account's search found notes not its own: {theirs_found}"
    )


def read_again(app: App, item_id: str, document: str) -> None:
    answer = app.client.post(f"/api/items/{item_id}/reading")
    assert answer.status_code == HTTPStatus.OK, f"a reading again was refused: {answer.text}"
    deadline = time.monotonic() + WAIT_SECONDS
    while app.settled(item_id)["reading"]["document"] == document:
        if time.monotonic() > deadline:
            pytest.fail("the reading again gave no other document in time")
        time.sleep(POLL_SECONDS)


def test_an_item_is_found_once_read_and_by_its_new_words_alone_once_read_again(
    start_app: Callable[..., App],
) -> None:
    app = start_app()
    item_id = app.read_page("dock", article("Dock ledger", ("The wharfinger kept the dock.",)))
    found = searched(app, "wharfinger")
    assert found_ids(found, "item") == [item_id], f"an item just read was not found: {found}"
    document = app.settled(item_id)["reading"]["document"]
    app.site.pages["dock"] = article("Dock ledger", ("The harbourmaster kept the dock.",))
    read_again(app, item_id, document)
    assert found_ids(searched(app, "harbourmaster"), "item") == [item_id], (
        "an item read again was not found by the words of its new revision"
    )
    assert found_ids(searched(app, "wharfinger"), "item") == [], (
        "an item read again was still found by words of its earlier revision alone"
    )


def test_an_item_whose_row_is_gone_is_found_no_more(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    app = start_app()
    gone, kept = keep_sources(
        app.store, LOCAL_OWNER, [("Gone", ["A brackish pool."]), ("Kept", ["A brackish bay."])]
    )
    assert set(found_ids(searched(app, "brackish"), "item")) == {gone.item, kept.item}, (
        "the items kept were not found"
    )
    with sqlite3.connect(tmp_path / "data" / LIBRARY_FILE) as connection:
        connection.execute("DELETE FROM item WHERE id = ?", (gone.item,))
    found = searched(app, "brackish")
    assert found_ids(found, "item") == [kept.item], f"an item that is gone was found: {found}"


def test_a_note_is_found_as_it_is_written_and_changed_and_not_once_it_is_deleted(
    start_app: Callable[..., App],
) -> None:
    app = start_app()
    written = app.client.post(
        "/api/notes",
        json={
            "edition": 1,
            "title": "Harbour",
            "markdown": "The **wharfinger** kept [the ledger](https://example.com).",
            "passages": [],
        },
    ).json()
    found = searched(app, "wharfinger")
    assert found_ids(found, "note") == [written["id"]], (
        f"a note just written was not found: {found}"
    )
    (note,) = found["found"]
    assert note["sentence"]["text"] == "The wharfinger kept the ledger.", (
        f"a note's sentence was not shown as its words read, without the marks: {note}"
    )
    assert note["words"] == ["wharfinger"], f"a note's words that hit are not given: {note}"
    changed = app.client.put(
        f"/api/notes/{written['id']}",
        json={"edition": 2, "title": "Harbour", "markdown": "The keeper kept it.", "passages": []},
    )
    assert changed.status_code == HTTPStatus.OK, f"a note was not changed: {changed.text}"
    assert found_ids(searched(app, "keeper"), "note") == [written["id"]], (
        "a note was not found by the words it was changed to"
    )
    assert found_ids(searched(app, "wharfinger"), "note") == [], (
        "a note was found by words it no longer holds"
    )
    app.client.delete(f"/api/notes/{written['id']}")
    assert found_ids(searched(app, "keeper"), "note") == [], "a note deleted was still found"


def test_a_hit_in_a_translation_opens_the_source_it_translates(
    start_app: Callable[..., App],
) -> None:
    app = start_app()
    source = "The harbour ledger was kept by the wharfinger. It was lost in a flood."
    translated = "港口的账簿由码头管理员保管。它在一场洪水中丢失了。"

    def wording(passage: Passage) -> str:
        return translated if plain(passage.text) == source else plain(passage.text)

    app.model.reset(translating(wording))
    document = kept_document(app.store, "ledger", "Ledger", [Paragraph(text=source, marks=[])])
    translated_whole(app, document.item_id)
    found = searched(app, "洪水")
    assert found_ids(found, "item") == [document.item_id], (
        f"an item was not found by words of its translation: {found}"
    )
    passage = found["found"][0]["passage"]
    anchor = passage["anchor"]
    assert passage["translation"]["text"] == translated, (
        f"a hit in the translation was not said to be in it: {passage}"
    )
    assert (anchor["block_number"], anchor["quote"]) == (
        0,
        source[anchor["start"] : anchor["end"]],
    ), f"a hit in the translation was not anchored in the source it translates: {anchor}"
    hit = passage["translation"]["sentence"]
    assert "洪水" in translated[hit["start"] : hit["end"]], (
        f"the sentence of the translation said to hold the hit does not hold it: {passage}"
    )


def test_an_items_hit_opens_at_its_sentence_as_a_citation_does(
    start_app: Callable[..., App],
) -> None:
    app = start_app()
    text = "Boats were counted at dawn. The wharfinger kept the ledger. Nobody read it."
    (kept,) = keep_sources(app.store, LOCAL_OWNER, [("Counting", [text])])
    (item,) = searched(app, "wharfinger")["found"]
    anchor = item["passage"]["anchor"]
    blocks = app.client.get(f"/api/items/{kept.item}/document").json()["blocks"]
    held = blocks[anchor["block_number"]]["text"][anchor["start"] : anchor["end"]]
    assert held == anchor["quote"] == "The wharfinger kept the ledger.", (
        f"a hit's anchor does not open the sentence that holds it: {anchor}"
    )
    words = item["passage"]["words"]
    marked = [words["text"][hit["start"] : hit["end"]] for hit in words["found"]]
    assert marked == ["wharfinger"], f"the words marked in a hit's passage are {marked}"


def index_rows(store: LibraryStore, holder_id: str) -> int:
    # How many texts of an item or a note the index holds.
    with store.read_transaction(LOCAL_OWNER) as transaction:
        return transaction.connection.execute(
            sqlalchemy.select(sqlalchemy.func.count()).where(
                indexed_text_table.c.holder_id == holder_id
            )
        ).scalar_one()


def test_a_damaged_item_does_not_stop_indexing_and_is_found_again_when_repaired(
    library_alone: tuple[LibraryStore, Finder], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, finder = library_alone
    (damaged,) = keep_sources(store, LOCAL_OWNER, [("Dock", ["A brackish pool."])])
    assert ids_of(search_all(finder, "brackish"), "item") == [damaged.item]
    with sqlite3.connect(str(store.engine.url.database)) as connection:
        (body,) = connection.execute(
            "SELECT body FROM item WHERE id = ?", (damaged.item,)
        ).fetchone()
        connection.execute("UPDATE item SET body = ? WHERE id = ?", ("{", damaged.item))

    monkeypatch.setattr(finder_module, "CATCH_UP_SECONDS", 0.0)
    assert not search_all(finder, "brackish").found
    (kept,) = keep_sources(store, LOCAL_OWNER, [("Bay", ["A brackish bay."])])
    assert finder.work_round()
    assert ids_of(search_all(finder, "brackish"), "item") == [kept.item]
    assert index_rows(store, damaged.item) == 0

    with sqlite3.connect(str(store.engine.url.database)) as connection:
        connection.execute("UPDATE item SET body = ? WHERE id = ?", (body, damaged.item))
    assert finder.work_round()
    assert set(ids_of(search_all(finder, "brackish"), "item")) == {kept.item, damaged.item}


def test_a_note_and_an_item_deleted_leave_nothing_of_theirs_in_the_index(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    (kept,) = keep_sources(store, LOCAL_OWNER, [("Brackish", ["A brackish pool."])])
    noted = write_note(store, "Brackish", "A brackish bay.")
    found = search_all(finder, "brackish")
    assert (ids_of(found, "item"), ids_of(found, "note")) == ([kept.item], [noted]), (
        f"an item and a note just kept were not found: {found}"
    )
    with store.transaction(LOCAL_OWNER) as transaction:
        Notes(transaction).remove(noted)
    # The item's row alone, which only a writer that does not hold to the library's keys can
    # delete, as in test_an_item_whose_row_is_gone_is_found_no_more.
    with sqlite3.connect(str(store.engine.url.database)) as connection:
        connection.execute("DELETE FROM item WHERE id = ?", (kept.item,))
    found = search_all(finder, "brackish")
    assert not found.found, f"an item and a note deleted were found: {found}"
    assert (index_rows(store, kept.item), index_rows(store, noted)) == (0, 0), (
        "the index kept texts of an item and a note deleted"
    )


def translated_as(store: LibraryStore, source: Source, words: str) -> None:
    # The source's one block translated into the reading language as the words, in place of any
    # translation it had.
    (text,) = source.blocks
    segment = Segment(start=0, end=len(text), text=words, marks=[])
    block = TranslatedBlock(block_number=0, model="stand-in", segments=[segment])
    with store.transaction(LOCAL_OWNER) as transaction:
        TranslationShelf(transaction).keep_block(source.document, READING_LANGUAGE, block)


def test_an_item_is_found_by_its_blocks_translation_as_it_is_written_again_and_thrown_away(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    (kept,) = keep_sources(store, LOCAL_OWNER, [("Plain", ["A plain source sentence."])])
    translated_as(store, kept, "omega rendering")
    assert ids_of(search_all(finder, "omega"), "item") == [kept.item], (
        "an item was not found by the words of its block's translation"
    )
    translated_as(store, kept, "sigma rendering")
    found = [ids_of(search_all(finder, words), "item") for words in ("omega", "sigma")]
    assert found == [[], [kept.item]], (
        f"an item whose block was translated again was found by the earlier words and by the "
        f"later ones as {found}, not by the later ones alone"
    )
    with store.transaction(LOCAL_OWNER) as transaction:
        TranslationShelf(transaction).discard_blocks(kept.document, READING_LANGUAGE)
    assert ids_of(search_all(finder, "sigma"), "item") == [], (
        "an item was found by the words of a translation thrown away"
    )


def test_an_item_read_into_another_document_is_found_by_neither_while_its_change_waits(
    library_alone: tuple[LibraryStore, Finder], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, finder = library_alone
    (kept,) = keep_sources(store, LOCAL_OWNER, [("Dock", ["The wharfinger kept the dock."])])
    assert ids_of(search_all(finder, "wharfinger"), "item") == [kept.item], (
        "an item just kept was not found"
    )
    with store.library(LOCAL_OWNER) as library:
        item = library.item(kept.item)
        document = document_of(
            item_id=kept.item,
            extractor="test",
            snapshot="0" * 64,
            media_type=HTML_MEDIA_TYPE,
            blocks=[Paragraph(text="The harbourmaster kept the dock.", marks=[])],
        )
        library.keep_document(document, datetime.now(UTC))
        reading = Read(title=kept.title, document=document.id, attempt=Settled())
        library.keep_item(item.model_copy(update={"reading": reading}))
    monkeypatch.setattr(finder_module, "CATCH_UP_SECONDS", 0.0)
    waiting = search_all(finder, "wharfinger")
    assert waiting.building and not waiting.found, (
        f"an item that holds another document was found by the earlier one's words while the "
        f"index had not taken it in: {waiting}"
    )


def timed_search(finder: Finder, query: str) -> tuple[Findings, float]:
    started = time.monotonic()
    findings = search_all(finder, query)
    return findings, time.monotonic() - started


def test_a_note_of_many_lines_that_hit_is_searched_in_the_time_its_length_takes(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    lines = 20_000
    noted = write_note(store, "Log", "\n".join(["a"] * lines))
    # The note is taken in first, so that the search alone is timed.
    search_all(finder, "unwritten")
    findings, taken = timed_search(finder, "a")
    assert taken < LONGEST_SEARCH_SECONDS, (
        f"a note of {lines} lines that hit was searched in {taken:.1f} s"
    )
    [note] = findings.found
    assert isinstance(note, FoundNote) and (note.id, note.words) == (noted, ["a"]), (
        f"the note was not found as it hits: {note}"
    )


def test_a_note_of_brackets_that_close_nothing_is_taken_in_in_the_time_its_length_takes(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    for line in ("[" * 64_000, "[.](" * 64_000):
        noted = write_note(store, "Brackets", f"wharf {line}")
        findings, taken = timed_search(finder, "wharf")
        assert taken < LONGEST_SEARCH_SECONDS, (
            f"a note of {line[:8]} and so on was taken in in {taken:.1f} s"
        )
        assert noted in ids_of(findings, "note"), f"a note of {line[:8]} and so on was not found"


def test_a_text_that_ends_in_a_long_run_of_full_stops_is_searched_in_the_time_its_length_takes(
    library_alone: tuple[LibraryStore, Finder],
) -> None:
    store, finder = library_alone
    text = "Alpha " + "." * 20_000
    (kept,) = keep_sources(store, LOCAL_OWNER, [("Stops", [text])])
    noted = write_note(store, "Stops", text)
    search_all(finder, "unwritten")
    findings, taken = timed_search(finder, "alpha")
    assert taken < LONGEST_SEARCH_SECONDS, (
        f"an item and a note that end in 20,000 full stops were searched in {taken:.1f} s"
    )
    assert (ids_of(findings, "item"), ids_of(findings, "note")) == ([kept.item], [noted]), (
        f"an item and a note that end in full stops were not found: {findings}"
    )


def made_before_search(folder: Path) -> tuple[list[str], list[str]]:
    # A library kept before there was a search: its items and notes, and none of the search's
    # tables and triggers.
    store = LibraryStore(folder)
    items = [
        source.item
        for source in keep_sources(
            store, LOCAL_OWNER, [(f"Moor {number}", ["moorland heath"]) for number in range(30)]
        )
    ]
    notes = [write_note(store, f"Heath {number}", "moorland") for number in range(10)]
    store.close()
    store.lock.release()
    with sqlite3.connect(folder / LIBRARY_FILE) as connection:
        # Its triggers, then its words tables, which take their own tables with them, then the
        # rest of its tables.
        for kind, made in [("TRIGGER", "%"), ("TABLE", "CREATE VIRTUAL%"), ("TABLE", "%")]:
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = ? AND name LIKE ? AND sql LIKE ?",
                (kind.lower(), SEARCH_TABLES, made),
            ).fetchall():
                connection.execute(f"DROP {kind} IF EXISTS {name}")
    return items, notes


def test_a_library_kept_before_the_search_says_it_is_built_only_once_it_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    items, notes = made_before_search(tmp_path)
    with sqlite3.connect(tmp_path / LIBRARY_FILE) as connection:
        connection.execute("UPDATE item SET body = ? WHERE id = ?", ("{", items.pop()))
    store = LibraryStore(tmp_path)
    try:
        finder = Finder(store=store)
        monkeypatch.setattr(finder_module, "CATCH_UP_SECONDS", 0.0)
        building = search_all(finder, "moorland")
        assert building.building and not building.found, (
            f"a library whose index waits to be built was not said to be building: {building}"
        )
        monkeypatch.setattr(finder_module, "CATCH_UP_SECONDS", UNHURRIED_SECONDS)
        built = search_all(finder, "moorland")
        assert not built.building, "a library whose index is built was said to be building"
        assert (sorted(ids_of(built, "item")), sorted(ids_of(built, "note"))) == (
            sorted(items),
            sorted(notes),
        ), f"a library kept before the search was not searched whole once built: {built}"
    finally:
        store.close()
        store.lock.release()


def test_a_library_kept_before_the_search_is_built_in_the_background_as_the_service_starts(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    items, notes = made_before_search(tmp_path / "data")
    monkeypatch.setattr(finder_module, "CATCH_UP_SECONDS", 0.0)
    app = start_app()
    listed = app.client.get("/api/items")
    assert listed.status_code == HTTPStatus.OK and len(listed.json()) == len(items), (
        "the service did not answer while the index of an earlier library was built"
    )
    deadline = time.monotonic() + WAIT_SECONDS
    while (answer := searched(app, "moorland", limit=50))["building"]:
        if time.monotonic() > deadline:
            pytest.fail("the index of a library kept before the search was not built in time")
        time.sleep(POLL_SECONDS)
    assert (sorted(found_ids(answer, "item")), sorted(found_ids(answer, "note"))) == (
        sorted(items),
        sorted(notes),
    ), f"the index built in the background does not hold the library whole: {answer}"
