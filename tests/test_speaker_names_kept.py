from collections.abc import Callable
from http import HTTPStatus
from itertools import count
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.conversation import asking
from tests.naming import (
    REFUSED,
    answering,
    asked_to_name,
    at_once,
    document_view,
    documents_given,
    give,
    given_names,
    imported,
    known_by,
    name_words,
    names_by_voice,
    names_of_document,
    names_settled,
    naming,
    naming_held,
    namings_asked,
    new_folder,
    read_again,
    rename,
    renaming,
    settled,
    speakers_view,
    stopped_after,
    white_space,
)
from tests.recordings import FEW_EXAMPLES, PROPERTY, Talk, introduced_talks, stood_in, talks
from tests.rereading import recaptioned
from tests.service import OVERVIEW, App
from tests.subscribing import answered

# The judgments of K4: a name the reader gives a speaker stands for good.


@given(talk=talks(2, 8), data=st.data())
@PROPERTY
def test_a_name_the_reader_gives_is_answered_from_then_on(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: names that show something, on one line and of up to 120 characters, that a reader gives
    some of two to eight speakers one after another, some of them more than once, are taken, and
    answered as the speakers' names by what gives them, by the document and by the document's
    speakers."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    expected = names_settled(app, read)
    renames = data.draw(
        st.lists(st.tuples(st.sampled_from(talk.ids), given_names), min_size=1, max_size=5)
    )
    for speaker, name in renames:
        told = answered(rename(app, read.document, speaker, name), "naming a speaker")["names"]
        expected = {**expected, speaker: name}
        shown = (
            told,
            names_of_document(app, read),
            document_view(app, read.item)["speakers"]["names"],
        )
        assert shown == (expected, expected, expected), (
            f"K4: the name {name!r} that a reader gives {speaker} is not what the speaker goes by "
            f"where the name is given, in the document's speakers and in the document: {shown}"
        )


@given(talk=talks(2, 3), words=name_words, data=st.data())
@PROPERTY
def test_a_name_the_reader_gives_is_kept_on_one_line(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, words: list[str], data: Any
) -> None:
    """K4: a name of two to four words that a reader gives, with white space of any kind between
    them, and around them or not, is what the speaker goes by with one space between its words."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    gaps = [data.draw(white_space.filter(bool)) for _ in words]
    spaced = "".join(word + gap for word, gap in zip(words, gaps, strict=True))
    name = data.draw(white_space) + spaced.removesuffix(gaps[-1]) + data.draw(white_space)
    give(app, read, talk, {0: name})
    shown = names_of_document(app, read)
    assert shown == known_by(talk, {0: " ".join(words)}), (
        f"K4: the name {name!r} that a reader gives is not kept on one line: {shown}"
    )


@given(talk=talks(2, 5), data=st.data())
@PROPERTY
def test_a_name_the_reader_gives_leaves_the_documents_id_and_blocks_as_they_are(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: after a reader gave speakers of a document names, the item holds the document of the
    same id and the same blocks."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    before = document_view(app, read.item)
    give(app, read, talk, data.draw(names_by_voice(talk, given_names)))
    after = document_view(app, read.item)
    assert (after["id"], after["blocks"]) == (before["id"], before["blocks"]), (
        "K4: naming a speaker changed the document's id or its blocks"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_name_the_reader_gives_is_what_models_are_given(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: once a reader gave speakers names, the model asked for a digest of the recording and
    the one asked about it are given each block as spoken by the speaker's name as it is then."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    names_settled(app, read)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    app.model.reset(lambda asked: REFUSED)
    app.client.post(f"/api/items/{read.item}/digest", json=OVERVIEW)
    asking(app.client, f"/api/items/{read.item}/conversation", "Who says so?")
    given_documents = documents_given(app)
    names = known_by(talk, given_to)
    spoken = [names[block["speaker"]] for block in document_view(app, read.item)["blocks"]]
    assert [[block["speaker"] for block in told["blocks"]] for told in given_documents] == [
        spoken,
        spoken,
    ], (
        "K4: the models asked for a digest and about a recording are not given the names its "
        f"speakers go by now, {names}: {given_documents}"
    )


@given(introduced=introduced_talks(2, 5), data=st.data())
@PROPERTY
def test_a_naming_under_way_never_replaces_a_name_the_reader_gave(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K4: of two to five speakers, some or all of whom a reader names while the model is being
    asked, those go by the reader's names once the model has named them all, and the others by
    the model's."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    given_to = data.draw(names_by_voice(talk, given_names))
    with naming_held(app, recordings, naming(names)):
        read = imported(app, published)
        asked_to_name(app, published)
        give(app, read, talk, given_to)
    assert names_settled(app, read) == names | {
        talk.ids[voice]: name for voice, name in given_to.items()
    }, "K4: a naming under way replaced a name the reader gave, or named no other speaker"


@given(introduced=introduced_talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_naming_begun_after_never_replaces_a_name_the_reader_gave(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K4: of two to five speakers whom the model failed to name, those a reader named since go by
    the reader's names once the recording was read again and the model has named them all."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    app.model.reset(answering({}))
    read = imported(app, published)
    names_settled(app, read)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    app.model.reset(answering({published.title: names}))
    read_again(app, read.item)
    assert names_settled(app, read) == names | {
        talk.ids[voice]: name for voice, name in given_to.items()
    }, "K4: a naming begun after the reader named a speaker replaced that name"


@given(first=talks(2, 5), second=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_naming_whose_turn_comes_after_the_reader_named_every_speaker_asks_nothing(
    app: App, monkeypatch: pytest.MonkeyPatch, first: Talk, second: Talk, data: Any
) -> None:
    """K4: of a recording of two to five speakers whose naming waits for its turn while the model
    is held as it is asked about another, and every one of whose speakers a reader names
    meanwhile, the model is not asked who they are once its turn has come, and they go by the
    reader's names."""
    recordings = stood_in(monkeypatch)
    published = [recordings.publish(app, talk) for talk in (first, second)]
    given_to = data.draw(names_by_voice(second, given_names, least=len(second.ids)))
    with naming_held(app, recordings, naming({})):
        imported(app, published[0])
        asked_to_name(app, published[0])
        read = imported(app, published[1])
        give(app, read, second, given_to)
        awaited = speakers_view(app, read.document)["awaited"]
    assert awaited, "K2: the naming of a recording whose turn has not come is not awaited"
    shown = names_settled(app, read)
    asked = namings_asked(app, published[1].title)
    assert (asked, shown) == ([], known_by(second, given_to)), (
        "K4: once every speaker had a name the reader gave, the model was asked who they are, or "
        f"the reader's names do not stand: {len(asked)} requests, {shown}"
    )


@given(introduced=introduced_talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_name_the_reader_gives_replaces_the_one_a_model_gave(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K4: of two to five speakers whom the model has named, those a reader names go by the
    reader's names, the others by the model's."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    app.model.reset(answering({published.title: names}))
    read = imported(app, published)
    assert names_settled(app, read) == names, "K2: a model's names are not answered"
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    assert names_of_document(app, read) == names | {
        talk.ids[voice]: name for voice, name in given_to.items()
    }, "K4: a name the reader gave did not replace the one a model gave"


@given(talk=talks(2, 5), data=st.data())
@PROPERTY
def test_a_name_the_reader_gave_stands_where_the_recording_is_read_into_the_document_again(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: of two to five speakers, some or all of whom a reader named in a document, and some or
    all or none in the one before it, each goes by the name given last once the recording is read
    into that document again."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    before = imported(app, published)
    given_before = data.draw(names_by_voice(talk, given_names, least=0))
    give(app, before, talk, given_before)
    anew = data.draw(recaptioned(talk))
    recordings.change(published, anew)
    read = read_again(app, before.item)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, anew, given_to)
    again = read_again(app, before.item)
    expected = known_by(anew, given_before | given_to)
    assert (again, names_of_document(app, again)) == (read, expected), (
        "K4: a name the reader gave does not stand where the recording is read into the same "
        f"document again: {names_of_document(app, again)}"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_name_taken_as_the_recording_is_read_again_goes_on(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: of names given one of two to five speakers one after another while the recording is
    read again into another document, until one is refused, the last one taken is what the speaker
    goes by in the other."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    anew = data.draw(recaptioned(talk))
    recordings.change(published, anew)
    voice = data.draw(st.integers(0, len(talk.ids) - 1))
    taken: dict[int, str] = {}
    answered(app.client.post(f"/api/items/{read.item}/reading"), "reading a recording again")
    for number in count(1):
        entry = answered(app.client.get(f"/api/items/{read.item}"), "an item")
        response = rename(app, read.document, talk.ids[voice], f"Name {number}")
        if response.status_code == HTTPStatus.NOT_FOUND:
            break
        answered(response, "naming a speaker of the document the item holds")
        assert entry["reading"]["document"] == read.document, (
            "K4: a speaker of a document that the recording was read into before was named"
        )
        taken = {voice: f"Name {number}"}
    names = names_of_document(app, settled(app, read.item))
    assert names == known_by(anew, taken), (
        "K4: a name taken as the recording was read again into another document does not stand in "
        f"it: {names} for {taken}"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_name_the_reader_gave_is_kept_over_a_restart(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: names a reader gave are what the speakers go by once the service has started again."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    given_to = data.draw(names_by_voice(talk, given_names))
    with stopped_after(start_app(folder=folder)) as app:
        app.model.reset(answering({}))
        read = imported(app, recordings.publish(app, talk))
        give(app, read, talk, given_to)
    with stopped_after(start_app(folder=folder)) as again:
        names = names_of_document(again, read)
    assert names == known_by(talk, given_to), (
        f"K4: the names a reader gave did not stand once the service had started again: {names}"
    )


@given(talk=talks(2, 5), rounds=st.integers(3, 6))
@PROPERTY
def test_renames_of_several_speakers_at_once_all_stand(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, rounds: int
) -> None:
    """K4: of two to five speakers, each given a name in a request of its own sent at the same
    moment as the others', three to six times over, every one goes by the name given it last."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    for number in range(rounds):
        names = {speaker: f"{speaker} in round {number}" for speaker in talk.ids}
        at_once(*(renaming(app, read, speaker, name) for speaker, name in names.items()))
        shown = names_of_document(app, read)
        assert shown == names, (
            f"K4: of names given several speakers at once not every one stands: {shown}"
        )


@given(introduced=introduced_talks(2, 5), data=st.data())
@PROPERTY
def test_renames_at_the_moment_a_naming_ends_all_stand(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K4: of two to five speakers, some or all of whom a reader names, each in a request of its
    own, at the same moment as the model's reply that names them all ends, those go by the
    reader's names and the others by the model's."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    given_to = {
        talk.ids[voice]: name
        for voice, name in data.draw(names_by_voice(talk, given_names)).items()
    }
    with naming_held(app, recordings, naming(names)) as gate:
        read = imported(app, published)
        asked_to_name(app, published)
        at_once(
            gate.set, *(renaming(app, read, speaker, name) for speaker, name in given_to.items())
        )
    shown = names_settled(app, read)
    assert shown == names | given_to, (
        "K4: names a reader gave as a naming ended do not all stand, or the model's of the other "
        f"speakers do not: {shown}"
    )
