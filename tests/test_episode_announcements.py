from collections.abc import Callable, Iterator
from datetime import timedelta
from http import HTTPStatus
from threading import Event
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from infonium.library import LOCAL_OWNER, item_identity
from infonium.subscriptions.feed import read_feed
from tests.feed_standin import FeedStandin
from tests.feed_writing import (
    BLANK_TEXTS,
    CUT_SHORT,
    OTHER_TYPES,
    RECORDING_TYPES,
    Enclosure,
    FeedForm,
    Marked,
    SaidFeed,
    SaidPosting,
    TextKind,
    absolute_addresses,
    addressed_postings,
    feed_addresses,
    forms,
    kind_of_titles,
    marked_texts,
    read_text,
    said_plainly,
    said_postings,
    written_feed,
)
from tests.naming import (
    CHANNEL,
    DESCRIPTION,
    MOST_TOLD,
    TITLE,
    answering,
    materials_given,
    names_settled,
    naming,
    settled,
    stopped_after,
)
from tests.recordings import FEW_EXAMPLES, Talk, Way, introduced_talks, stood_in, talks
from tests.service import App
from tests.subscribing import (
    admissions_ended,
    answered,
    every_posting,
    feed_address,
    page_address,
    poll_by_hand,
    polled,
    subscribed,
    subscription_path,
    viewed,
    waited_for,
)

# The judgments of B2: what a feed tells of an episode, as it is kept and as it reaches the model
# that names the episode's speakers.

# How many fewer characters than the most that is told a description cut between words may have.
CUT_ROOM = 100
STEP = timedelta(seconds=1)

other_enclosures = st.builds(
    Enclosure, address=absolute_addresses, kind=st.sampled_from(OTHER_TYPES)
)
texts_said = st.one_of(st.none(), st.sampled_from(BLANK_TEXTS), marked_texts(), marked_texts())


# The service of these judgments, with the connections to its library closed at the end: the
# judgments of feeds, which let no warning pass, run right after.
@pytest.fixture
def subscribing_app(start_app: Callable[..., App], feeds: FeedStandin) -> Iterator[App]:
    with stopped_after(start_app(poller=feeds.poller)) as service:
        yield service


@st.composite
def episodes(draw: st.DrawFn, addresses: st.SearchStrategy[str]) -> SaidPosting:
    # Postings that carry a recording at one of the addresses, with a summary and a content or
    # without, each with a text or blank.
    recording = Enclosure(address=draw(addresses), kind=draw(st.sampled_from(RECORDING_TYPES)))
    others = draw(st.lists(other_enclosures, max_size=2))
    return draw(said_postings()).model_copy(
        update={
            "summary": draw(texts_said),
            "content": draw(texts_said),
            "enclosures": draw(st.permutations([recording, *others])),
            "base": None,
        }
    )


episode_feeds = st.lists(episodes(absolute_addresses), min_size=1, max_size=3)
page_feeds = st.lists(
    st.builds(
        lambda posting, others: posting.model_copy(update={"enclosures": others}),
        said_postings(),
        st.lists(other_enclosures, max_size=2),
    ),
    min_size=1,
    max_size=3,
)


def feed_saying(title: Marked | None, postings: list[SaidPosting]) -> SaidFeed:
    # A feed of these postings, each with a page and a key of its own.
    return SaidFeed(
        title=title,
        site=None,
        base=None,
        postings=[addressed_postings(posting, number) for number, posting in enumerate(postings)],
    )


def description_said(posting: SaidPosting, form: FeedForm) -> str:
    # What a feed of a form says a posting is about, as text: its summary, else its content, where
    # they hold any.
    given = ((posting.summary, kind_of_titles(form)), (posting.content, TextKind.MARKUP))
    texts = [read_text(text, kind) for text, kind in given if text is not None]
    return next((text for text in texts if text), "")


def is_told(told: str, text: str) -> bool:
    # Whether what is told is the text, or, of one longer than is told, as much of its beginning.
    if len(text) <= MOST_TOLD:
        return told == text
    beginning = told.removesuffix(CUT_SHORT).rstrip()
    return MOST_TOLD - CUT_ROOM <= len(told) <= MOST_TOLD and text.startswith(beginning)


