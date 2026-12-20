from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from xml.etree import ElementTree

import pytest

from infonium import api
from infonium.library import LOCAL_OWNER
from infonium.subscriptions import pageview, program
from infonium.subscriptions.feed import Feed, UnreadableFeed
from infonium.subscriptions.page_feed import (
    PagePreview,
    PageRule,
    extract_page,
    legacy_page,
    static_page,
)
from infonium.subscriptions.page_links import page_link
from infonium.subscriptions.subscription import SubscriptionDraft, Subscriptions, Way
from tests.feed_sites import FeedSites, answered, kind_of, moved
from tests.feed_standin import FeedStandin
from tests.service import App, new_owner
from tests.subscribing import (
    admissions_ended,
    every_posting,
    page_posting,
    poll_by_hand,
    polled,
    subscribed,
)

BLOG = "https://site.test/blog/"
ROUTE = (
    "rsshub://rsshub/transform/html/https:%2F%2Fsite.test%2Fblog%2F/"
    "item=article.post-row&itemTitle=h2.post-row-title&itemLink=a.post-row-link"
    "&itemDesc=p.post-row-summary"
)
RULE = PageRule(
    item="article.post-row",
    title="h2.post-row-title",
    link="a.post-row-link",
    summary="p.post-row-summary",
)


def article(target: str, title: str) -> str:
    return f"""
    <article class="post-row">
    <a href="/author">Author</a>
    <a class="post-row-link" href="{target}"><h2 class="post-row-title">{title}</h2></a>
    <time datetime="2026-10-12">Today</time>
    <p class="post-row-summary">A <em>short</em> summary<script>bad()</script></p>
    </article>"""


def test_page_list_and_custom_rule_agree_after_redirect(feed_sites: FeedSites) -> None:
    html = (
        "<title>研究</title><base href='../papers/'>"
        "<nav><a href='/a'>About</a><a href='/b'>Contact</a></nav><main>"
        + article("a#fragment", "第一篇")
        + article("b", "第二篇")
        + article("a", "Repeated")
        + article("http://127.0.0.1/", "Local")
        + "</main>"
    )
    feed_sites.serve(BLOG, moved("https://cdn.test/posts/"))
    feed_sites.serve("https://cdn.test/posts/", answered(html.encode(), kind_of("text/html")))
    site, source = static_page(BLOG)
    automatic = extract_page(site, source)
    assert automatic.rule is not None and automatic.groups
    manual = extract_page(site, source, RULE.model_copy(update={"date": "time"}))
    assert manual.feed == automatic.feed
    feed = manual.feed
    assert feed is not None and feed.title == "研究"
    one, two = feed.postings
    assert one.address == "https://cdn.test/papers/a"
    assert one.title == "第一篇" and two.title == "第二篇"
    assert one.published == datetime(2026, 10, 12, tzinfo=UTC)
    assert one.description == "A short summary"


@pytest.mark.parametrize(
    "link",
    [
        "javascript:alert(1)",
        "#top",
        "//localhost/path",
        "http://2130706433",
        "http://[::1]/",
        "https://user:password@example.com/",
        "http://10.0.0.1",
    ],
)
def test_page_filters_non_article_links(link: str) -> None:
    assert page_link(link, BLOG) is None


@pytest.mark.parametrize("invalid", ["a:not(b)", "a, b", "x[href]", "x > ", "x " * 9, ""])
def test_unsupported_selectors_are_not_run_or_migrated(invalid: str) -> None:
    with pytest.raises(UnreadableFeed):
        extract_page(BLOG, article("/a", "A"), PageRule(item=invalid))
    assert legacy_page(ROUTE.replace("article.post-row", invalid)) is None


def test_explicit_rule_is_never_replaced_by_a_guess() -> None:
    html = article("/one", "One") + article("/two", "Two")
    with pytest.raises(UnreadableFeed, match="changed"):
        extract_page(BLOG, html, PageRule(item="article", title="h4"))
    assert extract_page(BLOG, "<h1>Single page</h1>").feed is None


