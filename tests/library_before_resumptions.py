import shutil
from datetime import timedelta
from pathlib import Path

from pydantic import BaseModel

from infonium.library import LIBRARY_FILE, LOCAL_OWNER
from infonium.subscriptions.feed import UnreadableFeed
from tests.feed_standin import FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER, WRITE_AHEAD_LOG
from tests.library_before_folders import OwnerAnswers, answered_owner
from tests.service import App, as_owner
from tests.subscribing import (
    admissions_ended,
    answered,
    missing_posting,
    page_posting,
    poll_by_hand,
    polled,
    rested,
    served_feed,
    subscribed,
    subscription_path,
)

# A library that the service of commit 87940dc kept, the last before a paused subscription kept
# the way it resumes with, for the judgments that open it in tests/test_resumptions.py. Its
# folder holds the library's file alone, and in answers.json what that service answered each
# owner of their items and subscriptions. The snapshots are left out: no judgment of it asks for
# a source. The local owner has a subscription that reads its feed, one of the two items it read
# seen; one that only lists; one paused while it read; one paused while it listed; and one paused
# after its last poll failed. Another owner has a subscription to the first one's feed, paused
# while it read, and one that reads. The folder was made by running this file alone,
# `uv run pytest tests/library_before_resumptions.py`, at that commit: it is not collected
# otherwise, for its name is not that of a test module.
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "library_before_resumptions"
KEPT_FILE = FIXTURE / LIBRARY_FILE
ANSWERS = FIXTURE / "answers.json"
# The owner beside the local one, by a name the judgments ask as.
OTHER_OWNER = "f40a72fa1d8d480882e0fd22d7a26081"
STEP = timedelta(seconds=1)
UNREADABLE = "the feed is not XML any more"


class AnswersBeforeResumptions(BaseModel):
    owners: dict[str, OwnerAnswers]


def follows(app: App, subscription_id: str, way: str) -> None:
    answered(
        app.client.put(f"{subscription_path(subscription_id)}/follows", json={"follows": way}),
        f"setting a subscription to {way}",
    )


def test_make_the_library_kept_before_resumptions(
    subscribing_app: App, feeds: FeedStandin, tmp_path: Path
) -> None:
    app = subscribing_app
    reads = served_feed(
        feeds, "resume-reads", [page_posting(app, f"resume-reads-{number}") for number in range(3)]
    )
    feeds.clock.advance(STEP)
    reading = subscribed(app, reads, admit=2)
    admitted = [
        posting["admission"]["item"]["id"]
        for posting in admissions_ended(app, reading["id"])
        if posting["admission"]["kind"] == "admitted"
    ]
    assert len(admitted) == 2, "the two newest postings of the feed were not admitted"
    answered(app.client.put(f"/api/items/{admitted[0]}/seen"), "seeing an item")
    feeds.clock.advance(STEP)
    listing = subscribed(
        app,
        served_feed(
            feeds,
            "resume-lists",
            [missing_posting("resume-lists-0"), page_posting(app, "resume-lists-1")],
        ),
        admit=1,
    )
    admissions_ended(app, listing["id"])
    follows(app, listing["id"], "lists")
    feeds.clock.advance(STEP)
    paused_reading = subscribed(
        app,
        served_feed(feeds, "resume-paused-reads", [page_posting(app, "resume-paused-reads-0")]),
        admit=1,
    )
    admissions_ended(app, paused_reading["id"])
    follows(app, paused_reading["id"], "paused")
    feeds.clock.advance(STEP)
    paused_listing = subscribed(
        app,
        served_feed(feeds, "resume-paused-lists", [missing_posting("resume-paused-lists-0")]),
        admit=0,
    )
    follows(app, paused_listing["id"], "lists")
    follows(app, paused_listing["id"], "paused")
    feeds.clock.advance(STEP)
    failing_feed = served_feed(feeds, "resume-failing", [missing_posting("resume-failing-0")])
    failing = subscribed(app, failing_feed, admit=0)
    feeds.plan_polls(failing_feed, UnreadableFeed(UNREADABLE))
    at = feeds.clock.advance(STEP)
    poll_by_hand(app, failing["id"])
    assert polled(app, failing["id"], at)["poll"]["kind"] == "failed", "the poll did not fail"
    follows(app, failing["id"], "paused")
    with as_owner(OTHER_OWNER):
        theirs = subscribed(app, reads, admit=1)
        admissions_ended(app, theirs["id"])
        follows(app, theirs["id"], "paused")
        their_reading = subscribed(
            app,
            served_feed(feeds, "resume-their-reads", [page_posting(app, "resume-their-reads-0")]),
            admit=1,
        )
        admissions_ended(app, their_reading["id"])
        rested(app, feeds)
    rested(app, feeds)
    owners: dict[str, OwnerAnswers] = {}
    for owner in (LOCAL_OWNER, OTHER_OWNER):
        with as_owner(owner):
            owners[owner] = answered_owner(app)
    assert [
        sorted(view["follows"] for view in owners[owner].subscriptions) for owner in owners
    ] == [
        ["lists", "paused", "paused", "paused", "reads"],
        ["paused", "reads"],
    ], "the owners do not hold the subscriptions made for them"
    app.stop()
    app.store.close()
    data = tmp_path / DATA_FOLDER
    assert not (data / WRITE_AHEAD_LOG).exists(), "the library's log was left beside its file"
    FIXTURE.mkdir(parents=True)
    shutil.copyfile(data / LIBRARY_FILE, KEPT_FILE)
    ANSWERS.write_text(
        AnswersBeforeResumptions(owners=owners).model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
