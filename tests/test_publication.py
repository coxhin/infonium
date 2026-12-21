from datetime import UTC, date, datetime, timedelta
from threading import Event

import pytest
import sqlalchemy
from lxml import html

from infonium import api, webpage
from infonium.library import LOCAL_OWNER, publication_table
from infonium.publication import page_publication
from infonium.publication_backfill import backfill_publications
from infonium.subscriptions.feed import read_feed
from infonium.subscriptions.page_feed import PageRule, extract_page
from infonium.subscriptions.subscription import posting_table
from tests.feed_standin import FeedStandin
from tests.service import App, as_owner, new_owner
from tests.subscribing import (
    admissions_ended,
    every_posting,
    page_posting,
    poll_by_hand,
    polled,
    served_feed,
    subscribed,
    subscription_path,
)

URL = "https://example.org/2024/03/15/story"
PUBLISHED = b'<meta property="article:published_time" content="2020-03-01T23:45:00-08:00">'
UPDATED = b'<meta property="article:modified_time" content="2026-04-23T11:00:00Z">'


@pytest.mark.parametrize(
    "source",
    [
        '<meta name="citation_publication_date" content="2020/03/01">',
        '<time itemprop="datePublished" datetime="2020-03-01T01:00:00+08:00"></time>',
        '<script type="application/ld+json">{"@graph": ['
        '{"@type":"BlogPosting","datePublished":"2020-03-01","dateModified":"2022-01-20",'
        '"comment":{"datePublished":"2020-03-03"}}]}</script>',
        '<header><div class="post-meta"><span>March 1, 2020</span></div><h1>Story</h1></header>',
        "<h1>Story</h1><p>发表于 2020年3月1日</p>",
        "<div><span>News</span> 1 Mar 2020</div><h1>Story</h1>",
        '<h1>Story</h1><time datetime="2020-03-01">Sunday</time>',
    ],
)
def test_an_article_states_its_day_in_metadata_or_beside_its_title(source: str) -> None:
    assert page_publication(html.fromstring(source)) == date(2020, 3, 1)


@pytest.mark.parametrize(
    "source",
    [
        '<h1>Story</h1><div>Updated <time datetime="2024-02-10"></time></div>',
        '<h1>Story</h1><time itemprop="dateModified" datetime="2024-02-10"></time>',
        "<div><span>Updated</span> 1 Mar 2020</div><h1>Story</h1>",
        '<h1>Story</h1><div class="article-body"><p>A launch on '
        '<time datetime="2024-02-10">Saturday</time>.</p></div>',
        '<h1>Story</h1><section id="comments"><time itemprop="datePublished" '
        'datetime="2024-02-10"></time></section>',
        '<h1>Story</h1><div class="event-date">1 March 2024</div>',
        '<h1>Story</h1><footer><meta itemprop="datePublished" content="2025-03-01"></footer>',
        "<h1>Story</h1><p>2024-02-31</p>",
        "<h1>Story</h1><p>03/04/2024</p>",
        "<h1>Story</h1><p>2024-04</p>",
        "<h1>Story</h1><p>2024-W04</p>",
        '<h1>Story</h1><p>The launch was on <time datetime="2024-01-02">Tuesday</time>.</p>',
        "<h1>Story</h1><p>The race ended on 2024-01-02</p><footer>2024-05-31</footer>",
        '<script type="application/ld+json">'
        '{"@type":"Article","dateModified":"2025-01-01"}</script>',
        '<script type="application/ld+json">[</script>',
        '<meta itemprop="datePublished" content="2020-03-01">'
        '<meta property="article:published_time" content="2025-03-01">',
    ],
)
def test_uncertain_article_dates_stay_empty(source: str) -> None:
    assert page_publication(html.fromstring(source)) is None


@pytest.mark.parametrize(
    "source",
    [
        b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="https://example.org/a"/>'
        b"<updated>2024-02-10T00:00:00Z</updated></entry></feed>",
        b'<rss version="2.0"><channel><item><link>https://example.org/a</link>'
        b"<pubDate>unknown</pubDate><lastBuildDate>2024-02-10T00:00:00Z</lastBuildDate>"
        b"</item></channel></rss>",
        b'{"version":"https://jsonfeed.org/version/1.1","items":[{"url":"https://example.org/a",'
        b'"date_modified":"2024-02-10T00:00:00Z"}]}',
    ],
)
def test_a_feed_update_alone_is_not_a_publication(source: bytes) -> None:
    (posting,) = read_feed(source, "", URL).postings
    assert posting.published is None


