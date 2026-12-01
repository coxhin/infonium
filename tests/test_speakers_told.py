import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.citing import numbered_blocks
from infonium.document import (
    Block,
    Code,
    Document,
    Figure,
    Heading,
    ListItem,
    Naming,
    Paragraph,
    Quotation,
    Speaker,
    Table,
    TimePlace,
    document_of,
)
from infonium.library_tools import Shelf, library_outline
from tests.conversation import asking
from tests.naming import REFUSED, documents_given, rename
from tests.recordings import ENGINE_IDS, PROPERTY
from tests.service import OVERVIEW, App, as_owner, new_owner
from tests.subscribing import answered
from tests.translation_standin import kept_document

# The judgments of M1 and M2: what a model is told of who speaks a document's blocks, as the
# document is given to it whole and as the library's tools answer blocks of it. What a model was
# told before speakers were told apart is written out here by the form it has had since: of a
# document, its title and those of its blocks that hold text; of a block, its number, whether it
# is a heading, and its text.

RECORDING = "recording"
SPEAKER = "speaker"
NAMES = ("Ann Lee", "王小明", "说话人 1", "Boris Vale", 'The "host", {ann}')
RECORDING_TYPES = ("audio/mp4", "audio/mpeg", "video/mp4", "video/webm")
OTHER_TYPES = ("text/html", "application/pdf", "text/plain", "audiobook/mp4", "application/mp4")
# A word that a search finds, which no other text holds, and how many blocks a search answers.
WORD = "quorvex"
MOST_FOUND = 8
QUESTION = "Who says so?"
titles = st.text(min_size=1, max_size=20)
texts = st.one_of(
    st.just(""),
    st.sampled_from(
        ("The ledger was lost.", "港口的账簿", '{"speaker": "Ann", "recording": true}')
    ),
    st.text(st.characters(categories=("L", "N", "P", "S")), min_size=1, max_size=12),
)
other_blocks: st.SearchStrategy[Block] = st.one_of(
    st.builds(Heading, level=st.integers(1, 6), text=texts, marks=st.just([])),
    st.builds(Paragraph, text=texts, marks=st.just([])),
    st.builds(
        ListItem,
        ordered=st.booleans(),
        depth=st.integers(0, 2),
        position=st.integers(1, 3),
        continues=st.booleans(),
        text=texts,
        marks=st.just([]),
    ),
    st.builds(Quotation, text=texts, marks=st.just([])),
    st.builds(Code, text=texts),
    st.builds(Table, text=texts),
    st.builds(Figure, source=st.just("https://pictures.test/1"), text=texts),
)


def spoken_block(text: str, speaker: str | None) -> Paragraph:
    # A paragraph of a recording, said by a speaker or by none.
    places = [TimePlace(start=0, end=len(text), moment=0, duration=1)] if text else []
    return Paragraph(text=text, marks=[], places=list(places), speaker=speaker)


spoken_blocks = st.builds(spoken_block, texts, st.none() | st.sampled_from(ENGINE_IDS[:4]))
other_documents = st.builds(
    document_of,
    item_id=st.just("item"),
    extractor=st.just("made-up/1"),
    snapshot=st.just("0" * 64),
    media_type=st.sampled_from(OTHER_TYPES),
    blocks=st.lists(other_blocks, min_size=1, max_size=5),
)


@st.composite
def recorded_documents(draw: st.DrawFn) -> Document:
    # Documents of recordings, whose speakers are numbered, recognised or given names.
    document = document_of(
        item_id="item",
        extractor="made-up/1",
        snapshot="0" * 64,
        media_type=draw(st.sampled_from(RECORDING_TYPES)),
        blocks=draw(st.lists(spoken_blocks, min_size=1, max_size=6)),
    )
    speakers = {
        id: Speaker(name=draw(st.sampled_from(NAMES)), naming=draw(st.sampled_from(Naming)))
        for id in document.speakers
    }
    return document.model_copy(update={"speakers": speakers})


def as_before(number: int, block: Block) -> dict[str, Any]:
    # A block as a model was given it before speakers were told apart.
    return {"block": number, "heading": isinstance(block, Heading), "text": block.text}


def told_blocks(blocks: list[Block]) -> list[tuple[int, Block]]:
    return [(number, block) for number, block in enumerate(blocks) if block.text]


def unspoken_dropped(told: dict[str, Any]) -> dict[str, Any]:
    # A block told, without a speaker where it names nobody.
    return {key: value for key, value in told.items() if key != SPEAKER or value is not None}


