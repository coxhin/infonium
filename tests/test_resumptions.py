import json
import shutil
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx2
from hypothesis import given
from hypothesis import strategies as st

from infonium.library import LIBRARY_FILE, LOCAL_OWNER
from infonium.subscriptions.fetcher import Unchanged
from infonium.subscriptions.subscription import (
    RESUMPTION_FORMAT,
    Follows,
    Way,
    resumption_table,
    subscription_table,
)
from tests.before_marks import entry_before_marks, posting_before_marks
from tests.feed_standin import INTERVAL, FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER
from tests.library_before_folders import OwnerAnswers, answered_owner
from tests.library_before_resumptions import (
    ANSWERS,
    KEPT_FILE,
    OTHER_OWNER,
    AnswersBeforeResumptions,
)
from tests.notebook import NOWHERE_ITEM, refusal
from tests.service import App, as_owner, new_owner
from tests.subscribing import (
    answered,
    listed,
    missing_posting,
    served_feed,
    subscribed,
    subscription_path,
    viewed,
    waited_for,
    watched,
)
from tests.test_notes import EXAMPLES
from tests.test_pins import defined_tables, kept_tables
from tests.test_subscriptions_kept import library_file, rows_of

# The judgments of S-M1 of the mends of the subscriptions space through the service's endpoints:
# a paused subscription keeps the way it resumes with apart from its pause, for its owner alone,
# and a library kept before, by the service of commit 87940dc, opens with every subscription as
# it was.
#
# R1: pausing a subscription keeps the way it had, and resuming it takes that way up again; while
#     it is paused its view says the way it resumes with, and none while it is not; and its own
#     row in the library's file says that it is paused, as the service of 87940dc reads it, or
#     the way it follows.
# R2: a way chosen while a subscription is paused leaves it paused, and so unpolled, and is the
#     way it resumes with; chosen while it is not paused, the subscription follows its feed so.
# R3: a subscription paused before ways were kept resumes listing what is new, and says so while
#     it is paused.
# R4: another owner can neither see nor change a subscription's pause or the way it resumes with.
# R5: a subscription removed takes the way kept for it with it.
# R6: the library that 87940dc kept opens with every subscription as it was, answers as it did
#     apart from the way a paused subscription resumes with, keeps every table and row it held,
#     and gains the table of the ways kept, empty.
OWNERS = (LOCAL_OWNER, OTHER_OWNER)
RESUMES = "resumes"
PAUSE, WAY, FOLLOWS = "paused", "way", "follows"
# What the page presses, and what the operation it had before still sets.
PRESSES = st.one_of(
    st.tuples(st.just(PAUSE), st.booleans()),
    st.tuples(st.just(WAY), st.sampled_from(Way)),
    st.tuples(st.just(FOLLOWS), st.sampled_from(Follows)),
)


def pressed(app: App, subscription: str, press: str, value: object) -> httpx2.Response:
    return app.client.put(f"{subscription_path(subscription)}/{press}", json={press: value})


def press_answered(app: App, subscription: str, press: str, value: object) -> dict[str, Any]:
    view: dict[str, Any] = answered(
        pressed(app, subscription, press, value), f"setting {press} to {value}"
    )
    return view


def standing(view: dict[str, Any]) -> tuple[str, str | None]:
    return view["follows"], view[RESUMES]


def stood(paused: bool, way: Way) -> tuple[str, str | None]:
    # How a subscription that is paused or not, and follows or resumes with the way given, is
    # told.
    return (Follows.PAUSED, way) if paused else (way, None)


def kept_ways(file: Path) -> list[tuple[Any, ...]]:
    return rows_of(file, [resumption_table.name])[resumption_table.name]


def kept_follows(file: Path, subscription: str) -> list[str]:
    # How the subscription's own row in the library's file says it follows its feed, which is
    # all that a service before the ways were kept reads of it: paused, or the way it follows.
    columns = subscription_table.columns.keys()
    return [
        json.loads(row[columns.index("body")])["follows"]
        for row in rows_of(file, [subscription_table.name])[subscription_table.name]
        if row[columns.index("id")] == subscription
    ]


def quiet_feed(feeds: FeedStandin, name: str) -> str:
    # A feed of one posting whose reading fails at once, so that a poll of it reads nothing.
    return served_feed(feeds, name, [missing_posting(f"{name}-0")])