@given(postings=episode_feeds, form=forms, address=feed_addresses)
def test_a_posting_that_carries_a_recording_is_kept_with_its_description_as_text(
    postings: list[SaidPosting], form: FeedForm, address: str
) -> None:
    """B2: of a feed in any form whose postings carry recordings, among other enclosures, each
    posting has the text of the first of its summary and its content that holds any, without
    markup, cut at 1,500 characters, and none where neither does."""
    said = feed_saying(None, postings)
    kept = read_feed(written_feed(said, form), "", address).postings
    assert len(kept) == len(postings), "a posting that carries a recording was left out"
    untold = [
        (posting.description, description_said(saying, form))
        for posting, saying in zip(kept, said.postings, strict=True)
        if not is_told(posting.description, description_said(saying, form))
    ]
    assert not untold, (
        f"B2: postings of a {form} feed that carry recordings are not kept with their descriptions "
        f"as text without markup: {untold}"
    )


@given(postings=page_feeds, form=forms, address=feed_addresses)
def test_a_posting_read_at_a_page_is_kept_without_a_description(
    postings: list[SaidPosting], form: FeedForm, address: str
) -> None:
    """B2: of a feed in any form whose postings carry no recording, some of them other files, no
    posting has a description."""
    kept = read_feed(written_feed(feed_saying(None, postings), form), "", address).postings
    assert [posting.description for posting in kept] == [""] * len(postings), (
        f"B2: a posting of a {form} feed that is read at a page is kept with a description: {kept}"
    )


@given(data=st.data(), title=marked_texts(), form=forms, introduced=introduced_talks(2, 3))
@FEW_EXAMPLES
def test_what_a_feed_tells_of_an_episode_reaches_the_model_that_names_the_speakers(
    subscribing_app: App,
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    data: Any,
    title: Marked,
    form: FeedForm,
    introduced: tuple[Talk, dict[str, str]],
) -> None:
    """B2: of an episode that a subscription brought, the model asked to name the speakers is given
    the posting's title and the feed's, as the subscription's reader is shown them, and the
    posting's description as text without markup."""
    app, recordings = subscribing_app, stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk, Way.FILE)
    said = feed_saying(title, [data.draw(episodes(st.just(published.address)))])
    address = feed_address(published.title.replace(" ", "-"))
    feeds.serve(address, read_feed(written_feed(said, form), "", address))
    app.model.reset(lambda asked: naming(names))
    subscription = subscribed(app, address, admit=1)
    [posting] = admissions_ended(app, subscription["id"])
    read = settled(app, posting["admission"]["item"]["id"])
    assert names_settled(app, read) == names, (
        "B2: the speakers of an episode that a subscription brought were not named by the model"
    )
    [material] = materials_given(app)
    assert (material[TITLE], material[CHANNEL]) == (posting["title"], subscription["title"]), (
        "B2: the model that names an episode's speakers is not given its posting's title and its "
        f"feed's: {material[TITLE]!r} and {material[CHANNEL]!r}"
    )
    assert is_told(material[DESCRIPTION], description_said(said.postings[0], form)), (
        "B2: the model that names an episode's speakers is not given its posting's description as "
        f"text without markup: {material[DESCRIPTION]!r}"
    )


@given(data=st.data(), form=forms, first=talks(2, 3), second=talks(2, 3))
@FEW_EXAMPLES
def test_an_episode_is_told_of_as_its_feed_told_of_it_when_it_was_listed_first(
    subscribing_app: App,
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    data: Any,
    form: FeedForm,
    first: Talk,
    second: Talk,
) -> None:
    """B2: of two episodes that a subscription only lists, one from its start and one by a later
    poll, by when the feed tells otherwise of the one before, each read at the reader's word, the
    model asked to name the speakers is given the posting's title and the description as the feed
    gave them when it first listed the episode, and the feed's title as it is now."""
    app, recordings = subscribing_app, stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = [recordings.publish(app, talk, Way.FILE) for talk in (first, second)]
    earlier, later = [data.draw(episodes(st.just(each.address))) for each in published]
    otherwise = data.draw(episodes(st.just(published[0].address)))
    address = feed_address(published[0].title)
    for listed in ([earlier], [otherwise, later]):
        said = feed_saying(data.draw(marked_texts()), listed)
        feeds.serve(address, read_feed(written_feed(said, form), "", address))
        subscription = subscribed(app, address, admit=0)["id"]
        follows = f"{subscription_path(subscription)}/follows"
        answered(app.client.put(follows, json={"follows": "lists"}), "only listing what is new")
        at = feeds.clock.advance(STEP)
        poll_by_hand(app, subscription)
        polled(app, subscription, at)
    told = []
    for number in (1, 2):
        posting = answered(
            app.client.post(f"{subscription_path(subscription)}/postings/{number}/reading"),
            "reading a posting at the reader's word",
        )
        names_settled(app, settled(app, posting["admission"]["item"]["id"]))
        told.append(materials_given(app)[-1])
    shown = {posting["number"]: posting["title"] for posting in every_posting(app, subscription)}
    assert [(material[TITLE], material[CHANNEL]) for material in told] == [
        (shown[number], viewed(app, subscription)["title"]) for number in (1, 2)
    ], f"B2: an episode is not told of by its posting's title and its feed's: {told}"
    assert all(
        is_told(material[DESCRIPTION], description_said(said, form))
        for material, said in zip(told, (earlier, later), strict=True)
    ), (
        "B2: an episode is not told of by the description its feed gave when it first listed it: "
        f"{[material[DESCRIPTION] for material in told]}"
    )