def test_cards_skip_updates_and_ambiguous_or_partial_dates() -> None:
    source = """
        <article><a href="/a">A</a><time class="updated" datetime="2026-01-01"></time>
          <time datetime="2020-02-29"></time></article>
        <article><a href="/b">B</a><span class="date">5 July 2020</span></article>
        <article><a href="/c">C</a><span>更新于</span><time>2025-01-01</time></article>
        <article><a href="/d">D</a><time>2024-05</time></article>
        <article><a href="/e">E</a><time>2024-01-01</time><time>2023-01-01</time></article>
    """
    feed = extract_page(URL, source, PageRule(item="article")).feed
    assert feed
    assert [p.published for p in feed.postings] == [
        date(2020, 2, 29),
        date(2020, 7, 5),
        None,
        None,
        None,
    ]


def test_only_reading_a_page_can_supply_the_missing_day(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    app = subscribing_app
    published = page_posting(app, "dated")
    changed = page_posting(app, "changed")
    app.site.pages["dated"] = app.site.pages["dated"].replace(
        b"</head>", PUBLISHED + UPDATED + b"</head>"
    )
    app.site.pages["changed"] = app.site.pages["changed"].replace(b"</head>", UPDATED + b"</head>")
    assert webpage.page_text(app.site.pages["changed"], URL).published is None
    address = served_feed(feeds, "dates", [published, changed])
    sid = subscribed(app, address, admit=0)["id"]
    assert [p["published"] for p in every_posting(app, sid)] == [None, None]
    for number in (2, 1):
        assert app.client.post(f"{subscription_path(sid)}/postings/{number}/reading").is_success
    read = admissions_ended(app, sid)
    assert [p["published"] for p in read] == ["2020-03-01", None]
    unseen = app.client.get(f"{subscription_path(sid)}/unseen?dates=true")
    assert unseen.json() == {p["admission"]["item"]["id"]: p["published"] for p in read}
    # Another feed can reference the same item and supply its own precise time.
    exact = datetime(2020, 3, 1, 15, tzinfo=UTC)
    timed = published.model_copy(update={"published": exact})
    other = subscribed(app, served_feed(feeds, "with-time", [timed]), admit=0)
    assert datetime.fromisoformat(every_posting(app, other["id"])[0]["published"]) == exact
    with as_owner(new_owner()):
        separate = subscribed(app, address, admit=0)
        assert all(p["published"] is None for p in every_posting(app, separate["id"]))
    # A library kept before extraction can recover dates from its files alone.
    with app.store.write_transaction(LOCAL_OWNER) as transaction:
        transaction.connection.execute(sqlalchemy.delete(publication_table))
    app.site.pages.clear()
    assert all(p["published"] is None for p in every_posting(app, sid))
    for _ in range(2):
        backfill_publications(app.store, Event())
        assert every_posting(app, sid) == read


def test_a_legacy_update_is_hidden_until_reconfirmed_by_the_same_posting(
    subscribing_app: App, feeds: FeedStandin
) -> None:
    app = subscribing_app
    ambiguous = page_posting(app, "legacy", published=datetime(2025, 3, 1, tzinfo=UTC))
    address = served_feed(feeds, "old", [ambiguous])
    sid = subscribed(app, address, admit=0)["id"]
    with app.store.write_transaction(LOCAL_OWNER) as transaction:
        transaction.connection.execute(
            sqlalchemy.update(posting_table)
            .where(posting_table.c.subscription_id == sid)
            .values(format=1)
        )
    (original,) = every_posting(app, sid)
    assert original["published"] is None
    for url, expected in [(URL, None), (ambiguous.address, "2020-03-01")]:
        fresh = ambiguous.model_copy(
            update={"address": url, "title": "Other title", "published": date(2020, 3, 1)}
        )
        served_feed(feeds, "old", [fresh])
        at = feeds.clock.advance(timedelta(seconds=1))
        poll_by_hand(app, sid)
        assert polled(app, sid, at)["poll"]["found"] == 0
        assert every_posting(app, sid) == [{**original, "published": expected}]
    assert not api.poller().faults
