import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.model_standin import Reply
from tests.naming import answering, document_view, imported, names_settled
from tests.recordings import PROPERTY, Talk, Way, stood_in, talks
from tests.rereading import Change, read_anew
from tests.service import OVERVIEW, App
from tests.subscribing import answered

# The judgment of what is quoted of a recording whose speakers are told apart.

# What captions say, of which the speakers may share one: sentences, clauses, words alone, in
# several scripts, with numbers and marks that no cut is made in, with marks that no words stand
# between, and the same words more than once.
SAID = (
    "The ferry left late. The ledger says so!",
    "The ferry left late.",
    "An unpunctuated run of words, or nearly",
    'A question? "An answer," she said, at 10:30, of 3.7 and 1,000,000.',
    "第一句。第二句\N{FULLWIDTH COMMA}还有第三句\N{FULLWIDTH QUESTION MARK}港口的账簿说的。",
    "他说 example.com 在 2026 年。",
    "🙂 Astral \N{MATHEMATICAL FRAKTUR SMALL N} letters; e\N{COMBINING ACUTE ACCENT} and more",
    "Я вижу. Ты видишь?",
    "The ferry left late. \N{HORIZONTAL ELLIPSIS} ! ?",
    "\N{EM DASH} ! \N{HORIZONTAL ELLIPSIS} And so the ledger says. \N{EM DASH} !",
    "Late! ! ! ! ! ! !",
    "! ? ! ? ! ? ! The ferry. ! ? ! ? ! ? !",
    "well",
)


@st.composite
def quoted_talks(draw: st.DrawFn) -> Talk:
    # Recordings of two to four speakers whose captions say any of these, and the edges of whose
    # turns the engine hears elsewhere than the captions begin and end.
    talk = draw(read_anew(draw(talks(2, 4)), frozenset({Change.EDGES})))
    captions = [
        said.model_copy(update={"text": draw(st.sampled_from(SAID))}) for said in talk.captions
    ]
    return talk.model_copy(update={"captions": captions})


def words_of(text: str) -> str:
    # The letters and digits of a text, in either case: a quote counts as found where its words
    # stand, however they are written.
    return "".join(filter(str.isalnum, text)).casefold()


def quoting(places: list[tuple[int, str]]) -> Reply:
    # A digest with a statement for each place, which quotes the words said there.
    statements = [
        {"text": f"Quoted {number}.", "citations": [{"block_number": block, "quote": quote}]}
        for number, (block, quote) in enumerate(places)
    ]
    sections = [{"title": "Quoted", "form": "list", "statements": statements}]
    return Reply(pieces=[json.dumps({"sections": sections}, ensure_ascii=False)])


@given(talk=quoted_talks(), way=st.sampled_from(Way))
@PROPERTY
def test_the_words_of_every_place_of_a_recording_are_found_again_where_they_are_quoted(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, way: Way
) -> None:
    """Of a recording of two to four speakers, however it comes, some of whose captions the speakers
    share, the words said in every place of every block, each quoted under its block's number in a
    digest, are found again as one anchor in that block, which holds these words."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk, way))
    names_settled(app, read)
    blocks = document_view(app, read.item)["blocks"]
    places = [
        (number, block["text"][place["start"] : place["end"]])
        for number, block in enumerate(blocks)
        for place in block["places"]
    ]
    assert places and {block["speaker"] for block in blocks} - {None}, (
        "a recording whose speakers are told apart has no words of theirs to quote"
    )
    app.model.reset(lambda asked: quoting(places))
    digest = answered(app.client.post(f"/api/items/{read.item}/digest", json=OVERVIEW), "a digest")
    [section] = digest["sections"]
    found = [
        [
            (
                anchor["block_number"],
                words_of(blocks[anchor["block_number"]]["text"][anchor["start"] : anchor["end"]]),
            )
            for anchor in statement["anchors"]
        ]
        for statement in section["statements"]
    ]
    assert found == [[(number, words_of(quote))] for number, quote in places], (
        "the words said in a place of a recording are not found again where they are quoted"
    )
