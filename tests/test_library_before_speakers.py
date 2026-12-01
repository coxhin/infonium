import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from infonium.library import LIBRARY_FILE
from infonium.subscriptions.feed import Feed, Posting
from tests.feed_standin import FeedStandin
from tests.naming import (
    CHANNEL,
    TITLE,
    answering,
    document_view,
    give,
    given_names,
    imported,
    known_by,
    materials_given,
    names_by_voice,
    names_of_document,
    names_settled,
    naming,
    new_folder,
    read_again,
    settled,
    stopped_after,
)
from tests.recordings import FEW_EXAMPLES, Talk, Way, introduced_talks, stood_in, talks
from tests.rereading import recaptioned
from tests.service import App, stand
from tests.subscribing import answered, feed_address, subscribed, subscription_path

# The judgments of K1, K5 and B2 on a library that was kept before documents told who speaks them
# and postings what an episode is about, and before names were awaited and given: what the service
# shows of it, and what it makes of its recordings, as it starts on it.

BLOCKS = "blocks"
SPEAKERS = "speakers"
SPEAKER = "speaker"
POSTING = "posting"
DESCRIPTION = "description"


def without_speakers(body: dict[str, Any]) -> None:
    del body[SPEAKERS]
    for block in body[BLOCKS]:
        del block[SPEAKER]


def without_description(body: dict[str, Any]) -> None:
    del body[POSTING][DESCRIPTION]


# The tables that a library kept before does not have, and how a row of each other that it keeps
# otherwise is made into one kept before.
ADDED = ("awaited_names", "given_name")
BEFORE: dict[str, Callable[[dict[str, Any]], None]] = {
    "document": without_speakers,
    "posting": without_description,
}


def as_kept_before(folder: Path) -> None:
    # Makes a library that no service has open into one kept before.
    with closing(sqlite3.connect(folder / LIBRARY_FILE)) as connection, connection:
        for table, made_before in BEFORE.items():
            rows = connection.execute(f"SELECT rowid, body FROM {table}").fetchall()
            for row, kept in rows:
                body = json.loads(kept)
                made_before(body)
                connection.execute(
                    f"UPDATE {table} SET body = ? WHERE rowid = ?", (json.dumps(body), row)
                )
        for table in ADDED:
            connection.execute(f"DROP TABLE {table}")


@given(talk=talks(1, 5), way=st.sampled_from(Way))
@FEW_EXAMPLES
def test_a_document_kept_before_documents_told_who_speaks_is_answered_without_speakers(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    talk: Talk,
    way: Way,
) -> None:
    """K1: a recording's document of a library kept before is answered as one that was read without
    the speaker engine is, without speakers."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    with stopped_after(start_app(folder=folder)) as app:
        published = recordings.publish(app, talk, way)
        recordings.change(published, talk, has_engine=False)
        read = imported(app, published)
        before = document_view(app, read.item)
    as_kept_before(tmp_path / folder)
    with stopped_after(start_app(folder=folder)) as again:
        shown = document_view(again, read.item)
    assert shown == before, (
        "K1: a document kept before documents told who speaks is not answered without speakers: "
        f"{shown['speakers']}"
    )


@given(talk=talks(2, 5), way=st.sampled_from(Way))
@FEW_EXAMPLES
def test_a_recording_kept_before_documents_told_who_speaks_is_read_again_with_its_speakers(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    talk: Talk,
    way: Way,
) -> None:
    """K1: a recording of two to five speakers of a library kept before is read again, and answered
    with its speakers numbered in the order they first speak."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    with stopped_after(start_app(folder=folder)) as app:
        app.model.reset(answering({}))
        published = recordings.publish(app, talk, way)
        recordings.change(published, talk, has_engine=False)
        item = imported(app, published).item
    as_kept_before(tmp_path / folder)
    recordings.change(published, talk)
    with stopped_after(start_app(folder=folder)) as again:
        answered(again.client.post(f"/api/items/{item}/reading"), "reading a recording again")
        ended = again.settled(item)
        names = document_view(again, item)[SPEAKERS]["names"]
    assert (stand(ended), names) == ("read/settled", talk.numbered()), (
        "K1: a recording kept before documents told who speaks them is not read again with its "
        f"speakers numbered: {ended['reading']} {names}"
    )


@given(talk=talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_names_given_in_a_library_kept_before_go_on(
    start_app: Callable[..., App],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    talk: Talk,
    data: Any,
) -> None:
    """K5: names given some or all of two to five speakers of a recording of a library kept before,
    once it was read again with its speakers, go to the same speakers of the document it is read
    into next, with other captions."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    given_to = data.draw(names_by_voice(talk, given_names))
    with stopped_after(start_app(folder=folder)) as app:
        app.model.reset(answering({}))
        published = recordings.publish(app, talk)
        recordings.change(published, talk, has_engine=False)
        item = imported(app, published).item
    as_kept_before(tmp_path / folder)
    recordings.change(published, talk)
    with stopped_after(start_app(folder=folder)) as again:
        give(again, read_again(again, item), talk, given_to)
        anew = data.draw(recaptioned(talk))
        recordings.change(published, anew)
        names = names_of_document(again, read_again(again, item))
    assert names == known_by(anew, given_to), (
        f"K5: names given in a library kept before do not go on: {names}"
    )


@given(introduced=introduced_talks(2, 5))
@FEW_EXAMPLES
def test_an_episode_listed_before_descriptions_were_kept_is_told_of_by_its_titles(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    introduced: tuple[Talk, dict[str, str]],
) -> None:
    """B2: of an episode that a subscription of a library kept before lists, read at the reader's
    word, the model asked to name the speakers is given the posting's title, the feed's and no
    description, and the speakers are named."""
    recordings, folder = stood_in(monkeypatch), new_folder()
    talk, names = introduced
    with stopped_after(start_app(poller=feeds.poller, folder=folder)) as app:
        published = recordings.publish(app, talk, Way.FILE)
        episode = Posting(
            key=published.title, title="An episode", address=published.address, published=None
        )
        address = feed_address(published.title)
        feeds.serve(address, Feed(title="A show", site=None, postings=[episode]))
        subscription = subscribed(app, address, admit=0)
    as_kept_before(tmp_path / folder)
    app.model.reset(lambda asked: naming(names))
    with stopped_after(start_app(poller=feeds.poller, folder=folder)) as again:
        posting = answered(
            again.client.post(f"{subscription_path(subscription['id'])}/postings/1/reading"),
            "reading a posting at the reader's word",
        )
        found = names_settled(again, settled(again, posting["admission"]["item"]["id"]))
        told = [
            (material[TITLE], material[CHANNEL], material[DESCRIPTION])
            for material in materials_given(again)
        ]
    assert (found, told) == (names, [("An episode", "A show", "")]), (
        "B2: an episode listed before descriptions were kept is not told of by its posting's title "
        f"and its feed's, or its speakers are not named: {told} {found}"
    )
