import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium import media
from infonium.egress import Refusal
from infonium.subscriptions.feed import Feed, Posting
from tests.feed_standin import FeedStandin
from tests.naming import (
    CHANNEL,
    DESCRIPTION,
    MOST_TOLD,
    TITLE,
    imported,
    materials_given,
    names_settled,
    naming,
    settled,
    stopped_after,
)
from tests.recordings import (
    FEW_EXAMPLES,
    MEDIA_PAGE,
    PROPERTY,
    SOUND_OPENING,
    WITNESS,
    Published,
    Talk,
    introduced_talks,
    stood_in,
)
from tests.service import App
from tests.subscribing import admissions_ended, feed_address, subscribed

# The judgments of B1: what a media page tells of its recording, as it reaches the model that names
# the recording's speakers.

# The fetch of a media page as the service makes it, before a test stands anything in for it.
FETCH_MEDIA = media.fetch_media
TOKEN = "0123456789a"
CAPTIONS_ADDRESS = "https://captions.test/track.json3"
MILLISECONDS = 1000
LONG_SECONDS = 100_000.0
REPLACEMENT = "\N{REPLACEMENT CHARACTER}"
# Halves of pairs of surrogates, the first of a pair and the second.
HALVES = ("\ud83d", "\udbff", "\ude00", "\udc00")
# yt-dlp's names of what a page tells of its recording beside its title: what the recording
# belongs to, in the order in which they are taken, and its description.
CHANNEL_FIELD = "channel"
SERIES_FIELD = "series"
UPLOADER_FIELD = "uploader"
BELONGS_TO = (CHANNEL_FIELD, SERIES_FIELD, UPLOADER_FIELD)
DESCRIPTION_FIELD = "description"
# What a posting that named a page tells of it, beside what the page tells.
POSTING_DESCRIPTION = "What the feed says of the video."

# Texts of any whole characters, some of them longer than what is told; texts in which halves of
# pairs stand, none beside another; and what a site may give that is no text.
letters = st.characters(categories=("L", "N", "S"), exclude_characters=REPLACEMENT)
whole_texts = st.builds(
    lambda first, rest, times: f"{first}{rest}" * times,
    letters,
    st.text(st.characters(exclude_categories=["Cs"], exclude_characters=REPLACEMENT), max_size=20),
    st.sampled_from((1, 1, 1, 80, 1500)),
)
halved_texts = st.lists(st.tuples(letters, st.sampled_from(HALVES)), min_size=1, max_size=5).map(
    lambda parts: "".join(letter + half for letter, half in parts)
)
no_texts = st.one_of(
    st.none(),
    st.integers(),
    st.floats(allow_nan=False),
    st.booleans(),
    st.lists(st.text(max_size=3), max_size=2),
    st.dictionaries(st.text(max_size=3), st.text(max_size=3), max_size=2),
)
any_texts = st.one_of(whole_texts, halved_texts, st.just(""), no_texts)


# The services of these judgments, with the connections to their libraries closed at the end: the
# judgments of feeds, which let no warning pass, run soon after.
@pytest.fixture
def app(start_app: Callable[..., App]) -> Iterator[App]:
    with stopped_after(start_app()) as service:
        yield service


@pytest.fixture
def subscribing_app(start_app: Callable[..., App], feeds: FeedStandin) -> Iterator[App]:
    with stopped_after(start_app(poller=feeds.poller)) as service:
        yield service


class Told(BaseModel):
    # What a site tells of a recording: its title and, by yt-dlp's names, what else it tells.
    title: str
    others: dict[str, Any]

    def channel(self) -> str:
        # The channel, else the series, else the uploader.
        named = [self.others.get(name) for name in BELONGS_TO]
        return next((text for text in named if isinstance(text, str) and text), "")

    def description(self) -> str:
        text = self.others.get(DESCRIPTION_FIELD)
        return text if isinstance(text, str) else ""

    def expected(self) -> list[str]:
        return [without_halves(text) for text in (self.title, self.channel(), self.description())]


def without_halves(text: str) -> str:
    # As much of a text as is told, but the halves of pairs in it and what may stand for them.
    return "".join(
        letter for letter in text[:MOST_TOLD] if letter not in HALVES and letter != REPLACEMENT
    )


told_pages = st.builds(
    Told,
    title=whole_texts | halved_texts,
    others=st.fixed_dictionaries(
        {}, optional=dict.fromkeys((*BELONGS_TO, DESCRIPTION_FIELD), any_texts)
    ),
)
# Pages as those, but each tells a description, a text with halves of pairs or without, or none.
described_pages = st.builds(
    lambda told, description: told.model_copy(
        update={"others": {**told.others, DESCRIPTION_FIELD: description}}
    ),
    told_pages,
    st.one_of(whole_texts, halved_texts, st.none()),
)


