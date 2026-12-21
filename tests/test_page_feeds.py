from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from threading import Event
from xml.etree import ElementTree

import pytest

from infonium import api
from infonium.library import LOCAL_OWNER, item_identity
from infonium.subscriptions import pageview, program
from infonium.subscriptions.feed import Feed, UnreadableFeed, read_feed
from infonium.subscriptions.fetcher import Validators
from infonium.subscriptions.page_feed import (
    PagePreview,
    PageRule,
    extract_page,
    legacy_page,
    static_page,
)
from infonium.subscriptions.page_links import page_link
from infonium.subscriptions.subscription import (
    Follows,
    PollSettled,
    Subscription,
    SubscriptionDraft,
    Subscriptions,
    Way,
)
from tests.feed_sites import FeedSites, answered, kind_of, moved
from tests.feed_standin import FeedStandin
from tests.service import App, new_owner
from tests.subscribing import (
    admissions_ended,
    every_posting,
    page_posting,
    poll_by_hand,
    polled,
    viewed,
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
    assert one.published == date(2026, 10, 12)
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


def keep_old_route(app: App, feeds: FeedStandin, feed: Feed, admit: int = 0) -> str:
    # Seed the bytes an older release stored. New subscriptions must never need
    # to ask RSSHub to convert a page for which we understand the rule.
    now = feeds.clock()
    sid = item_identity(LOCAL_OWNER, ROUTE)
    legacy = Subscription(
        id=sid,
        address=ROUTE,
        feed=ROUTE,
        title=feed.title,
        site=BLOG,
        added=now,
        follows=Follows.READS,
        poll=PollSettled(at=now, found=len(feed.postings), due=now + feeds.interval),
        validators=Validators(),
    ).model_copy(update={"address": ROUTE, "page": None})
    with app.store.write_transaction(LOCAL_OWNER) as transaction:
        subscriptions = Subscriptions(transaction)
        subscriptions.keep(legacy)
        subscriptions.list_feed(sid, feed, admit, now)
    return sid


def test_old_route_keeps_history_and_can_change_rules(
    start_app: Callable[..., App], feeds: FeedStandin, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = start_app(poller=feeds.poller)
    old = page_posting(app, "kept")
    subscription_id = keep_old_route(app, feeds, Feed(title="Old", site=BLOG, postings=[old]), 1)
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
    assert kept == {**seen, "published": "2026-10-12"}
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


def test_migrating_a_route_normalises_only_the_comparison(
    subscribing_app: App, feeds: FeedStandin, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = subscribing_app
    held = page_posting(app, "already")
    links = [held.address + "#body", BLOG + "第一篇", "https://SITE.test:443/blog/one"]
    links.extend([BLOG + "%e9%a6%96", BLOG + "次"])
    items = "".join(
        f'<item><title>Old</title><guid isPermaLink="false">key-{i}</guid>'
        f"<link>{link}</link></item>"
        for i, link in enumerate(links)
    )
    rss = f'<rss version="2.0"><channel><title>Old</title>{items}</channel></rss>'
    sid = keep_old_route(app, feeds, read_feed(rss.encode(), "application/rss+xml", BLOG), 1)
    first = admissions_ended(app, sid)[0]
    item_id = first["admission"]["item"]["id"]
    assert app.client.put(f"/api/items/{item_id}/seen").is_success
    before = every_posting(app, sid)
    links[-2:] = [BLOG + "首", BLOG + "%e6%ac%a1"]
    html = "".join(article(link, "Same") for link in links)
    monkeypatch.setattr(
        program, "preview_page", lambda site, rule, **kw: extract_page(site, html, rule)
    )
    for _ in range(2):
        at = feeds.clock.advance(timedelta(seconds=1))
        poll_by_hand(app, sid)
        assert polled(app, sid, at)["poll"]["found"] == 0
        assert every_posting(app, sid) == [{**p, "published": "2026-10-12"} for p in before]
        assert viewed(app, sid)["unseen"] == 0


@pytest.mark.parametrize(
    ("encoding", "meta", "mime"),
    [
        ("gbk", '<meta charset="gbk">', "text/html"),
        (
            "gbk",
            '<meta http-equiv="Content-Type" content="text/html; charset=gb2312">',
            "text/html",
        ),
        ("utf-8", '<meta charset="utf-8">', "text/html"),
        ("utf-8", '<meta charset="gbk">', "text/html; charset=utf-8"),
        ("utf-8-sig", '<meta charset="gbk">', "text/html"),
    ],
)
def test_page_character_set_preserves_article_addresses(
    feed_sites: FeedSites, encoding: str, meta: str, mime: str
) -> None:
    html = f"<!doctype html><html><head>{meta}<title>新闻</title></head><body>"
    html += article("第一篇", "山川") + article("two", "河流") + "</body></html>"
    feed_sites.serve(BLOG, answered(html.encode(encoding), kind_of(mime)))
    site, source = static_page(BLOG)
    found = extract_page(site, source).feed
    assert found and found.title == "新闻"
    assert found.postings[0].title == "山川"
    assert found.postings[0].address == BLOG + "%E7%AC%AC%E4%B8%80%E7%AF%87"


def test_page_text_is_safe_after_resolving_html_character_references() -> None:
    html = '<title>News&#1;desk</title><article><a href="one" aria-label="A&#2;B"></a></article>'
    result = extract_page(BLOG, html, PageRule(item="article"))
    assert result.feed and result.feed.title == "News desk"
    assert result.feed.postings[0].title == "A B"
