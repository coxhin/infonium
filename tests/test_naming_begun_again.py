import logging
from collections.abc import Callable
from enum import StrEnum
from itertools import islice, repeat
from pathlib import Path
from threading import Event
from time import sleep
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from infonium.library import LIBRARY_FILE, LOCAL_OWNER, Item, Read
from infonium.speakers.namer import Namer
from tests.conversation import held
from tests.model_standin import Asked, Finish, Reply
from tests.naming import (
    BEGUN,
    FAILURES,
    REFUSED,
    TITLE,
    First,
    ReadRecording,
    answering,
    asked_to_name,
    asked_twice,
    imported,
    material_of,
    names_settled,
    naming,
    namings_asked,
    namings_ended,
    new_folder,
    read_again,
    settled,
    stopped_after,
)
from tests.recordings import (
    FEW_EXAMPLES,
    PROPERTY,
    Published,
    Talk,
    Way,
    introduced_talks,
    stood_in,
    talks,
)
from tests.rereading import recaptioned
from tests.service import App, as_owner, new_owner
from tests.subscribing import answered, waited_for
from tests.test_subscriptions_kept import copied_library

# The judgments of K3: the naming of a recording's speakers, which begins again where the service's
# stopping cut it off, and where it failed only as the recording is read again.

# The owner beside the local one who may import a recording.
OTHER_OWNER = new_owner()


class Cut(StrEnum):
    # How the service comes to stop.
    STOPPED = "stopped"
    KILLED = "killed"


def cut_off(app: App, cut: Cut, folder: str, tmp_path: Path) -> str:
    # The service stops now. The folder that holds the library as it left it.
    if cut is Cut.STOPPED:
        app.stop()
        return folder
    left = new_folder()
    (tmp_path / left).mkdir()
    copied_library(tmp_path / folder / LIBRARY_FILE, tmp_path / left / LIBRARY_FILE)
    return left


@given(
    introduced=st.lists(introduced_talks(2, 5), min_size=1, max_size=3),
    owners=st.lists(st.sampled_from((LOCAL_OWNER, OTHER_OWNER)), min_size=3, max_size=3),
    cut=st.sampled_from(Cut),
)
@FEW_EXAMPLES
def test_a_naming_cut_off_by_the_services_stopping_begins_again_when_it_starts_again(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    introduced: list[tuple[Talk, dict[str, str]]],
    owners: list[str],
    cut: Cut,
) -> None:
    """K3: of one to three recordings of one or two owners, the first of which the model is being
    asked about and the others wait their turn as the service stops, every one is named by the
    model once the service has started again, whether it was stopped or killed."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    with stopped_after(start_app(folder=folder)) as app, held(app.model, naming({})):
        published = [recordings.publish(app, talk) for talk, _ in introduced]
        read = [
            imported_by(app, owner, each) for owner, each in zip(owners, published, strict=False)
        ]
        asked_to_name(app, published[0])
        left = cut_off(app, cut, folder, tmp_path)
    names = [named for _, named in introduced]
    titles = [each.title for each in published]
    app.model.reset(answering(dict(zip(titles, names, strict=True))))
    with stopped_after(start_app(folder=left)) as again:
        found = [
            names_settled_for(again, owner, each) for owner, each in zip(owners, read, strict=False)
        ]
    assert found == names, (
        f"K3: namings cut off as the service was {cut} did not begin again when it started: {found}"
    )


def imported_by(app: App, owner: str, published: Published) -> ReadRecording:
    with as_owner(owner):
        return imported(app, published)


def names_settled_for(app: App, owner: str, read: ReadRecording) -> dict[str, str]:
    with as_owner(owner):
        return names_settled(app, read)


@given(introduced=introduced_talks(2, 5))
@FEW_EXAMPLES
def test_a_recording_whose_reading_ends_as_the_service_stops_is_named_when_it_starts_again(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    introduced: tuple[Talk, dict[str, str]],
) -> None:
    """K3: a recording that is being fetched as the service is stopped, and is read after, has its
    speakers named by the model once the service has started again, and not before, and nothing is
    told to have failed."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    caplog.clear()
    talk, names = introduced
    with stopped_after(start_app(folder=folder)) as app:
        published = recordings.publish(app, talk, Way.FILE)
        fetch = app.site.held[published.title] = Event()
        app.model.reset(answering({published.title: names}))
        item = answered(app.link(published.address), "importing a recording by its address")["id"]
        waited_for(
            lambda: app.site.hits[f"/page/{published.title}"],
            lambda hits: hits > 0,
            "fetching a sound",
        )
        app.stop()
        fetch.set()
        waited_for(
            lambda: item_kept(app, item),
            lambda kept: isinstance(kept.reading, Read),
            "the end of a reading as the service stops",
        )
        asked = namings_asked(app, published.title)
    with stopped_after(start_app(folder=folder)) as again:
        found = names_settled(again, settled(again, item))
    failed = [told.getMessage() for told in caplog.records if told.levelno >= logging.ERROR]
    assert (found, asked, failed) == (names, [], []), (
        "K3: the naming of a recording whose reading ended as the service stopped did not begin "
        f"when it started again, or began before, or something failed: {found} {asked} {failed}"
    )