class StandinYtDlp:
    # yt-dlp as the fetch of a media page drives it: it finds at the address what the test has the
    # site tell of a recording, and gives the recording's captions and its sound.
    def __init__(self, told: Told, token: str, talk: Talk) -> None:
        self.found = {
            "id": token,
            "language": "en",
            "subtitles": {"en": [{"ext": "json3", "url": CAPTIONS_ADDRESS}]},
            "title": told.title,
            **told.others,
        }
        self.sound = SOUND_OPENING + token.encode()
        events = [
            {
                "tStartMs": round(said.moment * MILLISECONDS),
                "dDurationMs": round(said.duration * MILLISECONDS),
                "segs": [{"utf8": said.text}],
            }
            for said in talk.captions
        ]
        self.captions = json.dumps({"events": events}).encode()
        self.downloads = Path()

    def __call__(self, options: Mapping[str, Any]) -> "StandinYtDlp":
        self.downloads = Path(options["outtmpl"]).parent
        return self

    def __enter__(self) -> "StandinYtDlp":
        return self

    def __exit__(self, *raised: object) -> None:
        return None

    def extract_info(self, url: str, download: bool) -> dict[str, Any]:
        return dict(self.found)

    def process_ie_result(self, found: dict[str, Any], download: bool) -> dict[str, Any]:
        file = self.downloads / "download.m4a"
        file.write_bytes(self.sound)
        return {**found, "requested_downloads": [{"filepath": str(file)}]}

    @contextmanager
    def urlopen(self, url: str) -> Iterator[BytesIO]:
        yield BytesIO(self.captions)

    def refused(self) -> Refusal | None:
        return None


def page_fetched(told: Told) -> media.CompletedFetch:
    # What the fetch of a media page of which a site tells so much gives.
    with (
        TemporaryDirectory() as folder,
        patch.object(media, "HeldDownloader", StandinYtDlp(told, TOKEN, WITNESS)),
    ):
        return media.page_fetch(f"{MEDIA_PAGE}{TOKEN}", Path(folder))


def as_reported(fetch: media.CompletedFetch) -> media.CompletedFetch:
    # A fetch as the program that fetched it writes it and the service reads it.
    reported = media.FETCH_REPORT.validate_json(media.FETCH_REPORT.dump_json(fetch))
    assert isinstance(reported, media.CompletedFetch), (
        f"B1: a page that was fetched is reported as one that was not: {reported}"
    )
    return reported


def told_texts(fetch: media.CompletedFetch) -> list[str]:
    announcement = fetch.announcement
    return [announcement.title, announcement.channel, announcement.description]


# B1: what a media page tells.


@given(told=told_pages)
def test_a_media_page_tells_its_title_its_channel_else_series_else_uploader_and_description(
    told: Told,
) -> None:
    """B1: of a page with a title and, each or not, a channel, a series, an uploader and a
    description, which may be no text, be empty or hold halves of pairs of surrogates, the fetch
    gives the title, the first of those three that is a text and not empty, and the description
    where it is a text, each cut at 1,500 characters, but the halves."""
    texts = told_texts(page_fetched(told))
    assert [without_halves(text) for text in texts] == told.expected(), (
        "B1: a media page does not tell its title, its channel (else its series, else who uploaded "
        f"it) and its description: {texts}"
    )
    assert all(len(text) <= MOST_TOLD for text in texts), (
        "B1: more than 1,500 characters of a media page's title, channel or description are told"
    )


@given(
    told=told_pages,
    channel=st.fixed_dictionaries({}, optional={CHANNEL_FIELD: st.just("") | no_texts}),
    named=st.lists(whole_texts | halved_texts, min_size=2, max_size=2, unique_by=without_halves),
)
def test_a_media_page_that_names_no_channel_tells_its_series_before_its_uploader(
    told: Told, channel: dict[str, Any], named: list[str]
) -> None:
    """B1: of a page that names no channel, or an empty one or one that is no text, but a series
    and an uploader, two texts that differ in more than halves of pairs of surrogates, and anything
    else, the fetch gives the series as the channel, cut at 1,500 characters, but the halves."""
    series, uploader = named
    others = {name: text for name, text in told.others.items() if name != CHANNEL_FIELD}
    named_so = {**others, **channel, SERIES_FIELD: series, UPLOADER_FIELD: uploader}
    told_channel = page_fetched(told.model_copy(update={"others": named_so})).announcement.channel
    assert without_halves(told_channel) == without_halves(series), (
        "B1: a media page that names a series and an uploader, and no channel, is not told of with "
        f"its series as its channel: {told_channel!r}"
    )


@given(told=told_pages)
def test_the_report_of_a_media_page_is_written_as_json_and_read_as_it_was(told: Told) -> None:
    """B1: the report of a page fetched, whatever its title, channel, series, uploader and
    description are, texts with halves of pairs of surrogates or without, or no texts, is written
    as JSON and read as the same."""
    fetch = page_fetched(told)
    assert as_reported(fetch) == fetch, (
        "B1: the report of a media page is not read from JSON as it was written"
    )


