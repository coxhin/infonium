from collections.abc import Callable
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from infonium.library import LOCAL_OWNER
from tests.naming import (
    answering,
    at_once,
    give,
    imported,
    known_by,
    names_by_voice,
    names_of_document,
    new_folder,
    read_again,
    rename,
    renaming,
    settled,
    stopped_after,
)
from tests.recordings import FEW_EXAMPLES, PROPERTY, Talk, stood_in, talks
from tests.rereading import Change, read_anew, recaptioned, shared_otherwise
from tests.service import App, as_owner, new_owner
from tests.subscribing import answered
from tests.test_naming_begun_again import Cut, cut_off
from tests.test_same_speakers import same_voices

# The judgments of K4 and K5 of the names a reader gave, as they are kept: each for the recording
# it was given in and its owner alone, in the order they were given, whatever else goes on as they
# are given.

NAMES = ("Ann", "Boris", "Celia", "王小明")
given_names = st.sampled_from(NAMES)
CAPTIONS = frozenset({Change.CAPTIONS})
MOST_RENAMES = 25


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_names_go_on_in_the_library_of_the_owner_who_gave_them_alone(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of a recording of two to five speakers that two owners have, some, all or none of whom
    each of the two names, the next reading of each owner's, with other captions, has the names that
    owner gave, and nobody else's."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    anew = data.draw(read_anew(talk, CAPTIONS))
    owners = (LOCAL_OWNER, new_owner())
    given_to = {owner: data.draw(names_by_voice(talk, given_names, least=0)) for owner in owners}
    items: dict[str, str] = {}
    for owner in owners:
        with as_owner(owner):
            read = imported(app, published)
            give(app, read, talk, given_to[owner])
            items[owner] = read.item
    recordings.change(published, anew)
    shown: dict[str, dict[str, str]] = {}
    for owner in owners:
        with as_owner(owner):
            shown[owner] = names_of_document(app, read_again(app, items[owner]))
    assert shown == {owner: known_by(anew, given_to[owner]) for owner in owners}, (
        "K5: names do not go on in the library of the owner who gave them, or go on in another's: "
        f"{shown}"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_names_go_on_in_the_recording_they_were_given_in_alone(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of two recordings of one owner's in which the same is said by the same voices, some, all
    or none of whom a reader names in each, the next reading of each, with other captions, has the
    names given in it, and none given in the other."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    anew = data.draw(read_anew(talk, CAPTIONS))
    given_to = [data.draw(names_by_voice(talk, given_names, least=0)) for _ in range(2)]
    published = [recordings.publish(app, talk) for _ in given_to]
    reads = [imported(app, each) for each in published]
    for read, names in zip(reads, given_to, strict=True):
        give(app, read, talk, names)
    for each in published:
        recordings.change(each, anew)
    shown = [names_of_document(app, read_again(app, read.item)) for read in reads]
    assert shown == [known_by(anew, names) for names in given_to], (
        f"K5: names do not go on in the recording they were given in, or go on in another: {shown}"
    )


@given(talk=talks(2, 3), data=st.data())
@FEW_EXAMPLES
def test_of_many_names_given_the_last_given_each_speaker_goes_on(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K5: of two or three speakers of a recording that is read again one to three times, each time
    with other captions, and who are renamed up to 25 times before each, each goes by the name given
    last in every document the recording is read into after."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    renames = st.lists(
        st.tuples(st.integers(0, len(talk.ids) - 1), given_names), max_size=MOST_RENAMES
    )
    given_to: dict[int, str] = {}
    for number, named in enumerate(data.draw(st.lists(renames, min_size=1, max_size=3))):
        for voice, name in named:
            answered(rename(app, read.document, talk.ids[voice], name), "naming a speaker")
            given_to[voice] = name
        anew = data.draw(recaptioned(talk, f"reading{number}"))
        recordings.change(published, anew)
        read = read_again(app, read.item)
        shown = names_of_document(app, read)
        assert shown == known_by(anew, given_to), (
            f"K5: of many names the last given each speaker does not go on: {shown} for {given_to}"
        )


@given(talk=talks(2, 4), data=st.data(), readings=st.integers(2, 4))
@PROPERTY
def test_every_name_given_goes_to_who_is_the_same_and_the_one_given_last_stands(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any, readings: int
) -> None:
    """K5: of a recording read three to five times, each time as the engine hears two to four voices
    in it, any of which speaks each turn, some, all or none of whom a reader names after each, every
    speaker of the document it is read into goes by the name given last to a speaker of any of the
    documents before who is the same, and by their number where none was."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    given_to: list[tuple[Talk, str, str]] = []
    heard = [data.draw(shared_otherwise(talk, 4)) for _ in range(readings)]
    for number, anew in enumerate([talk, *heard]):
        if number:
            recordings.change(published, anew)
            read = read_again(app, read.item)
        expected = anew.numbered()
        for before, speaker, name in given_to:
            same = same_voices(before, anew)
            expected |= {same[speaker]: name} if speaker in same else {}
        shown = names_of_document(app, read)
        assert shown == expected, (
            "K5: a speaker does not go by the name given last to one of the documents before who "
            f"is the same: {shown} for {expected}"
        )
        for voice in data.draw(st.sets(st.integers(0, len(anew.ids) - 1))):
            name = f"Named {len(given_to)}"
            give(app, read, anew, {voice: name})
            given_to.append((anew, anew.ids[voice], name))


@given(talk=talks(2, 5), data=st.data(), names=st.lists(given_names, min_size=2, unique=True))
@FEW_EXAMPLES
def test_of_names_given_one_speaker_at_once_the_one_that_stands_goes_on(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any, names: list[str]
) -> None:
    """K4: of two to four names given one of two to five speakers at the same moment, each in a
    request of its own, one is what the speaker goes by then, once the recording is read into the
    same document again, and once it is read into another."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    read = imported(app, published)
    voice = data.draw(st.integers(0, len(talk.ids) - 1))
    at_once(*(renaming(app, read, talk.ids[voice], name) for name in names))
    stands = names_of_document(app, read)[talk.ids[voice]]
    assert stands in names, f"K4: of names given one speaker at once none stands: {stands!r}"
    again = names_of_document(app, read_again(app, read.item))
    anew = data.draw(read_anew(talk, CAPTIONS))
    recordings.change(published, anew)
    later = names_of_document(app, read_again(app, read.item))
    assert (again, later) == (known_by(talk, {voice: stands}), known_by(anew, {voice: stands})), (
        f"K4: of names given one speaker at once the one that stands, {stands!r}, does not go on: "
        f"{again} and {later}"
    )


@given(talk=talks(2, 5), data=st.data(), readings=st.integers(1, 3))
@FEW_EXAMPLES
def test_a_name_given_while_the_recording_is_read_into_the_same_document_stands(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any, readings: int
) -> None:
    """K4: of names given one of two to five speakers, whom a reader named in the document before,
    one after another while the recording is read into the same document again, one to three times,
    the last one given stands."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    before = imported(app, published)
    voice = data.draw(st.integers(0, len(talk.ids) - 1))
    give(app, before, talk, {voice: "Named before"})
    anew = data.draw(recaptioned(talk))
    recordings.change(published, anew)
    read = read_again(app, before.item)
    numbers = count(1)
    for _ in range(readings):
        answered(app.client.post(f"/api/items/{read.item}/reading"), "reading a recording again")
        reading = True
        while reading:
            name = f"Name {next(numbers)}"
            give(app, read, anew, {voice: name})
            entry = answered(app.client.get(f"/api/items/{read.item}"), "an item")
            reading = entry["reading"]["attempt"]["kind"] == "underway"
    shown = (settled(app, read.item), names_of_document(app, read))
    assert shown == (read, known_by(anew, {voice: name})), (
        "K4: the name given last while the recording was read into the same document again, "
        f"{name!r}, does not stand: {shown}"
    )


@given(talk=talks(2, 5), data=st.data(), cut=st.sampled_from(Cut))
@FEW_EXAMPLES
def test_names_given_before_the_service_stopped_go_on_to_a_document_read_after_it_starts(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    talk: Talk,
    data: Any,
    cut: Cut,
) -> None:
    """K5: names given some or all of two to five speakers before the service was stopped, or killed
    right after, go to the same speakers of the document that the recording is read into, with
    other captions, once the service has started again."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    given_to = data.draw(names_by_voice(talk, given_names))
    with stopped_after(start_app(folder=folder)) as app:
        app.model.reset(answering({}))
        published = recordings.publish(app, talk)
        read = imported(app, published)
        give(app, read, talk, given_to)
        left = cut_off(app, cut, folder, tmp_path)
    anew = data.draw(read_anew(talk, CAPTIONS))
    recordings.change(published, anew)
    with stopped_after(start_app(folder=left)) as again:
        shown = names_of_document(again, read_again(again, read.item))
    assert shown == known_by(anew, given_to), (
        f"K5: names given before the service was {cut} do not go on once it started again: {shown}"
    )
