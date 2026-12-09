from urllib.parse import urldefrag, urljoin

from hypothesis import given
from hypothesis import strategies as st
from lxml import etree, html

from infonium import htmlpage

# The marks beside headings (htmlpage.drop_heading_marks) are found in one reading of the page,
# where an XPath found them before in time that grew with the square of a page of links side by
# side. The XPath's form is kept here as it was, and both forms must drop the same links of the
# same pages: pages written for the places a mark may stand, pages drawn from those pieces at
# random, and pages shaped as those a review found the XPath slow on, made small.
PAGE = "https://pages.test/p"
IS_HEADING = " or ".join(f"self::{tag}" for tag in htmlpage.HEADING_LEVELS)
HEADING_LINKS = etree.XPath(
    f"//a[ancestor::*[{IS_HEADING}] or preceding-sibling::*[1][{IS_HEADING}]"
    f" or following-sibling::*[1][{IS_HEADING}]]"
)


def dropped_as_before(page: html.HtmlElement, url: str) -> None:
    # drop_heading_marks as it was before it read the page once.
    for link in HEADING_LINKS(page):
        address, place_name = urldefrag(urljoin(url, link.get("href", "")))
        within_page = bool(place_name) and address == urldefrag(url).url
        place = page.get_element_by_id(place_name, None) if within_page else None
        around = {link, *link.iterancestors(), link.getprevious(), link.getnext()}
        own_place = within_page and (place is None or place in around)
        bare = not htmlpage.has_words(link) and link.find(".//img") is None
        if own_place and bare:
            link.drop_tree()


def dropped_both_ways(written: str) -> tuple[bytes, bytes]:
    before = html.document_fromstring(written)
    now = html.document_fromstring(written)
    dropped_as_before(before, PAGE)
    htmlpage.drop_heading_marks(now, PAGE)
    return html.tostring(before), html.tostring(now)


WRITTEN = [
    # A mark inside the heading it leads to, before it and after it, and one beside it.
    "<h2 id='a'>Title <a href='#a'>#</a></h2><p>Text</p>",
    "<h2 id='a'><a href='#a'>¶</a> Title</h2>",
    "<h2 id='a'>Title</h2><a href='#a'>#</a><p>Text</p>",
    "<a href='#a'>#</a><h2 id='a'>Title</h2>",
    # A comment or a processing instruction between the mark and its heading.
    "<h2 id='a'>Title</h2><!-- a mark --><a href='#a'>#</a>",
    "<a href='#b'></a><!-- one --><!-- two --><h3 id='b'>Title</h3>",
    "<h2 id='a'>Title</h2><?pi here?><a href='#a'>#</a>",
    # A footnote mark, a link with words, one with a picture, one to another page.
    "<h2 id='a'>Title<a href='#note-1'>1</a></h2><p id='note-1'>A note</p>",
    "<h2 id='a'>Title <a href='#a'>Title</a></h2>",
    "<h2 id='a'>Title <a href='#a'><img src='x.png'></a></h2>",
    "<h2 id='a'>Title <a href='https://other.test/p#a'>#</a></h2>",
    "<h2 id='a'>Title <a href='/p#a'>#</a></h2>",
    # Ids named twice, ids inside a mark that is dropped, and a mark named nowhere.
    "<h2 id='a'>One <a href='#a'>#</a></h2><h2 id='a'>Two <a href='#a'>#</a></h2>",
    "<h2>One <a href='#c'><span id='c'></span></a></h2><h2 id='c'>Two <a href='#c'>#</a></h2>",
    "<h2>Title <a href='#nowhere'>§</a></h2>",
    # Marks nested in other elements of a heading, and links side by side.
    "<div><h1><span><a href='#t' id='t'>#</a></span>Title</h1></div>",
    "<p><a href='/a'>a</a> <a href='/b'>b</a></p>"
    "<h2 id='x'>X</h2><a href='#x'>#</a><a href='#x'>#</a>",
]
PIECES = st.sampled_from(
    [
        "<h2 id='a'>Heading</h2>",
        "<h3>Heading</h3>",
        "<p id='b'>Words</p>",
        "<a href='#a'>#</a>",
        "<a href='#b'>¶</a>",
        "<a href='#c'></a>",
        "<a href='#a'>words</a>",
        "<a href='https://pages.test/p#b'>#</a>",
        "<a href='https://other.test/p#a'>#</a>",
        "<a href='#a'><img src='x.png'></a>",
        "<span id='c'>c</span>",
        "<!-- a comment -->",
        "tail words ",
    ]
)
NESTED = st.recursive(
    st.lists(PIECES, max_size=6).map("".join),
    lambda inner: st.tuples(
        st.sampled_from(["div", "h2", "p", "section", "a"]), st.lists(inner, max_size=3)
    ).map(lambda made: f"<{made[0]}>{''.join(made[1])}</{made[0]}>"),
    max_leaves=12,
)


def test_written_pages_lose_the_same_marks_as_before() -> None:
    for written in WRITTEN:
        before, now = dropped_both_ways(f"<html><body>{written}</body></html>")
        assert now == before, f"marks dropped otherwise than before from {written}: {now!r}"


@given(st.lists(NESTED, min_size=1, max_size=6))
def test_pages_drawn_from_pieces_lose_the_same_marks_as_before(parts: list[str]) -> None:
    written = f"<html><body>{''.join(parts)}</body></html>"
    before, now = dropped_both_ways(written)
    assert now == before, f"marks dropped otherwise than before from {written}: {now!r}"


def test_pages_shaped_as_the_slow_ones_lose_the_same_marks_as_before() -> None:
    shapes = {
        "links side by side": "<a href='/x'>link</a> " * 400,
        "a mark beside each heading": "<h2 id='h{n}'>H</h2><a href='#h{n}'>#</a>",
        "tables": "<table><tr><td>cell</td><td><a href='#t'>t</a></td></tr></table>" * 100,
        "spans": "<article><p>" + "<span>w</span>" * 800 + "</p></article>",
    }
    for name, shape in shapes.items():
        body = "".join(shape.format(n=n) for n in range(300)) if "{n}" in shape else shape
        before, now = dropped_both_ways(f"<html><body>{body}</body></html>")
        assert now == before, f"marks dropped otherwise than before from a page of {name}"
