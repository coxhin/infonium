from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.naming import (
    answering,
    give,
    imported,
    known_by,
    names_by_voice,
    names_of_document,
    names_settled,
    read_again,
)
from tests.recordings import FEW_EXAMPLES, PROPERTY, Talk, Way, introduced_talks, stood_in, talks
from tests.rereading import Change, read_anew, recaptioned, shared_otherwise
from tests.service import App
from tests.test_same_speakers import same_voices

# The judgments of K5: the names the reader gave go to the same speakers of the documents a
# recording is read into later, and a name a model recognised does not.

NAMES = ("Ann", "Boris", "Celia", "王小明")
given_names = st.sampled_from(NAMES)


@given(talk=talks(2, 5), data=st.data())
@PROPERTY
def test_names_the_reader_gave_go_to_who_says_the_same_and_to_nobody_else(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of two to five speakers, some or all of whom a reader named, read again as two to five
    voices, any of which speaks each turn, a name goes to the speaker who says more of the rows of
    words of the one it was given to than of anyone else's, and more than anyone else does, where
    these are more than half of them, and to no other."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    names = {talk.ids[voice]: name for voice, name in given_to.items()}
    anew = data.draw(shared_otherwise(talk, 5))
    same = same_voices(talk, anew)
    expected = anew.numbered() | {
        after: names[before] for before, after in same.items() if before in names
    }
    recordings.change(published, anew)
    found = names_of_document(app, read_again(app, read.item))
    assert found == expected, (
        "K5: a name the reader gave goes to a speaker who is another, or not to the same one: "
        f"{found} for {expected}"
    )


@given(talk=talks(2, 8), data=st.data(), way=st.sampled_from((Way.CAPTIONED, Way.UNCAPTIONED)))
@PROPERTY
def test_names_the_reader_gave_go_to_the_same_speakers_of_the_document_read_next(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any, way: Way
) -> None:
    """K5: of two to eight speakers, some or all of whom a reader named, read again with changed
    captions or with none any more, other edges of their turns, the engine's numbers for them
    exchanged or other advertisements before it, those named go by the reader's names, and the
    others by their numbers."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    anew = data.draw(read_anew(talk))
    recordings.change(published, anew)
    published.way = way
    names = names_of_document(app, read_again(app, read.item))
    assert names == known_by(anew, given_to), (
        "K5: names a reader gave do not go to the same speakers of the document that the "
        f"recording is read into next: {names} for {known_by(anew, given_to)}"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_names_the_reader_gave_go_on_past_a_reading_without_speakers(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of two to five speakers, some or all of whom a reader named, read again without the
    speaker engine and then with it, as before or changed, those named go by the reader's names,
    and the others by their numbers."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    anew = data.draw(st.just(talk) | read_anew(talk))
    recordings.change(published, data.draw(st.sampled_from([talk, anew])), has_engine=False)
    between = read_again(app, read.item)
    assert names_of_document(app, between) == {}, (
        "a recording read without the speaker engine has speakers"
    )
    recordings.change(published, anew)
    names = names_of_document(app, read_again(app, read.item))
    assert names == known_by(anew, given_to), (
        "K5: names a reader gave are lost where a reading without speakers came in between: "
        f"{names} for {known_by(anew, given_to)}"
    )


@given(talk=talks(3, 5), data=st.data())
@FEW_EXAMPLES
def test_names_the_reader_gave_go_on_past_a_reading_that_takes_two_speakers_for_one(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of three to five speakers, all of whom a reader named, read again with the turns of one
    heard as another's, and then with other captions and the turns as they were at first, each goes
    by the name the reader gave them."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    given_to = {voice: f"Person {voice}" for voice in range(len(talk.ids))}
    give(app, read, talk, given_to)
    other, taken_for = data.draw(st.permutations(sorted(given_to)))[:2]
    turns = [
        turn.model_copy(update={"voice": taken_for}) if turn.voice == other else turn
        for turn in talk.turns
    ]
    recordings.change(published, talk.model_copy(update={"turns": turns}))
    read_again(app, read.item)
    anew = data.draw(recaptioned(talk))
    recordings.change(published, anew)
    names = names_of_document(app, read_again(app, read.item))
    assert names == known_by(anew, given_to), (
        "K5: names a reader gave are lost where a reading that took two of the speakers for one "
        f"came in between: {names} for {known_by(anew, given_to)}"
    )


@given(talk=talks(2, 3), data=st.data())
@PROPERTY
def test_the_name_the_reader_gave_last_goes_to_the_same_speaker_of_every_later_document(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of two or three speakers, read again one to four times, each time as at first, in one
    of two other ways or without the speaker engine, after each of which a reader names some of
    them, or none, each speaker goes by the name the reader gave them last, or by their number."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    ways = [talk, data.draw(read_anew(talk)), data.draw(read_anew(talk))]
    published = recordings.publish(app, talk)
    read = imported(app, published)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read, talk, given_to)
    for way in data.draw(st.lists(st.sampled_from([0, 1, 2, None]), min_size=1, max_size=4)):
        anew = talk if way is None else ways[way]
        recordings.change(published, anew, has_engine=way is not None)
        read = read_again(app, read.item)
        names = names_of_document(app, read)
        expected = {} if way is None else known_by(anew, given_to)
        assert names == expected, (
            "K5: a speaker does not go by the name the reader gave them last in a document that "
            f"the recording is read into later: {names} for {expected}"
        )
        if way is not None:
            given_now = data.draw(names_by_voice(talk, given_names, least=0))
            give(app, read, anew, given_now)
            given_to = given_to | given_now


@given(talk=talks(2, 5), data=st.data(), has_engine_between=st.booleans())
@FEW_EXAMPLES
def test_the_name_given_last_goes_on_from_a_document_the_recording_was_read_into_before_others(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any, has_engine_between: bool
) -> None:
    """K5: of two to five speakers, some or all of whom a reader named in the second document of a
    recording, and then otherwise in the first, into which it was read again, each goes by the name
    given last in a third document, read into after a reading without speakers or not."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    first = imported(app, published)
    second, third = (data.draw(recaptioned(talk, heard)) for heard in ("second", "third"))
    recordings.change(published, second)
    given_to = data.draw(names_by_voice(talk, given_names))
    give(app, read_again(app, first.item), second, given_to)
    recordings.change(published, talk)
    assert read_again(app, first.item) == first, (
        "a recording read as at first again was not read into its first document"
    )
    given_last = {voice: f"{name}, later" for voice, name in given_to.items()}
    give(app, first, talk, given_last)
    if not has_engine_between:
        recordings.change(published, talk, has_engine=False)
        read_again(app, first.item)
    recordings.change(published, third)
    names = names_of_document(app, read_again(app, first.item))
    assert names == known_by(third, given_last), (
        "K5: the names the reader gave last, in a document that the recording was read into before "
        f"the one they named its speakers in first, do not go on: {names}"
    )


@given(introduced=introduced_talks(2, 5), data=st.data())
@PROPERTY
def test_a_name_a_model_recognised_does_not_stay_in_another_document_by_itself(
    app: App, monkeypatch: pytest.MonkeyPatch, introduced: tuple[Talk, dict[str, str]], data: Any
) -> None:
    """K5: of two to five speakers whom the model named, and some of whom or none a reader named
    after, read again with changed captions while the model refuses to name them, those the reader
    named go by the reader's names, and the others by their numbers."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    app.model.reset(answering({published.title: names}))
    read = imported(app, published)
    assert names_settled(app, read) == names, "K2: a model's names are not answered"
    given_to = data.draw(names_by_voice(talk, given_names, least=0))
    give(app, read, talk, given_to)
    app.model.reset(answering({}))
    anew = data.draw(read_anew(talk, frozenset({Change.CAPTIONS})))
    recordings.change(published, anew)
    again = read_again(app, read.item)
    assert names_settled(app, again) == known_by(anew, given_to), (
        "K5: a name a model recognised stays in another document by itself, or one a reader gave "
        "does not"
    )
