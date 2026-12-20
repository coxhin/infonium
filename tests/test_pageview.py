import time
from pathlib import Path
from threading import Event
from unittest.mock import patch

import psutil
import pytest

from infonium import browser, lineage
from infonium.document import UnreadableSource
from infonium.subscriptions import pageview
from infonium.subscriptions.discovery import PAGE_LIMIT_BYTES
from infonium.subscriptions.feed import UnreadableFeed
from infonium.subscriptions.page_feed import PageRule, extract_page
from tests.feed_server import ScriptedHandler, scripted_server, sent

SITE = "https://example.org/news"
BROWSER = Path("chrome")
PAGE = """
<base href="/posts/">
<nav><a href="home">Home</a><a href="next">Next</a></nav>
<section id="science">
  <h2>科学</h2>
  <article><header><h3><a href="1">红橙</a></h3></header><a href="1">更多</a></article>
  <article><h3><a href="2">黄绿</a></h3><p>青蓝紫</p></article>
</section>
<ul aria-label="Arts">
  <li><a href="3">Paintings</a></li>
  <li><a href="4">Sculpture</a></li>
  <li><a href="4#more">Duplicate</a></li>
</ul>
"""


def test_each_sample_previews_its_own_list() -> None:
    preview = extract_page(SITE, PAGE, dynamic=True)
    assert [g.label for g in preview.groups] == ["科学", "Arts"]
    assert preview.rule and preview.rule.dynamic
    for group in preview.groups:
        assert group.count == 2
        for sample in group.items:
            picked = extract_page(SITE, PAGE, PageRule(item=sample.selector, picked=True))
            assert picked.feed
            assert [(p.title, p.address) for p in picked.feed.postings] == [
                (item.title, item.address) for item in group.items
            ]
            assert sample.address.startswith("https://example.org/posts/")


def test_only_article_text_and_web_addresses_are_offered() -> None:
    html = """
    <div class="pagination"><a href="next">Next</a></div>
    <template><a href="fake">Invisible</a></template>
    <div aria-hidden="true"><a href="also-fake">Invisible</a></div>
    <a hidden href="fake">Invisible</a>
    <a href="http://127.1/private">Private</a>
    <a href="javascript:alert(1)">Run</a>
    <a href="data:text/html,hello">Data</a>
    <a href="a"><script>secret()</script>Hello</a>
    <a href="b" onclick="secret()">World</a>
    """
    (group,) = pageview.page_groups(html, SITE)
    assert [item.title for item in group.items] == ["Hello", "World"]
    assert "secret" not in group.model_dump_json()


def test_comments_leave_article_lists_and_title_text_intact() -> None:
    html = """
    <main><!--$-->
      <article><a href="/one"></a><h3>First<!-- --> story</h3></article>
      <!-- <article><a href="/draft">Draft</a></article> -->
      <article><a href="/two"></a><h3>Second story</h3></article>
    <!--/$--></main>
    """
    preview = extract_page(SITE, html)
    assert preview.rule and preview.feed
    assert [p.title for p in preview.feed.postings] == ["First story", "Second story"]
    for rule in (preview.rule, PageRule(item="article", title="h3", link="a")):
        assert extract_page(SITE, html, rule, preview=False).feed == preview.feed


def test_samples_are_bounded_and_keep_distinct_totals() -> None:
    html = "".join(f'<a href="{i}">{i}</a>' for i in range(100))
    (group,) = pageview.page_groups(html, SITE)
    assert group.count == 100
    assert len(group.items) == pageview.SAMPLE_LIMIT


@pytest.mark.parametrize("page", [PAGE.replace("article", "aside"), PAGE.replace("h3", "h4")])
def test_saved_rule_does_not_switch_lists_after_a_redesign(page: str) -> None:
    with pytest.raises(UnreadableFeed) as failure:
        extract_page(SITE, page, PageRule(item="#science > article", title="h3"), preview=False)
    assert failure.value.shared == pageview.PAGE_CHANGED