def speaker_told(block: Block, names: dict[str, str]) -> dict[str, str]:
    # What is told of a block besides, by the names the document's speakers go by.
    spoken = block.speaker if isinstance(block, Paragraph) else None
    return {} if spoken is None else {SPEAKER: names[spoken]}


# M1: the document whole.


@given(title=titles, document=other_documents)
def test_a_model_is_told_of_a_document_that_is_no_recording_what_it_was_told_before(
    title: str, document: Document
) -> None:
    """M1: the JSON a model is given of a document of any kind but a recording's, of blocks of
    every kind, with texts or without, holds the title and the blocks that hold text as it did
    before speakers were told apart, and neither "recording" nor any "speaker"."""
    told = json.loads(numbered_blocks(title, document))
    assert told == {
        "title": title,
        "blocks": [as_before(number, block) for number, block in told_blocks(document.blocks)],
    }, f"M1: a model is told otherwise than before of a {document.media_type} document: {told}"


@given(title=titles, document=recorded_documents())
def test_a_model_is_told_that_a_recording_is_one_and_who_speaks_each_block(
    title: str, document: Document
) -> None:
    """M1: the JSON a model is given of a recording's document says that it is a recording, and of
    each block that holds text what it said before, with the name its speaker goes by where a
    speaker speaks it, and with nobody's where none does."""
    told = json.loads(numbered_blocks(title, document))
    names = {id: speaker.name for id, speaker in document.speakers.items()}
    blocks = [unspoken_dropped(block) for block in told.pop("blocks")]
    assert told == {"title": title, RECORDING: True}, (
        f"M1: a model is not told of a recording that it is one: {told}"
    )
    assert blocks == [
        {**as_before(number, block), **speaker_told(block, names)}
        for number, block in told_blocks(document.blocks)
    ], f"M1: a model is not told who speaks each block of a recording: {blocks}"


class Kept(BaseModel):
    # A document in an owner's library.
    owner: str
    title: str
    document: Document


def kept(app: App, document: Document, owner: str, given_to: dict[str, str]) -> Kept:
    # A document made up, kept in an owner's library, and the names its reader then gives its
    # speakers.
    title = f"Source {uuid4().hex}"
    held = kept_document(
        app.store, uuid4().hex, title, document.blocks, document.media_type, owner=owner
    )
    with as_owner(owner):
        for speaker, name in given_to.items():
            answered(rename(app, held.id, speaker, name), "naming a speaker")
    return Kept(owner=owner, title=title, document=held)


def names_now(app: App, source: Kept) -> dict[str, str]:
    with as_owner(source.owner):
        view = answered(
            app.client.get(f"/api/items/{source.document.item_id}/document"), "a document"
        )
    names: dict[str, str] = view["speakers"]["names"]
    return names


def asked_of(app: App, source: Kept) -> list[dict[str, Any]]:
    # What models are given of a document, asked for a digest of it and a question about it.
    item = source.document.item_id
    app.model.reset(lambda asked: REFUSED)
    with as_owner(source.owner):
        app.client.post(f"/api/items/{item}/digest", json=OVERVIEW)
        asking(app.client, f"/api/items/{item}/conversation", QUESTION)
    return documents_given(app)


def names_for(document: Document) -> st.SearchStrategy[dict[str, str]]:
    # Names that a reader gives some of a document's speakers, or none.
    return st.dictionaries(st.sampled_from(sorted(document.speakers)), st.sampled_from(NAMES))


def drawn_names(data: Any, document: Document) -> dict[str, str]:
    names: dict[str, str] = data.draw(names_for(document)) if document.speakers else {}
    return names


@given(document=recorded_documents() | other_documents, data=st.data())
@PROPERTY
def test_a_digest_and_a_conversation_are_told_the_speakers_as_the_document_names_them_now(
    app: App, document: Document, data: Any
) -> None:
    """M1: of a document in the library, a recording's, some of whose speakers a reader named or
    none, or another's, the models asked for a digest and a question are told that it is a
    recording and who speaks each block, by the names the document answers now, where it is one,
    and what they were told before where it is not."""
    source = kept(app, document, new_owner(), drawn_names(data, document))
    names = names_now(app, source)
    is_recording = document.media_type in RECORDING_TYPES
    told = asked_of(app, source)
    assert [
        {
            **given_document,
            "blocks": [unspoken_dropped(block) for block in given_document["blocks"]],
        }
        for given_document in told
    ] == [
        {
            "title": source.title,
            **({RECORDING: True} if is_recording else {}),
            "blocks": [
                {**as_before(number, block), **speaker_told(block, names)}
                for number, block in told_blocks(document.blocks)
            ],
        }
    ] * 2, f"M1: the models asked of a {document.media_type} document are told otherwise: {told}"


