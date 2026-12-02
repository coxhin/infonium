from http import HTTPStatus
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.naming import (
    answering,
    give,
    given_names,
    imported,
    known_by,
    long_names,
    names_by_voice,
    names_of_document,
    read_again,
    rename,
    unshown_names,
)
from tests.notebook import NOWHERE_DOCUMENT
from tests.recordings import ENGINE_IDS, PROPERTY, Talk, stood_in, talks
from tests.rereading import recaptioned
from tests.service import App, as_owner, new_owner

# The judgments of K4: what is no name is refused, and so is naming a speaker whom the reader may
# not name, and the names the speakers go by stay as they are.


@given(talk=talks(2, 5), data=st.data())
@PROPERTY
def test_a_name_that_shows_nothing_is_refused(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, data: Any
) -> None:
    """K4: a name of no characters, or of white space, control characters, characters ignored
    where they are shown and blank letters alone, is refused (422), and changes no name."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    give(app, read, talk, given_to := data.draw(names_by_voice(talk, given_names)))
    name = data.draw(unshown_names)
    response = rename(app, read.document, data.draw(st.sampled_from(talk.ids)), name)
    assert (response.status_code, names_of_document(app, read)) == (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        known_by(talk, given_to),
    ), f"K4: the name {name!r}, which shows nothing, was taken: {response.status_code}"


@given(talk=talks(2, 5), name=long_names, data=st.data())
@PROPERTY
def test_a_name_of_more_than_120_characters_is_refused(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, name: str, data: Any
) -> None:
    """K4: a name of more than 120 characters, the first and the last of which show something, is
    refused (422), and changes no name."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    response = rename(app, read.document, data.draw(st.sampled_from(talk.ids)), name)
    assert (response.status_code, names_of_document(app, read)) == (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        talk.numbered(),
    ), f"K4: a name of {len(name)} characters was taken: {response.status_code}"


@given(talk=talks(1, 7), name=given_names, data=st.data())
@PROPERTY
def test_a_speaker_the_document_does_not_have_is_not_found(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, name: str, data: Any
) -> None:
    """K4: naming a speaker of the engine's ids whom a document of two to seven speakers, or of one
    voice and so of no speakers, does not have is refused as not found (404), and gives nobody a
    name; and so is naming one of a document that the library does not hold."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    speakers = talk.numbered() if len(talk.ids) > 1 else {}
    absent = data.draw(st.sampled_from([id for id in ENGINE_IDS if id not in speakers]))
    statuses = (
        rename(app, read.document, absent, name).status_code,
        rename(app, NOWHERE_DOCUMENT, talk.ids[0], name).status_code,
    )
    found = (*statuses, names_of_document(app, read))
    assert found == (HTTPStatus.NOT_FOUND, HTTPStatus.NOT_FOUND, speakers), (
        "K4: naming a speaker a document does not have, or one of a document the library does "
        f"not hold, was not refused as not found, or named one that it has: {found}"
    )


@given(talk=talks(2, 5), name=given_names, data=st.data())
@PROPERTY
def test_a_speaker_of_another_owners_document_is_not_found(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, name: str, data: Any
) -> None:
    """K4: naming a speaker of a document that another owner's library holds, and reading the names
    of its speakers, are refused as not found (404), and leave the names the owner's speakers go
    by."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    with as_owner(new_owner()):
        statuses = (
            rename(app, read.document, data.draw(st.sampled_from(talk.ids)), name).status_code,
            app.client.get(f"/api/documents/{read.document}/speakers").status_code,
        )
    found = (*statuses, names_of_document(app, read))
    assert found == (HTTPStatus.NOT_FOUND, HTTPStatus.NOT_FOUND, talk.numbered()), (
        f"K4: speakers of another owner's document were named or shown: {found}"
    )


@given(talk=talks(2, 5), name=given_names, data=st.data())
@PROPERTY
def test_a_speaker_of_an_earlier_readings_document_is_not_found(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, name: str, data: Any
) -> None:
    """K4: naming a speaker of a document the recording was read into before it was read into the
    one it holds now is refused as not found (404), and leaves the names of both; which of two
    documents is the earlier one changes as the recording is read into the first again."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    first = imported(app, published)
    recordings.change(published, data.draw(recaptioned(talk)))
    second = read_again(app, first.item)
    for now, earlier, back in ((second, first, talk), (first, second, None)):
        before = [names_of_document(app, read) for read in (now, earlier)]
        speaker = data.draw(st.sampled_from(talk.ids))
        status = rename(app, earlier.document, speaker, name).status_code
        after = [names_of_document(app, read) for read in (now, earlier)]
        assert (status, after) == (HTTPStatus.NOT_FOUND, before), (
            f"K4: a speaker of an earlier reading's document was named: {status}"
        )
        if back is not None:
            recordings.change(published, back)
            assert read_again(app, first.item) == first, (
                "a recording read as at first again was not read into its first document"
            )