def test_dynamic_snapshot_is_extracted_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pageview, "dynamic_page", lambda address, browser, given_up: (BLOG, article("new", "New"))
    )
    preview = program.preview_page(
        BLOG, PageRule(item="article", dynamic=True), browser=Path("chrome")
    )
    assert preview.feed is not None and preview.feed.postings[0].address == BLOG + "new"
    stopped = Event()
    stopped.set()
    with pytest.raises(UnreadableFeed, match="cancelled"):
        program.preview_page(BLOG, given_up=stopped)


def test_old_route_keeps_history_and_can_change_rules(
    start_app: Callable[..., App], feeds: FeedStandin, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = start_app(poller=feeds.poller)
    old = page_posting(app, "kept")
    feeds.serve(ROUTE, Feed(title="Old", site=BLOG, postings=[old]))
    subscription_id = subscribed(app, ROUTE, 1)["id"]
    (admitted,) = admissions_ended(app, subscription_id)
    item_id = admitted["admission"]["item"]["id"]
    assert app.client.put(f"/api/items/{item_id}/seen").status_code == 200
    (seen,) = every_posting(app, subscription_id)
    html = article("/new", "New") + article(old.address, "Renamed")

    def preview(address: str, rule: PageRule, **options: object) -> PagePreview:
        assert address == BLOG
        return extract_page(address, html, rule, preview=False)

    monkeypatch.setattr(program, "preview_page", preview)
    poller = api.poller()
    poller.choose_way(LOCAL_OWNER, subscription_id, Way.LISTS)
    at = feeds.clock.advance(timedelta(seconds=1))
    poll_by_hand(app, subscription_id)
    assert polled(app, subscription_id, at)["poll"]["found"] == 1
    new, kept = every_posting(app, subscription_id)
    assert kept == seen
    with app.store.read_transaction(new_owner()) as transaction:
        assert Subscriptions(transaction).page_at(BLOG) is None
    same = poller.subscribe(LOCAL_OWNER, SubscriptionDraft(address=BLOG, page=RULE))
    assert same.subscription.id == subscription_id and same.subscription.page == RULE
    with pytest.raises(UnreadableFeed):
        poller.change_page(LOCAL_OWNER, subscription_id, PageRule(item=".gone"))
    html = "<div><a href='/new'>Changed</a></div>"
    changed = poller.change_page(LOCAL_OWNER, subscription_id, PageRule(item="div"))
    assert changed.postings == 2
    assert every_posting(app, subscription_id) == [new, kept]
    root = ElementTree.fromstring(app.client.get("/api/subscriptions/opml").content)
    (entry,) = root.findall("./body/outline")
    assert entry.get("xmlUrl") == BLOG
    assert PageRule.model_validate_json(entry.attrib["infoniumPage"]) == PageRule(item="div")
    assert not poller.import_feed(LOCAL_OWNER, ROUTE, None)


@pytest.mark.parametrize("page_first", [True, False])
def test_page_import_and_native_feed_at_the_same_address_remain_distinct(
    start_app: Callable[..., App],
    feeds: FeedStandin,
    monkeypatch: pytest.MonkeyPatch,
    page_first: bool,
) -> None:
    app = start_app(poller=feeds.poller)
    feeds.serve(BLOG, Feed(title="RSS", site=BLOG, postings=[]))
    poller = api.poller()
    calls: list[str] = []

    def preview(address: str, rule: PageRule, **options: object) -> PagePreview:
        calls.append(address)
        return extract_page(address, article("one", "One"), rule, preview=False)

    monkeypatch.setattr(program, "preview_page", preview)
    for address in [ROUTE, BLOG] if page_first else [BLOG, ROUTE]:
        assert poller.import_feed(LOCAL_OWNER, address, None)
        assert not poller.import_feed(LOCAL_OWNER, address, None)
    assert not poller.import_feed(LOCAL_OWNER, BLOG, None, RULE)
    assert calls == [BLOG]
    with app.store.read_transaction(LOCAL_OWNER) as transaction:
        subscriptions = Subscriptions(transaction)
        assert len(subscriptions.every_counted()) == 2
        page = subscriptions.page_at(BLOG)
        assert page is not None and page.page == RULE