@pytest.mark.parametrize("problem", ["", "broken", "large", "local"])
def test_rendered_page_is_bounded_and_removed(problem: str) -> None:
    final = "http://localhost/" if problem == "local" else SITE + "/"
    folders: list[Path] = []

    def render(
        url: str, folder: Path, program: Path, given_up: Event | None
    ) -> browser.RenderedPage:
        assert (url, program) == (SITE, BROWSER)
        folders.append(folder)
        data = folder / "rendered"
        data.write_text(PAGE, encoding="utf-8-sig")
        if problem == "large":
            with data.open("ab") as stream:
                stream.truncate(PAGE_LIMIT_BYTES + 1)
        return browser.RenderedPage(
            file=data, address=final, broken_off_by_network=problem == "broken", broken_off=[False]
        )

    with patch.object(browser, "rendered_page", render):
        if problem:
            with pytest.raises(UnreadableFeed):
                pageview.dynamic_page(SITE, BROWSER)
        else:
            assert pageview.dynamic_page(SITE, BROWSER) == (final, PAGE)
    assert len(folders) == 1 and not folders[0].exists()


def test_browser_refusals_keep_machine_details_private() -> None:
    with patch.object(browser, "rendered_page", side_effect=UnreadableSource("path", "failed")):
        with pytest.raises(UnreadableFeed) as failure:
            pageview.dynamic_page(SITE, BROWSER)
        assert failure.value.shared == "failed"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_script_builds_articles_but_its_redirect_cannot_reach_this_machine(chrome: Path) -> None:
    with scripted_server(0) as server:
        port = str(server.server_port)
        address = f"http://listing.test:{port}/"
        renderer = (*browser.RENDERER[:-1], "tests.page_renderer", port)
        script = b"""
        <main></main><script>
          fetch('/redirect', {mode: 'no-cors'}).catch(() => {
            document.querySelector('main').innerHTML =
              '<article><a href="post">Rendered</a></article>' +
              '<article><a href="next">Second</a></article>';
          });
        </script>
        """
        server.scripts["/"] = sent(script, "text/html")
        server.scripts["/redirect"] = sent(
            b"", "text/plain", 302, (("Location", server.address("/private")),)
        )
        assert not pageview.page_groups(script.decode(), address)
        with patch.object(browser, "RENDERER", renderer):
            final, html = pageview.dynamic_page(address, chrome)
        assert "/redirect" in server.heard
        assert "/private" not in server.heard
        result = extract_page(final, html, dynamic=True)
        assert result.feed
        assert [p.title for p in result.feed.postings] == ["Rendered", "Second"]


def test_sections_using_the_same_card_classes_keep_distinct_rules() -> None:
    html = "".join(
        f'<section id="{topic}"><h2>{topic}</h2><div class="grid">'
        f'<div class="row first"><a href="/{topic}/1">First</a></div>'
        f'<div class="row last"><a href="/{topic}/2">Second</a></div>'
        "</div></section>"
        for topic in ("weather", "travel")
    )
    groups = pageview.page_groups(html, SITE)
    assert [g.label for g in groups] == ["weather", "travel"]
    for group in groups:
        rule = PageRule(item=group.items[0].selector, picked=True)
        preview = extract_page(SITE, html, rule)
        assert preview.feed
        assert [p.address for p in preview.feed.postings] == [item.address for item in group.items]