@given(data=st.data(), form=forms, talk=talks(2, 3), count=st.integers(2, 4))
@FEW_EXAMPLES
def test_of_postings_at_one_address_the_one_that_brought_the_episode_is_told_of(
    subscribing_app: App,
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    data: Any,
    form: FeedForm,
    talk: Talk,
    count: int,
) -> None:
    """B2: of two to four postings of a feed that carry the recording at one address, under titles
    of their own, one of which is read at the reader's word, the model asked to name the speakers
    is given that one's title and description."""
    app, recordings = subscribing_app, stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk, Way.FILE)
    listed = [
        data.draw(episodes(st.just(published.address))).model_copy(
            update={"title": said_plainly(f"Episode {number}")}
        )
        for number in range(count)
    ]
    said = feed_saying(None, listed)
    address = feed_address(published.title)
    feeds.serve(address, read_feed(written_feed(said, form), "", address))
    subscription = subscribed(app, address, admit=0)["id"]
    chosen = data.draw(st.integers(0, count - 1))
    # The first a feed lists has the highest number.
    posting = answered(
        app.client.post(f"{subscription_path(subscription)}/postings/{count - chosen}/reading"),
        "reading a posting at the reader's word",
    )
    names_settled(app, settled(app, posting["admission"]["item"]["id"]))
    [material] = materials_given(app)
    description = description_said(said.postings[chosen], form)
    assert material[TITLE] == f"Episode {chosen}" and is_told(material[DESCRIPTION], description), (
        "B2: of postings at one address the one that brought the episode is not the one told of: "
        f"{material[TITLE]!r} and {material[DESCRIPTION]!r} for Episode {chosen}, {description!r}"
    )


@given(introduced=introduced_talks(2, 5), data=st.data())
@FEW_EXAMPLES
def test_a_subscription_removed_meanwhile_does_not_keep_its_episode_from_being_read(
    subscribing_app: App,
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    introduced: tuple[Talk, dict[str, str]],
    data: Any,
) -> None:
    """B2: an episode whose subscription its reader removes while it is being fetched is read, and
    its speakers are named."""
    app, recordings = subscribing_app, stood_in(monkeypatch)
    talk, names = introduced
    published = recordings.publish(app, talk, Way.FILE)
    token = published.address.removeprefix(page_address(""))
    app.site.held[token] = Event()
    said = feed_saying(None, [data.draw(episodes(st.just(published.address)))])
    address = feed_address(token)
    feeds.serve(address, read_feed(written_feed(said, FeedForm.RSS), "", address))
    app.model.reset(lambda asked: naming(names))
    subscription = subscribed(app, address, admit=1)
    waited_for(
        lambda: app.site.hits[f"/page/{token}"], lambda hits: hits >= 1, "fetching an episode"
    )
    removed = app.client.delete(subscription_path(subscription["id"]))
    app.site.held[token].set()
    assert removed.status_code == HTTPStatus.NO_CONTENT, (
        f"removing a subscription whose episode is being read was refused: {removed.text}"
    )
    read = settled(app, item_identity(LOCAL_OWNER, published.address))
    assert names_settled(app, read) == names, (
        "B2: the speakers of an episode whose subscription was removed meanwhile were not named"
    )