@given(presses=st.lists(PRESSES, min_size=1, max_size=8))
@EXAMPLES
def test_a_subscription_resumes_with_the_way_it_had_or_the_way_chosen_while_it_was_paused(
    subscribing_app: App, feeds: FeedStandin, tmp_path: Path, presses: list[tuple[str, Any]]
) -> None:
    """R1, R2: after each press, of the pause, of the way or of how it follows its feed, the
    subscription answers, lists and reads as paused or not, following its feed, or resuming, in
    the way it had when it was paused or the way chosen since; the library's file keeps a way
    for it while it is paused, and none while it is not; and the subscription's own row says
    that it is paused, or the way it follows, as a service before the ways were kept reads it."""
    app = subscribing_app
    owner = new_owner()
    file = library_file(tmp_path)
    with as_owner(owner):
        made = subscribed(app, quiet_feed(feeds, f"resumes-{owner}"), admit=0)
        subscription = made["id"]
        paused, way = False, Way.READS
        assert standing(made) == stood(paused, way), "R1: a new subscription is paused"
        for press, value in presses:
            view = press_answered(app, subscription, press, value)
            match press, value:
                case "paused", bool(pause):
                    paused = pause
                case "way", chosen:
                    way = Way(chosen)
                case "follows", Follows.PAUSED:
                    paused = True
                case "follows", chosen:
                    paused, way = False, Way(chosen)
            expected = stood(paused, way)
            assert standing(view) == expected, (
                f"R1, R2: after {press} {value} the subscription stands as {standing(view)}, "
                f"not {expected}"
            )
            assert standing(viewed(app, subscription)) == expected, (
                "R1, R2: the subscription read does not stand as the press answered it"
            )
            [entry] = listed(app)
            assert standing(entry) == expected, (
                "R1, R2: the subscription listed does not stand as the press answered it"
            )
            rows = [row for row in kept_ways(file) if row[0] == subscription]
            assert rows == ([(subscription, owner, way, RESUMPTION_FORMAT)] if paused else []), (
                f"R1, R2: the library's file keeps {rows} for a subscription that stands as "
                f"{expected}"
            )
            follows, read = kept_follows(file, subscription), [Follows.PAUSED if paused else way]
            assert follows == read, (
                f"R1: the subscription's own row says it follows its feed as {follows}, where a "
                f"service before the ways were kept must read {read}"
            )