def served(monkeypatch: pytest.MonkeyPatch, told: Told, talk: Talk, app: App) -> Published:
    # A media page at an address of its own, of which a site tells so much, read by the service
    # through yt-dlp as it is stood in for.
    recordings = stood_in(monkeypatch)
    published = recordings.publish(app, talk)
    token = published.address.removeprefix(MEDIA_PAGE)
    monkeypatch.setattr(media, "fetch_media", FETCH_MEDIA)
    monkeypatch.setattr(media, "HeldDownloader", StandinYtDlp(told, token, talk))
    monkeypatch.setattr(media, "audio_track", recordings.audio_track)
    monkeypatch.setattr(media, "audio_length", lambda audio: LONG_SECONDS)
    monkeypatch.setattr(
        media,
        "reported_fetch",
        lambda url, downloads: as_reported(media.page_fetch(url, downloads)),
    )
    return published


@given(told=told_pages, introduced=introduced_talks(2, 3))
@FEW_EXAMPLES
def test_what_a_media_page_tells_reaches_the_model_that_names_the_speakers(
    app: App, monkeypatch: pytest.MonkeyPatch, told: Told, introduced: tuple[Talk, dict[str, str]]
) -> None:
    """B1: of a page imported by its address, whatever it tells, the model asked to name the
    speakers is given the title, the channel, else the series, else the uploader, and the
    description, each cut at 1,500 characters, but halves of pairs of surrogates."""
    talk, names = introduced
    published = served(monkeypatch, told, talk, app)
    app.model.reset(lambda asked: naming(names))
    found = names_settled(app, imported(app, published))
    assert found == names, f"B1: the speakers of a page were not named by the model: {found}"
    told_to_model = [
        [without_halves(material[key]) for key in (TITLE, CHANNEL, DESCRIPTION)]
        for material in materials_given(app)
    ]
    assert told_to_model == [told.expected()], (
        "B1: the model that names a recording's speakers is not given what its page tells: "
        f"{told_to_model}"
    )


@given(told=told_pages, introduced=introduced_talks(2, 3))
@FEW_EXAMPLES
def test_the_description_of_a_media_page_that_a_subscription_brought_reaches_the_model(
    subscribing_app: App,
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    told: Told,
    introduced: tuple[Talk, dict[str, str]],
) -> None:
    """B1: of a media page that a posting of a subscription named, whatever it tells, the model
    asked to name the speakers is given the page's description, cut at 1,500 characters, but halves
    of pairs of surrogates."""
    app = subscribing_app
    talk, names = introduced
    published = served(monkeypatch, told, talk, app)
    posting = Posting(
        key=published.title, title="A video", address=published.address, published=None
    )
    address = feed_address(published.title)
    feeds.serve(address, Feed(title="A channel", site=None, postings=[posting]))
    app.model.reset(lambda asked: naming(names))
    [shown] = admissions_ended(app, subscribed(app, address, admit=1)["id"])
    names_settled(app, settled(app, shown["admission"]["item"]["id"]))
    descriptions = [without_halves(material[DESCRIPTION]) for material in materials_given(app)]
    assert descriptions == [without_halves(told.description())], (
        "B1: the model that names the speakers of a media page a subscription brought is not given "
        f"the page's description: {descriptions}"
    )


@given(told=described_pages, introduced=introduced_talks(2, 3))
@PROPERTY
def test_what_a_media_page_tells_of_itself_goes_before_what_the_subscription_tells_of_it(
    subscribing_app: App,
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    told: Told,
    introduced: tuple[Talk, dict[str, str]],
) -> None:
    """B2: of a media page that a posting of a subscription named and described, which tells a
    description or none and, each or not, a channel, a series and an uploader, the model asked to
    name the speakers is given the posting's title, the page's channel, else its series, else its
    uploader, else the feed's title, and the page's description, else the posting's, each cut at
    1,500 characters, but halves of pairs of surrogates."""
    app = subscribing_app
    talk, names = introduced
    published = served(monkeypatch, told, talk, app)
    posting = Posting(
        key=published.title,
        title="A video",
        address=published.address,
        published=None,
        description=POSTING_DESCRIPTION,
    )
    address = feed_address(published.title)
    feeds.serve(address, Feed(title="A channel", site=None, postings=[posting]))
    app.model.reset(lambda asked: naming(names))
    subscription = subscribed(app, address, admit=1)
    [shown] = admissions_ended(app, subscription["id"])
    names_settled(app, settled(app, shown["admission"]["item"]["id"]))
    told_to_model = [
        [without_halves(material[key]) for key in (TITLE, CHANNEL, DESCRIPTION)]
        for material in materials_given(app)
    ]
    expected = [
        shown["title"],
        without_halves(told.channel()) or subscription["title"],
        without_halves(told.description()) or POSTING_DESCRIPTION,
    ]
    assert told_to_model == [expected], (
        "B2: what a media page that a subscription brought tells of itself does not go before what "
        f"the subscription tells of it: {told_to_model} for {expected}"
    )