@given(talk=talks(2, 5))
@settings(FEW_EXAMPLES, max_examples=2)
def test_the_naming_of_a_recording_read_as_the_service_starts_begins_once(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, talk: Talk
) -> None:
    """K3: of a recording that was being fetched as the service was killed, and that is read once it
    starts again, the model, which fails to name the speakers, is asked once, also where the
    service takes a second to look for the namings that its stopping cut off."""
    recordings, folder, failing = stood_in(monkeypatch), new_folder(), Event()
    with stopped_after(start_app(folder=folder)) as app:
        published = recordings.publish(app, talk, Way.FILE)
        fetch = app.site.held[published.title] = Event()
        answered(app.link(published.address), "importing a recording by its address")
        waited_for(
            lambda: app.site.hits[f"/page/{published.title}"],
            lambda hits: hits > 0,
            "fetching a sound",
        )
        left = cut_off(app, Cut.KILLED, folder, tmp_path)
        app.stop()
        fetch.set()
    failure = Reply(pieces=[BEGUN], finish=Finish.FAILED, gate=failing)
    app.model.reset(lambda asked: failure if is_naming_of(asked, published.title) else REFUSED)
    resume = Namer.resume

    def resume_late(namer: Namer) -> None:
        # A reading that went on before would have the model asked by now.
        patience = islice(repeat(0.05), 20)
        while not namings_asked(app, published.title) and (pause := next(patience, None)):
            sleep(pause)
        resume(namer)
        failing.set()

    with monkeypatch.context() as patched:
        patched.setattr(Namer, "resume", resume_late)
        with stopped_after(start_app(folder=left)) as again:
            waited_for(
                lambda: len(namings_asked(app, published.title)),
                lambda asked: asked > 0,
                "asking the model to name the speakers of a recording read as the service starts",
            )
            namings_ended(again, recordings)
            asked = len(namings_asked(app, published.title))
    assert asked == 1, (
        "K3: the naming of a recording read as the service starts, which failed, was begun "
        f"{asked} times"
    )


def is_naming_of(asked: Asked, title: str) -> bool:
    return any(material[TITLE] == title for material in material_of(asked))


def item_kept(app: App, item: str) -> Item:
    with app.store.library(LOCAL_OWNER) as library:
        return library.item(item)


@given(introduced=introduced_talks(2, 5), failure=st.sampled_from(sorted(FAILURES)))
@FEW_EXAMPLES
def test_a_naming_that_failed_does_not_begin_again_when_the_service_starts_again(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    introduced: tuple[Talk, dict[str, str]],
    failure: str,
) -> None:
    """K3: where the model failed to name a recording's speakers, in any of the ways drawn, a
    service that starts again does not ask it to."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    talk, names = introduced
    with stopped_after(start_app(folder=folder)) as app:
        app.model.reset(lambda asked: FAILURES[failure])
        published = recordings.publish(app, talk)
        names_settled(app, imported(app, published))
    app.model.reset(answering({published.title: names}))
    with stopped_after(start_app(folder=folder)) as again:
        namings_ended(again, recordings)
        asked = namings_asked(again, published.title)
    assert not asked, (
        f"K3: a naming that failed with {failure} began again when the service started again"
    )


@given(introduced=introduced_talks(2, 5), failure=st.sampled_from(sorted(FAILURES)), data=st.data())
@PROPERTY
def test_a_naming_that_failed_begins_again_when_the_recording_is_read_again(
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    introduced: tuple[Talk, dict[str, str]],
    failure: str,
    data: Any,
) -> None:
    """K3: where the model failed to name a recording's speakers, in any of the ways drawn, they
    are named once the recording is read again, into the same document or, its captions changed,
    into another."""
    recordings = stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk)
    app.model.reset(lambda asked: FAILURES[failure])
    read = imported(app, published)
    names_settled(app, read)
    app.model.reset(answering({published.title: names}))
    changed = data.draw(st.booleans())
    if changed:
        people = {voice: names[speaker] for voice, speaker in enumerate(talk.ids)}
        recordings.change(published, data.draw(recaptioned(talk)).introducing(people))
    again = read_again(app, read.item)
    assert (again.document != read.document) == changed, (
        "a recording read again was not read into the document its captions give"
    )
    assert names_settled(app, again) == names, (
        f"K3: a naming that failed with {failure} did not begin again when the recording was read "
        f"again into {'another' if changed else 'the same'} document"
    )


@given(introduced=introduced_talks(2, 5), first=st.sampled_from(First), cut=st.sampled_from(Cut))
@FEW_EXAMPLES
def test_a_naming_begun_by_a_later_reading_and_cut_off_begins_again(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    introduced: tuple[Talk, dict[str, str]],
    first: First,
    cut: Cut,
) -> None:
    """K3: where a recording was read again into the same document while its speakers were being
    named, that naming failed or named one of them, and the service stops, or is killed, while the
    model is being asked again, the speakers are named once the service has started again."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    talk, names = introduced
    gates = (Event(), Event())
    with stopped_after(start_app(folder=folder)) as app:
        published = recordings.publish(app, talk)
        asked_twice(app, first, names, gates)
        read = imported(app, published)
        asked_to_name(app, published)
        read_again(app, read.item)
        gates[0].set()
        asked_to_name(app, published, 2)
        left = cut_off(app, cut, folder, tmp_path)
        gates[1].set()
    app.model.reset(answering({published.title: names}))
    with stopped_after(start_app(folder=left)) as again:
        found = names_settled(again, read)
    assert found == names, (
        f"K3: a naming begun by a later reading, after a reply {first}, and cut off as the service "
        f"was {cut}, did not begin again when it started again: {found}"
    )
