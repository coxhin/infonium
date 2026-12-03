import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Event
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.model_standin import TRANSLATION_MODEL
from tests.naming import (
    FAILURES,
    TITLE,
    First,
    answering,
    asked_to_name,
    asked_twice,
    document_view,
    give,
    imported,
    known_by,
    material_of,
    names_settled,
    naming,
    naming_held,
    namings_asked,
    namings_ended,
    numbers_known_by,
    read_again,
    speakers_view,
)
from tests.recordings import (
    FEW_EXAMPLES,
    PEOPLE,
    PROPERTY,
    Talk,
    introduced_talks,
    long_talks,
    stood_in,
    talks,
)
from tests.rereading import recaptioned
from tests.service import SETTLE_SECONDS, App
from tests.subscribing import answered

# The judgments of K2: the names a model gives a recording's speakers, and their being awaited while
# it is being asked who they are.

# Where an item's first revision is answered with its document.
FIRST_REVISION = "revisions/1/document"
# Names of two words, none of which is said in a recording here or told of it.
STRANGERS = ("Zora Pemberton", "Ivo Strand", "Quentin Marlowe", "Wren Halloway", "Yusuf Okonkwo")


@given(introduced=introduced_talks(2, 5), data=st.data())
@PROPERTY
def test_the_names_a_model_gives_are_answered_once_it_has_given_them(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K2: of a recording in which two to five speakers give their own names, once the model has
    named one or more of them by these, they are answered by them, the others by their numbers."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    told = data.draw(st.sets(st.sampled_from(sorted(names)), min_size=1))
    named = {speaker: name for speaker, name in names.items() if speaker in told}
    app.model.reset(lambda asked: naming(named))
    read = imported(app, recordings.publish(app, talk))
    assert names_settled(app, read) == talk.numbered() | named, (
        f"K2: the speakers a model named {named} are not answered by their names"
    )


@given(introduced=introduced_talks(2, 5), data=st.data())
@PROPERTY
def test_names_that_what_is_said_does_not_bear_out_are_not_answered(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K2: of a recording in which two to five speakers give their own names, where the model names
    one or more of them by names of two words neither of which is said in the recording or told of
    it, and the others by their own names, once it has named them those go by their numbers, and
    the others by their own names."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    unheard = data.draw(st.lists(st.sampled_from(talk.ids), min_size=1, unique=True))
    strangers = dict(zip(unheard, data.draw(st.permutations(STRANGERS)), strict=False))
    app.model.reset(lambda asked: naming(names | strangers))
    read = imported(app, recordings.publish(app, talk))
    shown = names_settled(app, read)
    borne_out = {speaker: name for speaker, name in names.items() if speaker not in strangers}
    assert shown == talk.numbered() | borne_out, (
        f"K2: names a model gave, {strangers}, no word of which is said or told, are answered, or "
        f"the names that speakers give as their own are not: {shown}"
    )


@given(talk=talks(2, 5))
@FEW_EXAMPLES
def test_the_model_that_translates_is_asked_once_who_the_speakers_are(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk
) -> None:
    """K2: of a recording of two to five speakers, the model that the settings name to translate
    is asked who the speakers are, in one request, and no other model is."""
    recordings = stood_in(monkeypatch)
    app.model.reset(lambda asked: naming({}))
    published = recordings.publish(app, talk)
    names_settled(app, imported(app, published))
    models = [
        asked.body["model"]
        for asked in app.model.asked()
        if any(material[TITLE] == published.title for material in material_of(asked))
    ]
    assert models == [TRANSLATION_MODEL], (
        f"K2: the speakers of a recording are not asked of the model that translates, "
        f"{TRANSLATION_MODEL}, in one request, but of {models}"
    )


@given(first=talks(2, 5), second=talks(2, 5))
@FEW_EXAMPLES
def test_names_are_awaited_while_the_model_is_asked_or_is_to_be(
    app: App, monkeypatch: pytest.MonkeyPatch, first: Talk, second: Talk
) -> None:
    """K2: of two recordings, while the model is held as it is asked to name the speakers of one,
    the names of that one and of the other, whose turn comes after, are awaited, and the document
    of each says so."""
    recordings = stood_in(monkeypatch)
    published = [recordings.publish(app, talk) for talk in (first, second)]
    with naming_held(app, recordings, naming({})):
        read = [imported(app, each) for each in published]
        asked_to_name(app, published[0])
        awaited = [
            view["awaited"]
            for each in read
            for view in (
                speakers_view(app, each.document),
                document_view(app, each.item)["speakers"],
            )
        ]
    assert awaited == [True] * 4, (
        "K2: of a recording whose speakers the model is being asked to name, and of one whose "
        f"speakers it is to be asked to name next, names are not awaited: {awaited}"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_no_names_are_awaited_where_the_reader_named_every_speaker(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K2: of two to five speakers, every one of whom a reader named, no names are awaited once the
    recording is read again, into the same document or, its captions changed, into another, while
    the model is being asked about another recording."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published, other = (recordings.publish(app, talk) for _ in range(2))
    read = imported(app, published)
    given_to = {voice: f"Person {voice}" for voice in range(len(talk.ids))}
    give(app, read, talk, given_to)
    anew = data.draw(st.just(talk) | recaptioned(talk))
    recordings.change(published, anew)
    with naming_held(app, recordings, naming({})):
        imported(app, other)
        asked_to_name(app, other)
        view = speakers_view(app, read_again(app, read.item).document)
    named = {
        "names": known_by(anew, given_to),
        "numbers": numbers_known_by(anew, given_to),
        "awaited": False,
    }
    assert view == named, (
        f"K2: names are awaited of a recording all of whose speakers a reader named: {view}"
    )


def speakers_of_document_at(app: App, path: str) -> dict[str, Any]:
    speakers: dict[str, Any] = answered(app.client.get(path), "answering a document")["speakers"]
    return speakers


def seen_until_settled(look: Callable[[], dict[str, Any]]) -> list[dict[str, Any]]:
    # What is answered, asked again and again, up to the first answer that no names are awaited,
    # and once more.
    seen = [look()]
    deadline = time.monotonic() + SETTLE_SECONDS
    while seen[-1]["awaited"] and time.monotonic() < deadline:
        seen.append(look())
    return [*seen, look()]


@given(talk=long_talks(), people=st.permutations(PEOPLE))
@FEW_EXAMPLES
def test_every_answer_shows_the_names_or_says_that_they_are_awaited(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, people: list[str]
) -> None:
    """K2: of a long recording whose two speakers the model names, the document, the document of
    its revision and the document's speakers, each asked for again and again from two threads as the
    model's reply ends, are answered by the speakers' numbers and as awaiting names, or by their
    names and as awaiting none, and not otherwise."""
    recordings = stood_in(monkeypatch)
    names = dict(zip(talk.ids, people, strict=False))
    published = recordings.publish(app, talk.introducing(dict(enumerate(people[:2]))))
    with (
        naming_held(app, recordings, naming(names)) as gate,
        ThreadPoolExecutor(max_workers=6) as pool,
    ):
        read = imported(app, published)
        asked_to_name(app, published)
        documents = [f"/api/items/{read.item}/{path}" for path in ("document", FIRST_REVISION)]
        looks = [
            partial(speakers_view, app, read.document),
            *(partial(speakers_of_document_at, app, path) for path in documents),
        ]
        looking = [pool.submit(seen_until_settled, look) for look in looks * 2]
        gate.set()
        seen = [view for each in looking for view in each.result()]
    assert names_settled(app, read) == names, "K2: a model's names are not answered"
    others = [
        view
        for view in seen
        if view
        not in (
            {"names": talk.numbered(), "numbers": talk.numbers(), "awaited": True},
            {"names": names, "numbers": {}, "awaited": False},
        )
    ]
    assert not others, (
        "K2: a recording's speakers are answered neither by their numbers as names are awaited nor "
        f"by their names as none are awaited: {others}"
    )


@given(talk=talks(2, 5), failure=st.sampled_from(sorted(FAILURES)))
@PROPERTY
def test_a_model_that_fails_leaves_the_speakers_numbered_and_no_names_awaited(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, failure: str
) -> None:
    """K2: once a model has failed to name a recording's speakers, in any of the ways drawn, no
    names are awaited and the speakers are numbered."""
    recordings = stood_in(monkeypatch)
    app.model.reset(lambda asked: FAILURES[failure])
    published = recordings.publish(app, talk)
    read = imported(app, published)
    assert names_settled(app, read) == talk.numbered(), (
        f"K2: a model that fails with {failure} does not leave the speakers numbered"
    )
    assert namings_asked(app, published.title), (
        "K2: the model was not asked to name the speakers of a recording that may be named"
    )


@given(introduced=introduced_talks(2, 5), first=st.sampled_from(First))
@FEW_EXAMPLES
def test_names_are_awaited_while_the_model_is_asked_again_for_a_later_reading(
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    introduced: tuple[Talk, dict[str, str]],
    first: First,
) -> None:
    """K2: where a recording is read again into the same document while its speakers are being
    named, and that naming then fails or names one of them, names are awaited while the model is
    being asked again."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    gates = (Event(), Event())
    app.model.reset(answering({}))
    namings_ended(app, recordings)
    asked_twice(app, first, names, gates)
    try:
        read = imported(app, published)
        asked_to_name(app, published)
        read_again(app, read.item)
        gates[0].set()
        asked_to_name(app, published, 2)
        view = speakers_view(app, read.document)
    finally:
        for gate in gates:
            gate.set()
        namings_ended(app, recordings)
    assert view["awaited"], (
        "K2: while the model is being asked to name a recording's speakers again, after a reply "
        f"{first} as the recording was read before, no names are awaited: {view}"
    )