def test_a_way_chosen_while_paused_leaves_the_subscription_paused_and_unpolled(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    """R2: a subscription paused while it read, given the way that lists and then the way that
    reads and the way that lists again while it is paused, stays paused: no poll is due, and none
    is made past its time; resumed, it lists what is new, and its next poll is due at once."""
    app = subscribing_app
    feed = quiet_feed(feeds, "paused-ways")
    made = subscribed(app, feed, admit=0)
    subscription = made["id"]
    assert standing(press_answered(app, subscription, PAUSE, True)) == stood(True, Way.READS), (
        "R1: a subscription paused while it read does not resume reading"
    )
    for chosen in (Way.LISTS, Way.READS, Way.LISTS):
        assert standing(press_answered(app, subscription, WAY, chosen)) == stood(True, chosen), (
            "R2: a way chosen while paused did not leave it paused, resuming with that way"
        )
    feeds.clock.advance(INTERVAL * 3)
    watched(feeds)
    assert feeds.polls_of(feed) == 0, "R2: a subscription given a way while paused was polled"
    assert standing(viewed(app, subscription)) == stood(True, Way.LISTS), (
        "R2: a subscription given a way while paused does not stay paused"
    )
    assert standing(press_answered(app, subscription, PAUSE, False)) == stood(False, Way.LISTS), (
        "R2: a subscription did not resume with the way chosen while it was paused"
    )
    waited_for(
        lambda: feeds.polls_of(feed),
        lambda polls: polls == 1,
        "the poll of a subscription resumed, due at once",
    )


def test_another_owner_can_neither_see_nor_change_a_subscriptions_pause_or_way(
    subscribing_app: App, feeds: FeedStandin, tmp_path: Path
) -> None:
    """R4: another owner's pausing, resuming, choosing a way for and setting how a subscription
    of the owner's follows its feed are each refused as of a subscription that is not there; their
    own subscription to the same feed pauses with its own way; and the owner's subscription stands
    as its owner left it, unpolled, its way kept as it was."""
    app = subscribing_app
    feed = quiet_feed(feeds, "owned-pause")
    mine = subscribed(app, feed, admit=0)["id"]
    press_answered(app, mine, WAY, Way.LISTS)
    view = press_answered(app, mine, PAUSE, True)
    file = library_file(tmp_path)
    held = kept_ways(file)
    asks = [(PAUSE, True), (PAUSE, False), (WAY, Way.READS), (WAY, Way.LISTS)]
    asks += [(FOLLOWS, follows) for follows in Follows]
    with as_owner(new_owner()):
        assert listed(app) == [], "R4: another owner is shown the owner's subscription"
        for press, value in asks:
            of_mine = refusal(pressed(app, mine, press, value), mine)
            of_none = refusal(pressed(app, NOWHERE_ITEM, press, value), NOWHERE_ITEM)
            assert of_mine[0] == HTTPStatus.NOT_FOUND, (
                f"R4: another owner's {press} {value} of the owner's subscription was not refused"
            )
            assert of_mine == of_none, (
                f"R4: another owner's {press} {value} of the owner's subscription is told apart "
                f"from one that is not there: {of_mine} against {of_none}"
            )
        theirs = subscribed(app, feed, admit=0)["id"]
        assert standing(press_answered(app, theirs, PAUSE, True)) == stood(True, Way.READS), (
            "R1, R4: another owner's subscription to the same feed does not resume with its own way"
        )
    watched(feeds)
    assert viewed(app, mine) == view, "R4: another owner's asking changed the owner's subscription"
    assert [row for row in kept_ways(file) if row[0] != theirs] == held, (
        "R4: another owner's asking changed the way the owner's subscription resumes with"
    )
    assert feeds.polls_of(feed) == 0, "R4: another owner's asking resumed or polled a subscription"


def test_a_subscription_removed_takes_the_way_kept_for_it_with_it(
    subscribing_app: App, feeds: FeedStandin, tmp_path: Path
) -> None:
    """R5: of two paused subscriptions, the one removed is named nowhere in the library's file,
    and pausing, resuming or choosing a way for it are refused as of one that is not there; the
    other keeps the way it resumes with."""
    app = subscribing_app
    gone = subscribed(app, quiet_feed(feeds, "removed-paused"), admit=0)["id"]
    kept = subscribed(app, quiet_feed(feeds, "kept-paused"), admit=0)["id"]
    for subscription in (gone, kept):
        press_answered(app, subscription, PAUSE, True)
    press_answered(app, gone, WAY, Way.LISTS)
    file = library_file(tmp_path)
    tables = kept_tables(file)
    naming = [
        table
        for table, rows in rows_of(file, tables).items()
        if any(gone in repr(row) for row in rows)
    ]
    assert resumption_table.name in naming, f"the way kept is not in the file: {naming}"
    assert app.client.delete(subscription_path(gone)).status_code == HTTPStatus.NO_CONTENT, (
        "a paused subscription was not removed"
    )
    for press, value in [(PAUSE, True), (PAUSE, False), (WAY, Way.READS)]:
        assert refusal(pressed(app, gone, press, value), gone) == refusal(
            pressed(app, NOWHERE_ITEM, press, value), NOWHERE_ITEM
        ), f"R5: {press} {value} of a removed subscription is told apart from one never there"
    naming = [
        table
        for table, rows in rows_of(file, tables).items()
        if any(gone in repr(row) for row in rows)
    ]
    assert naming == [], f"R5: the library's file still names a removed subscription in {naming}"
    assert [row[:3] for row in kept_ways(file)] == [(kept, LOCAL_OWNER, Way.READS)], (
        "R5: removing a paused subscription changed the way another resumes with"
    )


# R3, R6: a library kept before ways were kept.


def opened_before_resumptions(
    start_app: Callable[..., App], feeds: FeedStandin, tmp_path: Path
) -> tuple[App, AnswersBeforeResumptions]:
    # The service started on a copy of the library kept before ways were kept, polling with the
    # clock it was kept by, so that no poll is due; and what the service of 87940dc answered
    # about it.
    answers = AnswersBeforeResumptions.model_validate_json(ANSWERS.read_text(encoding="utf-8"))
    data = tmp_path / DATA_FOLDER
    data.mkdir()
    shutil.copyfile(KEPT_FILE, data / LIBRARY_FILE)
    return start_app(poller=feeds.poller), answers


def view_before(view: dict[str, Any]) -> dict[str, Any]:
    # A subscription's view as it was answered before ways were kept: a paused one resumes
    # listing what is new, and one that is not paused resumes with nothing.
    expected = Way.LISTS if view["follows"] == Follows.PAUSED else None
    assert view[RESUMES] == expected, (
        f"R3, R6: a subscription of a library kept before ways were kept that follows its feed as "
        f"{view['follows']} resumes with {view[RESUMES]}, not {expected}"
    )
    return {field: value for field, value in view.items() if field != RESUMES}


def answered_as_before(now: OwnerAnswers) -> OwnerAnswers:
    return now.model_copy(
        update={
            "items": [entry_before_marks(entry) for entry in now.items],
            "entries": {item: entry_before_marks(entry) for item, entry in now.entries.items()},
            "subscriptions": [view_before(view) for view in now.subscriptions],
            "views": {subscription: view_before(view) for subscription, view in now.views.items()},
            "postings": {
                subscription: [posting_before_marks(posting) for posting in postings]
                for subscription, postings in now.postings.items()
            },
        }
    )


def answered_owners(app: App) -> dict[str, OwnerAnswers]:
    answers: dict[str, OwnerAnswers] = {}
    for owner in OWNERS:
        with as_owner(owner):
            answers[owner] = answered_owner(app)
    return answers


def test_a_library_kept_before_ways_were_kept_answers_as_it_did_its_paused_ones_resuming_listing(
    start_app: Callable[..., App], feeds: FeedStandin, tmp_path: Path
) -> None:
    """R3, R6: the library that 87940dc kept answers both owners their items, each item, the
    media types of their documents, their subscriptions, each subscription and their postings as
    it did, every subscription following its feed as it did, each paused one saying it resumes
    listing what is new."""
    app, answers = opened_before_resumptions(start_app, feeds, tmp_path)
    assert set(answers.owners) == set(OWNERS), "the library kept is not of the owners judged"
    for owner, now in answered_owners(app).items():
        before = answers.owners[owner]
        assert Follows.PAUSED in [view["follows"] for view in before.subscriptions], (
            f"the library kept holds no paused subscription of {owner}"
        )
        as_before = answered_as_before(now)
        for part in OwnerAnswers.model_fields:
            assert getattr(as_before, part) == getattr(before, part), (
                f"R6: the {part} of a library kept before ways were kept are not answered as they "
                "were, apart from the way a paused subscription resumes with"
            )


def test_a_subscription_paused_before_ways_were_kept_resumes_listing_what_is_new(
    start_app: Callable[..., App], feeds: FeedStandin, tmp_path: Path
) -> None:
    """R1, R3: each paused subscription of the library that 87940dc kept, whether it read or
    listed what was new before it was paused, or its last poll failed, resumes listing what is
    new; paused again, it resumes with that way, and with the way chosen while it is paused."""
    app, answers = opened_before_resumptions(start_app, feeds, tmp_path)
    for owner, before in answers.owners.items():
        paused = [view for view in before.subscriptions if view["follows"] == Follows.PAUSED]
        # Each poll that resuming makes due finds the feed as it was.
        for view in paused:
            feeds.plan_polls(view["feed"], Unchanged(), Unchanged())
        with as_owner(owner):
            for subscription in (view["id"] for view in paused):
                assert standing(press_answered(app, subscription, PAUSE, False)) == stood(
                    False, Way.LISTS
                ), "R3: a subscription paused before ways were kept does not resume listing"
                assert standing(press_answered(app, subscription, PAUSE, True)) == stood(
                    True, Way.LISTS
                ), "R1, R3: a subscription resumed listing, paused again, resumes otherwise"
                press_answered(app, subscription, WAY, Way.READS)
                assert standing(press_answered(app, subscription, PAUSE, False)) == stood(
                    False, Way.READS
                ), "R2, R3: a subscription does not resume with the way chosen while paused"


def test_a_library_kept_before_ways_were_kept_keeps_its_tables_and_rows_opened_twice(
    start_app: Callable[..., App], feeds: FeedStandin, tmp_path: Path
) -> None:
    """R6: once the service has opened the library that 87940dc kept and answered both owners,
    every table it held is defined as it was and holds the rows it held, the index's aside, and
    the one table added holds no way; opening it again leaves its tables and rows as they were
    and answers as the first opening did."""
    file = library_file(tmp_path)
    file.parent.mkdir()
    shutil.copyfile(KEPT_FILE, file)
    tables = defined_tables(file)
    compared = kept_tables(file)
    held = rows_of(file, compared)
    assert len(held[subscription_table.name]) == 7, "the library kept holds not its subscriptions"
    app = start_app(poller=feeds.poller)
    first = answered_owners(app)
    app.stop()
    app.store.close()
    once = defined_tables(file)
    assert resumption_table.name in set(once) - set(tables), (
        "R6: opening a library kept before ways were kept did not add the table of ways"
    )
    assert {table: once[table] for table in tables} == tables, (
        "R6: opening a library kept before ways were kept changed how one of its tables is defined"
    )
    rows = rows_of(file, kept_tables(file))
    assert {table: rows[table] for table in compared} == held, (
        "R6: opening a library kept before ways were kept changed the rows of one of its tables"
    )
    assert rows[resumption_table.name] == [], "R6: a library kept before ways were kept has a way"
    again = start_app(poller=feeds.poller)
    second = answered_owners(again)
    again.stop()
    again.store.close()
    assert defined_tables(file) == once, "R6: opening the library again changed its tables"
    assert rows_of(file, kept_tables(file)) == rows, "R6: opening the library again changed rows"
    assert second == first, "R6: the library opened again does not answer as it did once"