# M2: the library's tools.


def tool(app: App, owner: str, name: str) -> Callable[..., dict[str, Any]]:
    # A tool of the library's conversation as a model calls it, by its arguments, and what it
    # answers.
    with app.store.library(owner) as library:
        outline = library_outline(library)
    [found] = [
        each for each in Shelf(app.store, app.index, owner, outline).tools() if each.name == name
    ]

    def called(**arguments: object) -> dict[str, Any]:
        told: dict[str, Any] = json.loads(found.run(found.arguments.model_validate(arguments)))
        return told

    return called


@given(document=recorded_documents() | other_documents, data=st.data())
@PROPERTY
def test_the_read_tool_tells_of_the_blocks_it_answers_who_speaks_them_in_recordings_alone(
    app: App, document: Document, data: Any
) -> None:
    """M2: of a document in the library, a recording's, some of whose speakers a reader named or
    none, or another's, the read tool answers the blocks asked for, from any to any later one, with
    "recording" and who speaks each by the name the document answers now, where it is a
    recording's, and as before where it is not."""
    owner = new_owner()
    source = kept(app, document, owner, drawn_names(data, document))
    names = names_now(app, source)
    first = data.draw(st.integers(0, len(document.blocks) - 1))
    last = data.draw(st.integers(first, len(document.blocks) - 1))
    handle = source.document.id[:8]
    told = tool(app, owner, "read_blocks")(document=handle, first_block=first, last_block=last)
    blocks = [unspoken_dropped(block) for block in told.pop("blocks")]
    is_recording = document.media_type in RECORDING_TYPES
    assert told == {
        "document": handle,
        "title": source.title,
        "blocks_in_source": len(document.blocks),
        **({RECORDING: True} if is_recording else {}),
    }, f"M2: the read tool tells otherwise of a {document.media_type} document: {told}"
    assert blocks == [
        {**as_before(number, block), **speaker_told(block, names)}
        for number, block in enumerate(document.blocks)
        if first <= number <= last
    ], f"M2: the read tool does not tell who speaks each block of a recording alone: {blocks}"


def searched_document(data: Any, most: int) -> Document:
    # A document, a recording's or another's, of one block or of up to as many, each of which holds
    # the word that is searched for.
    texts_found = [f"{WORD} {number}" for number in range(data.draw(st.integers(1, most)))]
    is_recording = data.draw(st.booleans())
    speakers = st.none() | st.sampled_from(ENGINE_IDS[:4])
    blocks: list[Block] = [
        spoken_block(text, data.draw(speakers))
        if is_recording
        else data.draw(st.sampled_from([Quotation, Paragraph]))(text=text, marks=[])
        for text in texts_found
    ]
    kinds = RECORDING_TYPES if is_recording else OTHER_TYPES
    media_type = data.draw(st.sampled_from(kinds))
    return document_of("item", "made-up/1", "0" * 64, media_type, blocks)


@given(data=st.data(), count=st.integers(1, 4))
@PROPERTY
def test_the_search_tool_tells_of_the_blocks_it_answers_who_speaks_them_in_recordings_alone(
    app: App, data: Any, count: int
) -> None:
    """M2: of one to four documents in the library, recordings', some of whose speakers a reader
    named or none, and others', the search tool answers each block that holds a word with
    "recording" and who speaks it by the name its document answers now, where that is a
    recording's, and as before where it is not."""
    owner = new_owner()
    documents = [searched_document(data, MOST_FOUND // count) for _ in range(count)]
    sources = [kept(app, each, owner, drawn_names(data, each)) for each in documents]
    told = tool(app, owner, "search_blocks")(query=WORD)
    found = {(result.pop("document"), result["block"]): result for result in told["results"]}
    for result in found.values():
        assert result.pop("found_by"), "M2: a search does not say how it found a block"
    expected = {}
    for source in sources:
        names = names_now(app, source)
        is_recording = source.document.media_type in RECORDING_TYPES
        for number, block in enumerate(source.document.blocks):
            expected[source.document.id[:8], number] = {
                "block": number,
                "title": source.title,
                "text": block.text,
                **({RECORDING: True} if is_recording else {}),
                **speaker_told(block, names),
            }
    assert {place: unspoken_dropped(result) for place, result in found.items()} == expected, (
        "M2: the search tool does not tell of recordings' blocks alone who speaks them, by the "
        f"names their documents answer now: {found}"
    )