def test_cancelled_preview_does_not_start_a_browser() -> None:
    cancelled = Event()
    cancelled.set()
    with patch.object(browser, "reported_rendering") as render:
        with pytest.raises(UnreadableFeed, match="cancelled"):
            pageview.dynamic_page(SITE, BROWSER, cancelled)
        render.assert_not_called()


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_closing_a_preview_ends_the_browser_and_its_children(chrome: Path) -> None:
    cancelled = Event()
    finished = Event()
    processes: list[psutil.Process] = []
    stopped: list[float] = []

    def waiting(handler: ScriptedHandler) -> None:
        # Keep the document pending until the renderer is gone. Only a cancellation
        # can end the preview promptly.
        for process in psutil.Process().children():
            if "tests.page_renderer" in process.cmdline():
                processes.append(process)
                processes.extend(process.children(recursive=True))
        stopped.append(time.monotonic())
        cancelled.set()
        finished.wait(10)

    with scripted_server(0) as server:
        port = str(server.server_port)
        renderer = (*browser.RENDERER[:-1], "tests.page_renderer", port)
        server.scripts["/"] = waiting
        try:
            with (
                patch.object(browser, "RENDERER", renderer),
                pytest.raises(UnreadableFeed, match="cancelled"),
            ):
                pageview.dynamic_page(f"http://listing.test:{port}/", chrome, cancelled)
            assert time.monotonic() - stopped[0] < 5
            assert len(processes) > 1
            assert not any(lineage.is_alive(process) for process in processes)
        finally:
            finished.set()


def test_a_saved_list_excludes_pagination_and_consecutive_hidden_items() -> None:
    articles = """
    <ul><li hidden><a href="one">Hidden</a></li><li hidden><a href="two">Hidden</a></li>
    <li><a href="a">First</a></li><li><a href="b">Second</a></li></ul>
    """
    nav = """
    <ul style="color:red; display: none !important"><li><a href="never">Hidden</a></li></ul>
    <ul class="pagination"><li><a href="prev">Previous</a></li></ul>
    <ul role="navigation"><li><a href="next">Next</a></li></ul>
    """
    html = f"<main>{articles}{nav}</main>"
    auto = extract_page(SITE, html)
    assert auto.rule and auto.feed
    assert [item.title for item in auto.groups[0].items] == ["First", "Second"]
    for result in (auto, extract_page(SITE, html, auto.rule, preview=False)):
        assert result.feed and [item.title for item in result.feed.postings] == ["First", "Second"]
    with pytest.raises(UnreadableFeed, match="changed"):
        extract_page(SITE, f"<main>{nav}</main>", auto.rule, preview=False)
    manual = extract_page(SITE, html, PageRule(item="ul.pagination > li"))
    assert manual.feed and manual.feed.postings[0].title == "Previous"


def test_order_of_shared_css_classes_does_not_split_a_list() -> None:
    html = """
    <ul><li class="entry report"><a href="one">One</a></li>
    <li class="report entry"><a href="two">Two</a></li></ul>
    """
    result = extract_page(SITE, html)
    assert result.rule and result.feed and len(result.feed.postings) == 2
    assert len(result.groups) == 1 and result.groups[0].count == 2


def test_overlapping_list_samples_cover_the_actual_selector() -> None:
    html = """
    <main><article class="post"><a href="a">One</a></article>
    <article class="post"><a href="b">Two</a></article>
    <article><a href="c">Three</a></article></main>
    """
    preview = extract_page(SITE, html)
    assert sorted(group.count for group in preview.groups) == [2, 3]
    for group in preview.groups:
        rule = PageRule(item=group.items[0].selector, picked=True)
        picked = extract_page(SITE, html, rule, preview=False)
        assert picked.feed
        assert [item.address for item in group.items] == [p.address for p in picked.feed.postings]


def test_escaped_links_compare_by_byte_without_decoding_path_separators() -> None:
    html = """
    <ul><li><a href="/%e9%a6%96">First</a></li><li><a href="/首">Also first</a></li>
    <li><a href="/a%2fb">Escaped</a></li><li><a href="/a/b">Path</a></li></ul>
    """
    preview = extract_page(SITE, html)
    assert preview.feed and preview.groups[0].count == 3
    assert [p.title for p in preview.feed.postings] == ["First", "Escaped", "Path"]
    assert preview.feed.postings[0].address.endswith("/%e9%a6%96")
