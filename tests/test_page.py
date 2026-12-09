import base64
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
import tracemalloc
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from functools import cache
from html import escape, unescape
from html.parser import HTMLParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import chain, count
from pathlib import Path
from threading import Thread
from typing import ClassVar, NamedTuple
from urllib.parse import urljoin, urlsplit

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st
from lxml import html
from playwright.sync_api import Browser, Frame, Page, Route, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from pydantic import BaseModel

from infonium import api, framedpage
from infonium.accounts.session import SESSION_COOKIE
from infonium.anchor import comparable
from infonium.blockholders import PAGE_ATTRIBUTE
from infonium.document import BLOCKS, Block, Figure, Heading, Table
from infonium.framedpage import framed_page, without_markup
from infonium.htmlpage import IS_HIDDEN_BY_STYLE
from infonium.library import LOCAL_OWNER, Link, Subscribed
from infonium.pagepass import issued_pass, pass_key
from tests import service
from tests.built_app import built_into
from tests.pdf_engine_standin import PDF_DATA
from tests.service import FILLER, LEDGER, REVISED, SITE, App, stand

# The page of a web article as infonium serves it beside its document: the page made inert,
# in its own layout, with the elements that hold each block's text marked. The pages are made
# up here, read through the service, and the served page is read with a parser.
SERVED_HOST = "testserver"
PAGE_PATH = "/api/items/{item_id}/page"
# The origin of the app that shows the page, as the reader names it in asking for the page's
# blocks, and the pass the page's address carries names it.
APP_ORIGIN = f"http://{SERVED_HOST}"
BLOCKS_PATH = f"/api/items/{{item_id}}/page/blocks?origin={APP_ORIGIN}"
QUICK_POLL_SECONDS = 0.005
# The examples a property runs: each is a page read through the service, about a tenth of a
# second.
EXAMPLES = settings(max_examples=20, suppress_health_check=[HealthCheck.function_scoped_fixture])
VOCABULARY = (
    "river", "sleeper", "ledger", "harbour", "window", "morning", "letter", "valley", "station",
    "carriage", "timetable", "platform", "border", "evening", "journey", "summer", "café",
    "Ångström", "naïve", "R&D", "a<b", "日本語の", "árbol", "“quoted”", "well—known",
)  # fmt: skip
# Words that no block of a made-up page holds, for the parts a test looks for by their words.
FORGED_WORDS = ("quorvex", "zindlap", "mertusk", "plovane", "brastic", "olquin")
# What holds code for the browser and what the page shows struck out: neither is a block's
# text, as the extractor reads it.
UNREAD = frozenset({"script", "style", "noscript", "template", "del", "s", "strike"})
LINE_BREAK_TAG = "br"
LINE_BREAK = "\n"
INLINE_TAGS = frozenset(
    {
        "a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "dfn", "em", "font", "i", "kbd",
        "mark", "q", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var",
        "infonium-run",
    }
)  # fmt: skip
TABLE_CELL_TAGS = ("td", "th", "caption")
FIXTURES = Path(__file__).resolve().parent / "fixtures"
WEB = Path(__file__).resolve().parents[1] / "web"
HEADING_TAGS = frozenset({f"h{level}" for level in range(1, 7)})
# What a reader would lose if the content of a placed element were replaced: pictures,
# controls, formulas, image maps and stylesheets.
KEPT_APART = frozenset(
    {
        "img", "picture", "svg", "video", "audio", "canvas", "iframe", "object", "embed",
        "input", "button", "select", "textarea", "math", "map", "area", "style", "link",
    }
)  # fmt: skip
SCRIPTING_TAGS = frozenset({"script"})
FRAME_TAGS = frozenset({"iframe", "frame", "frameset", "object", "embed", "applet", "portal"})
FRAME_ADDRESSES = ("src", "srcdoc", "data", "code", "archive")
SVG_ANIMATIONS = frozenset(
    {"animate", "set", "animatemotion", "animatetransform", "animatecolor", "discard"}
)
CANDIDATE_LISTS = frozenset({"srcset", "imagesrcset"})
SCRIPT_SCHEMES = "javascript:"
# What a page does as soon as it is shown, where scripts may run: it takes the focus, and plays.
BEGUN_BY_ITSELF = ("autofocus", "autoplay")
# What a browser drops from an address before it reads its scheme.
ADDRESS_NOISE = re.compile(r"[\t\n\r]")
ADDRESS_EDGE = "".join(map(chr, range(0x21)))
INFONIUM_PREFIX = "infonium-"
INFONIUM_DATA_PREFIX = "data-infonium-"
DIALOG = "dialog"
# What navigates when a reader activates it, by the attributes that give its address, and
# the one target that opens a browsing context of its own.
NAVIGATING_TAGS = ("a", "area")
LINK_ADDRESSES = ("href", "xlink:href")
NEW_CONTEXT = "_blank"
DOCTYPE = re.compile(r"^\s*(<!doctype[^>]*>)", re.IGNORECASE)
# A style or a stylesheet link of a made-up page is labelled with where the page has it: in
# its head, at the end of its body, or among the words of a block.
STYLE_PLACE = re.compile(r"\bstyle[ -](head|body|inline)\b")
STYLE_LABEL = re.compile(r"style-\d+-(?:head|body|inline)")


class ServedPage(BaseModel):
    # What the service answers for an item's page: the page itself, and where its blocks stand
    # in it; and the attribute by which the page's root names its item, which the agent reads.
    item_id: str
    markup: str
    page_attribute: str
    block_attribute: str
    cell_attribute: str
    placed: list[int]
    blocks: list[Block]

    def root(self) -> html.HtmlElement:
        return html.document_fromstring(self.markup)

    @property
    def forms(self) -> tuple[str]:
        # What every reader's browser may be given of the page, one form since every browser
        # runs infonium's agent in it, without that agent, which the policy allows by its hash.
        return (without_agent(self.markup),)

    @property
    def address(self) -> str:
        return f"http://{SERVED_HOST}{PAGE_PATH.format(item_id=self.item_id)}"


def without_agent(page_html: str) -> str:
    # The page but for infonium's agent, the script its head begins with.
    agent = f"<script>{framedpage.PAGE_AGENT}</script>"
    assert agent in page_html, f"the page holds no agent: {page_html[:200]!r}"
    return page_html.replace(agent, "", 1)


def page_address(app: App, item_id: str, origin: str = APP_ORIGIN) -> str:
    # Where the page is asked for, with a pass for the app of the origin, as the page's blocks
    # give it.
    given = issued_pass(
        pass_key(app.store.directory), LOCAL_OWNER, item_id, origin, datetime.now(UTC)
    )
    return f"{PAGE_PATH.format(item_id=item_id)}?pass={given}"


def served(app: App, item_id: str) -> ServedPage:
    where = app.client.get(BLOCKS_PATH.format(item_id=item_id))
    assert where.status_code == 200, f"the blocks of a served page were not given: {where.text}"
    placing = where.json()
    page = app.client.get(placing.pop("address"))
    assert page.status_code == 200, f"the page of a web page item was not served: {page.text}"
    document = app.client.get(f"/api/items/{item_id}/document").json()
    return ServedPage(
        item_id=item_id,
        markup=page.text,
        page_attribute=PAGE_ATTRIBUTE,
        blocks=BLOCKS.validate_python(document["blocks"]),
        **placing,
    )


def same_text(text: str) -> str:
    # Text as citations are matched to blocks: by what it says, not by how it is typeset.
    return comparable(text, set()).text.strip()


def shown_text(element: html.HtmlElement, parted_at: tuple[str, ...] | None = None) -> str:
    # The words of an element as the extractor reads them: no code for the browser, nothing
    # struck out or hidden by a style, and a line break for a br element. Parted at marks, the
    # words of elements laid out as blocks, and of elements that carry one of those marks, are
    # kept apart, as the words of two blocks are: a marked element's content goes as a whole.
    pieces: list[str] = []

    def walk(node: html.HtmlElement) -> None:
        if node.tag == LINE_BREAK_TAG:
            pieces.append(LINE_BREAK)
        elif isinstance(node.tag, str) and node.tag not in UNREAD and not IS_HIDDEN_BY_STYLE(node):
            parted = parted_at is not None and (
                node.tag not in INLINE_TAGS or any(node.get(mark) is not None for mark in parted_at)
            )
            gap = LINE_BREAK if parted else ""
            pieces.append(gap + (node.text or ""))
            for child in node:
                walk(child)
                pieces.append(child.tail or "")
            pieces.append(gap)

    walk(element)
    return "".join(pieces)


def block_marks(page: ServedPage, root: html.HtmlElement) -> list[html.HtmlElement]:
    return [element for element in root.iter() if element.get(page.block_attribute) is not None]


def cell_marks(page: ServedPage, root: html.HtmlElement) -> list[html.HtmlElement]:
    return [element for element in root.iter() if element.get(page.cell_attribute) is not None]


def cell_place(element: html.HtmlElement, page: ServedPage) -> tuple[int, int, int]:
    block, row, cell = (int(number) for number in element.get(page.cell_attribute, "").split(","))
    return block, row, cell


def table_cells(table: Table) -> list[list[str]]:
    return [row.split(table.cell_separator) for row in table.text.split(table.row_separator)]


def table_has_all_cells(page: ServedPage, number: int, cells: set[tuple[int, int, int]]) -> bool:
    table = page.blocks[number]
    assert isinstance(table, Table)
    return all(
        (number, row, cell) in cells
        for row, texts in enumerate(table_cells(table))
        for cell, text in enumerate(texts)
        if same_text(text)
    )


# Made-up pages, with what real pages hold: inline elements nested in each other, line
# breaks, lists in lists, tables with spans, texts that stand more than once, hidden and
# struck-out words, and scripts, handlers and ways to load other pages in every place.
INLINE_KINDS = (
    "style", "link", "break", "struck", "hidden", "script", "noscript", "entity", "sheet",
    "danger", "forged", "aimed",
)  # fmt: skip
PART_KINDS = (
    "heading", "paragraph", "paragraph", "list", "table", "figure", "loose", "parted", "quote",
    "code", "noscript", "danger", "again", "forged", "map", "drawing", "template", "sent",
    "named frame",
)  # fmt: skip
STYLE_TAGS = ("b", "i", "em", "strong", "u", "span", "small")
STRUCK_TAGS = ("del", "s", "strike")
ENTITIES = ("&nbsp;", "&shy;", " &amp; ", "&#8203;")
INLINE_SHEETS = (
    "<style>/* style inline */</style>",
    "<link rel='stylesheet' href='style-inline.css'>",
)
CELL_CONTENTS = ("{words}", "<b>{words}</b>", "<a href='/cell'>{words}</a>", "")
CELL_SPANS = ("", "", " colspan='2'", " rowspan='2'")
NOSCRIPT_PARTS = (
    "<noscript><img src='https://sink.test/pixel' width='1' height='1'></noscript>",
    "<noscript><p>Turn on scripts to see the map.</p></noscript>",
)
# What a page writes in infonium's own names: marks on elements that hold no block's text
# alone, an element named as infonium names the runs it marks, and attributes it never sets.
FORGED_PARTS = (
    f"<div class='forged' data-infonium-block='1'><p>{FORGED_WORDS[1]}</p>"
    f"<p>{FORGED_WORDS[2]}</p></div>",
    f"<p>{FORGED_WORDS[3]} <infonium-run class='forged' data-infonium-block='2'>"
    f"{FORGED_WORDS[4]}</infonium-run> {FORGED_WORDS[5]}</p>",
    "<img class='forged' src='https://pictures.test/f.jpg' data-infonium-block='3'"
    " data-infonium-cell='0,0,0'>",
    f"<p data-infonium-elsewhere='x' data-INFONIUM-cell='9,9,9'>{FORGED_WORDS[0]} words</p>",
    f"<p data-infonium-page='{FORGED_WORDS[1]}'>{FORGED_WORDS[1]} words</p>",
    "<span data-INFONIUM-PAGE=''></span>",
    f"<p>{FORGED_WORDS[2]} <infonium-scriptless class='forged'>{FORGED_WORDS[3]}"
    f"</infonium-scriptless> {FORGED_WORDS[4]}</p>",
)
# Where a page names the item it would be the page of, on its root and its body.
FORGED_ROOTS = ("", " data-infonium-page='forged'", " DATA-INFONIUM-PAGE=''", " data-infonium-page")
# The frame a page names for its links, which it also holds.
FRAME_NAME = "beside"
FORGED_RUN = f" <span class='forged' data-infonium-block='0'>{FORGED_WORDS[0]}</span> "

words = st.lists(st.sampled_from(VOCABULARY), min_size=1, max_size=7).map(
    lambda chosen: escape(" ".join(chosen), quote=False)
)
handlers = st.sampled_from(
    [
        "",
        " onclick=\"fetch('https://sink.test/click')\"",
        " ONMOUSEOVER='x()'",
        " onfocus=\"location='https://sink.test/focus'\" autofocus",
        " onerror=x() ",
        " onanimationstart='x()'",
    ]
)
script_addresses = st.sampled_from(
    [
        "javascript:x()",
        "JavaScript:x()",
        " javascript:x()",
        "java&#x09;script:x()",
        "&#106;avascript:x()",
        "java\nscript:x()",
    ]
)
# The targets a page gives what navigates, every one of them the frame itself or one beside
# it but the last; and the bases it gives, some naming a target.
targets = st.sampled_from(
    [
        "",
        " target='_self'",
        " TARGET='_TOP'",
        " target='_parent'",
        f" target='{FRAME_NAME}'",
        " target=' _self '",
        " target=''",
        " target='_blank'",
    ]
)
own_bases = st.sampled_from(
    [
        "",
        "<base target='_self'>",
        "<base href='https://pages.test/' target='_top'>",
        f"<base target='{FRAME_NAME}'><base target='_blank'>",
        "<base href='https://pages.test/'>",
    ]
)
link_addresses = st.one_of(
    st.sampled_from(["https://line.test/one", "timetable/two", "/three", "../four", "?five"]),
    script_addresses,
)
dangers = st.one_of(
    st.sampled_from(
        [
            "<script>fetch('https://sink.test/script')</script>",
            "<script src='https://sink.test/script.js'></script>",
            "<SCRIPT type='module'>x()</SCRIPT>",
            "<meta http-equiv='refresh' content='0; url=https://sink.test/refresh'>",
            "<meta http-equiv=' Refresh ' content='5'>",
            "<iframe src='https://sink.test/frame'></iframe>",
            "<iframe srcdoc='&lt;script&gt;x()&lt;/script&gt;'></iframe>",
            "<object data='https://sink.test/object'></object>",
            "<embed src='https://sink.test/embed'>",
            "<form action='https://sink.test/form'><input name='q'><button>Go</button></form>",
            "<form><button formaction='https://sink.test/b' formmethod='post'>Go</button></form>",
            "<form method='post'><input type='submit'></form>",
            "<svg><a href='javascript:x()'><text>t</text></a></svg>",
            "<svg><animate attributeName='href' to='javascript:x()'/></svg>",
            "<svg><set attributeName='onclick' to='x()'/></svg>",
            "<svg><animateMotion dur='1s'/><animateTransform attributeName='x'/></svg>",
            "<img src='x.png' onerror=\"fetch('https://sink.test/img')\">",
            "<a href='https://line.test/' ping='https://sink.test/ping'>ping</a>",
            "<audio autoplay src='https://sink.test/sound'></audio>",
            "<video src='https://sink.test/film' AUTOPLAY muted></video>",
            "<link rel='stylesheet' href='javascript:x()'>",
            "<base href='javascript:x()'>",
            "<template><script>x()</script></template>",
        ]
    ),
    script_addresses.map(lambda address: f"<a href='{address}'>go</a>"),
    script_addresses.map(lambda address: f"<iframe src='{address}'></iframe>"),
)
# A form inside a sentence would close the paragraph around it.
inline_dangers = dangers.filter(lambda danger: "<form" not in danger)


@st.composite
def inline(draw: st.DrawFn, depth: int = 0) -> str:
    # A run of words with inline elements in it, nested to two levels.
    pieces = [draw(words)]
    for _ in range(draw(st.integers(0, 4))):
        inner = draw(inline(depth + 1)) if depth < 2 else draw(words)
        handler = draw(handlers)
        match draw(st.sampled_from(INLINE_KINDS)):
            case "style":
                tag = draw(st.sampled_from(STYLE_TAGS))
                pieces.append(f" <{tag}{handler}>{inner}</{tag}> ")
            case "link":
                pieces.append(f" <a href='{draw(link_addresses)}'{handler}>{inner}</a> ")
            case "break":
                pieces.append("<br>")
            case "struck":
                tag = draw(st.sampled_from(STRUCK_TAGS))
                pieces.append(f" <{tag}>{draw(words)}</{tag}> ")
            case "hidden":
                pieces.append(f"<span style='display:none'>{draw(words)}</span>")
            case "script":
                pieces.append("<script>document.write('<p>written</p>')</script>")
            case "noscript":
                pieces.append("<noscript>Turn on scripts to see the map.</noscript>")
            case "entity":
                pieces.append(draw(st.sampled_from(ENTITIES)))
            case "sheet":
                pieces.append(draw(st.sampled_from(INLINE_SHEETS)))
            case "danger":
                pieces.append(draw(inline_dangers))
            case "forged":
                pieces.append(FORGED_RUN)
            case "aimed":
                address = draw(link_addresses)
                pieces.append(f" <a href='{address}'{draw(targets)}>{inner}</a> ")
        pieces.append(draw(words))
    return "".join(pieces)


def list_markup(draw: st.DrawFn, depth: int) -> str:
    tag = draw(st.sampled_from(["ul", "ol"]))
    items = []
    for _ in range(draw(st.integers(1, 4))):
        nested = list_markup(draw, depth + 1) if depth < 1 and draw(st.booleans()) else ""
        items.append(f"<li{draw(handlers)}>{draw(inline())}{nested}</li>")
    return f"<{tag}>{''.join(items)}</{tag}>"


def table_markup(draw: st.DrawFn) -> str:
    rows = []
    for _ in range(draw(st.integers(1, 4))):
        cells = []
        for _ in range(draw(st.integers(1, 4))):
            tag = draw(st.sampled_from(["td", "td", "th"]))
            span = draw(st.sampled_from(CELL_SPANS))
            content = draw(st.sampled_from(CELL_CONTENTS)).format(words=draw(words))
            cells.append(f"<{tag}{span}{draw(handlers)}>{content}</{tag}>")
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return f"<table>{''.join(rows)}</table>"


@st.composite
def page_parts(draw: st.DrawFn) -> list[str]:
    # The parts of an article, some of them standing twice.
    parts: list[str] = []
    for _ in range(draw(st.integers(2, 8))):
        handler = draw(handlers)
        match draw(st.sampled_from(PART_KINDS)):
            case "heading":
                level = draw(st.integers(1, 6))
                parts.append(f"<h{level}{handler}>{draw(inline())}</h{level}>")
            case "list":
                parts.append(list_markup(draw, 0))
            case "table":
                parts.append(table_markup(draw))
            case "figure":
                number = draw(st.integers(0, 99))
                parts.append(
                    f"<figure><img src='https://pictures.test/{number}.jpg' alt='{draw(words)}'>"
                    f"<figcaption>{draw(inline())}</figcaption></figure>"
                )
            case "loose":
                parts.append(
                    f"<div{handler}>{draw(inline())}<p>{draw(inline())}</p>{draw(words)}</div>"
                )
            case "parted":
                parts.append(f"<div>{draw(inline())}<br><br>{draw(inline())}</div>")
            case "quote":
                parts.append(f"<blockquote><p>{draw(inline())}</p></blockquote>")
            case "code":
                parts.append(f"<pre><code>{draw(words)}\n  {draw(words)}</code></pre>")
            case "noscript":
                parts.append(draw(st.sampled_from(NOSCRIPT_PARTS)))
            case "danger":
                parts.append(draw(dangers))
            case "again" if parts:
                parts.append(draw(st.sampled_from(parts)))
            case "forged":
                parts.append(draw(st.sampled_from(FORGED_PARTS)))
            case "map":
                parts.append(
                    "<img src='https://pictures.test/map.png' usemap='#stops' alt=''>"
                    f"<map name='stops'><area href='{draw(link_addresses)}'{draw(targets)}"
                    " shape='rect' coords='0,0,9,9' alt='stop'><area shape='default'></map>"
                )
            case "drawing":
                parts.append(
                    f"<svg><a xlink:href='{draw(link_addresses)}'{draw(targets)}><text>"
                    f"{draw(words)}</text></a><a href='{draw(link_addresses)}'{draw(targets)}>"
                    "<rect width='9' height='9'/></a></svg>"
                )
            case "template":
                parts.append(
                    f"<template><p><a href='{draw(link_addresses)}'{draw(targets)}>"
                    f"{draw(words)}</a></p><form{draw(targets)}></form></template>"
                )
            case "sent":
                parts.append(
                    f"<form action='/send'{draw(targets)}><input name='q'>"
                    f"<button formtarget='_self'>Go</button>"
                    f"<input type='submit' formtarget='{FRAME_NAME}'></form>"
                )
            case "named frame":
                parts.append(f"<iframe name='{FRAME_NAME}'></iframe>")
            case _:
                parts.append(f"<p{handler}>{draw(inline())}</p>")
    return parts


@st.composite
def made_up_pages(draw: st.DrawFn) -> str:
    head_extras = "".join(draw(st.lists(dangers, min_size=1, max_size=3)))
    nav = draw(st.sampled_from(["", f"<nav><p>{draw(words)}</p></nav>"]))
    parts = "".join(draw(page_parts()))
    root, body = draw(st.sampled_from(FORGED_ROOTS)), draw(st.sampled_from(FORGED_ROOTS))
    page = (
        f"<!DOCTYPE html><html{root}><head>{draw(own_bases)}<meta charset='utf-8'>"
        "<title>Trains</title>"
        "<style>/* style head */ body { margin: 0 }</style>"
        "<link rel='stylesheet' href='style-head.css'>"
        f"<script>fetch('https://sink.test/head')</script>{head_extras}</head>"
        f"<body{body}{draw(handlers)}>{nav}<article>{parts}{FILLER}</article>"
        "<style>/* style body */</style></body></html>"
    )
    numbers = count()
    return STYLE_PLACE.sub(lambda place: f"style-{next(numbers)}-{place.group(1)}", page)


names = (f"page{number}" for number in count())


def article_page(body: str, head: str = "", doctype: str = "<!DOCTYPE html>") -> str:
    # A page whose article holds these parts, with words enough to be read as an article.
    return (
        f"{doctype}<html><head>{head}<title>Made up</title></head>"
        f"<body><article>{body}{FILLER}</article></body></html>"
    )


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    # A made-up page is read in a few hundredths of a second; the reading is looked at as
    # often, so that a property's examples do not wait on the polls.
    monkeypatch.setattr(service, "POLL_SECONDS", QUICK_POLL_SECONDS)


def read_made_up(app: App, page: str) -> ServedPage:
    return served(app, app.read_page(next(names), page.encode()))


def page_marks(page: ServedPage, root: html.HtmlElement) -> list[html.HtmlElement]:
    # The marked elements and cells of a page. A page that the extractor reads as one run
    # across its parts has no element to mark; were no page marked, Hypothesis would find the
    # property it is asked for unsatisfiable.
    marks = block_marks(page, root) + cell_marks(page, root)
    assume(marks)
    return marks


def holder_of(element: html.HtmlElement, page: ServedPage) -> html.HtmlElement | None:
    # The marked element that holds this one, or is it.
    for candidate in (element, *element.iterancestors()):
        if (
            candidate.get(page.block_attribute) is not None
            or candidate.get(page.cell_attribute) is not None
        ):
            return candidate
    return None


@EXAMPLES
@given(page=made_up_pages())
def test_every_marked_element_holds_exactly_its_blocks_text(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    page_marks(served_page, served_page.root())
    for element in block_marks(served_page, served_page.root()):
        number = int(element.get(served_page.block_attribute, ""))
        assert 0 <= number < len(served_page.blocks), f"an element is marked {number}, no block"
        block = served_page.blocks[number]
        assert not isinstance(block, Table | Figure), (
            f"a {block.kind} block {number} is marked as a whole on a {element.tag!r} element"
        )
        assert same_text(shown_text(element)) == same_text(block.text), (
            f"the element marked with block {number} holds other text than the block: "
            f"{shown_text(element)!r} in place of {block.text!r}"
        )


@EXAMPLES
@given(page=made_up_pages())
def test_a_block_is_on_one_element_at_most_and_no_mark_is_inside_another(
    app: App, page: str
) -> None:
    served_page = read_made_up(app, page)
    root = served_page.root()
    marks = page_marks(served_page, root)
    numbers = Counter(element.get(served_page.block_attribute) for element in marks)
    places = Counter(element.get(served_page.cell_attribute) for element in marks)
    twice = [number for number, times in numbers.items() if number is not None and times > 1]
    assert not twice, f"the blocks {twice} are each marked on more than one element"
    twice = [place for place, times in places.items() if place is not None and times > 1]
    assert not twice, f"the table cells {twice} are each marked on more than one element"
    for element in marks:
        outer = element.getparent()
        holder = None if outer is None else holder_of(outer, served_page)
        assert holder is None, (
            f"a marked {element.tag!r} element stands inside the marked {holder.tag!r} element"
        )


@EXAMPLES
@given(page=made_up_pages())
def test_every_marked_cell_holds_its_cell_of_the_tables_text(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    for element in cell_marks(served_page, served_page.root()):
        number, row, cell = cell_place(element, served_page)
        table = served_page.blocks[number]
        assert isinstance(table, Table), f"a cell is marked with block {number}, a {table.kind}"
        cells = table_cells(table)
        assert row < len(cells) and cell < len(cells[row]), (
            f"a cell is marked {number},{row},{cell}, which the table's text does not have"
        )
        assert element.tag in TABLE_CELL_TAGS, f"a {element.tag!r} is marked as a cell"
        assert same_text(shown_text(element)) == same_text(cells[row][cell]), (
            f"the cell marked {number},{row},{cell} holds other text than that cell of the "
            f"table: {shown_text(element)!r} in place of {cells[row][cell]!r}"
        )


@EXAMPLES
@given(page=made_up_pages())
def test_placed_lists_exactly_the_blocks_that_have_their_elements(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    root = served_page.root()
    whole = {
        int(element.get(served_page.block_attribute, ""))
        for element in block_marks(served_page, root)
    }
    cells = {cell_place(element, served_page) for element in cell_marks(served_page, root)}
    tables = {
        number
        for number, block in enumerate(served_page.blocks)
        if isinstance(block, Table) and table_has_all_cells(served_page, number, cells)
    }
    placed = set(served_page.placed)
    assert len(served_page.placed) == len(placed), "placed names a block twice"
    assert placed == whole | tables, (
        f"placed lists {sorted(placed - whole - tables)} without their elements"
        f" and leaves out {sorted((whole | tables) - placed)} that have them"
    )
    figures = [n for n in placed if isinstance(served_page.blocks[n], Figure)]
    assert not figures, f"the figures {figures} are placed"


def body_of(root: html.HtmlElement) -> html.HtmlElement:
    body = root.body
    assert body is not None, "the served page has no body"
    return body


def body_runs(page: ServedPage, root: html.HtmlElement) -> list[str]:
    # The page's words, each run that no block's edge and no marked element's edge parts by
    # itself: words that only meet across such an edge are no words of one block.
    marks = (page.block_attribute, page.cell_attribute)
    return [same_text(run) for run in shown_text(body_of(root), parted_at=marks).split(LINE_BREAK)]


def block_runs(block: Block) -> list[str]:
    return [same_text(part) for part in re.split(r"[\t\n]", block.text)]


def times_held(words: str, runs: list[str]) -> int:
    return sum(run.count(words) for run in runs)


def pictures(root: html.HtmlElement) -> set[str]:
    return {picture.get("src", "") for picture in body_of(root).iter("img")}


@EXAMPLES
@given(page=made_up_pages())
def test_replacing_every_marked_element_loses_nothing_of_another_block(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    root = served_page.root()
    before, pictures_before = body_runs(served_page, root), pictures(root)
    marks = page_marks(served_page, root)
    for element in marks:
        for child in list(element):
            element.remove(child)
        element.text = "#"
    after, pictures_after = body_runs(served_page, root), pictures(root)
    # What goes with the marked elements by right: the words of the blocks they stand for.
    # Another block may say the same words, so a block's words count as lost only as often
    # as they went beyond that.
    own = [
        run
        for number in served_page.placed
        if not isinstance(block := served_page.blocks[number], Figure)
        for run in block_runs(block)
    ]
    others = [
        (number, block)
        for number, block in enumerate(served_page.blocks)
        if number not in served_page.placed
    ]
    for number, block in others:
        if isinstance(block, Figure):
            assert block.source not in pictures_before or block.source in pictures_after, (
                f"the picture of figure {number} went with the content of a marked element"
            )
            continue
        for words in block_runs(block):
            if not words:
                continue
            gone = times_held(words, before) - times_held(words, after)
            assert gone <= times_held(words, own), (
                f"the words {words!r} of block {number}, which has no element of its own, went "
                "with the content of a marked element"
            )


@EXAMPLES
@given(page=made_up_pages())
def test_a_marked_element_holds_nothing_a_reader_would_lose(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    root = served_page.root()
    marks = page_marks(served_page, root)
    for element in marks:
        kept_apart = [inner.tag for inner in element.iter() if inner.tag in KEPT_APART]
        assert not kept_apart, (
            f"the marked {element.tag!r} element holds {kept_apart}, which a translation put in "
            "its place would take away"
        )
        noscripts = [
            same_text(inner.text_content())
            for inner in element.iter("noscript")
            if same_text(inner.text_content())
        ]
        assert not noscripts, f"the marked {element.tag!r} element holds words for no script"


def address_of(value: str) -> str:
    # An address as a browser reads its scheme.
    return ADDRESS_NOISE.sub("", value).strip(ADDRESS_EDGE).lower()


class Tokens(HTMLParser):
    # The start tags of a page as a tokenizer reads them, before a tree is built: a second
    # view of the page, in which an element that a tree builder would move or drop still
    # shows.
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, list[tuple[str, str | None]]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, attrs))


def tag_views(page_html: str) -> Iterator[tuple[str, list[tuple[str, str]]]]:
    # Every element of the page with its attributes, as the tree and as the tokens have it.
    for element in html.document_fromstring(page_html).iter():
        if isinstance(element.tag, str):
            yield element.tag.lower(), [(name.lower(), value) for name, value in element.items()]
    tokens = Tokens()
    tokens.feed(page_html)
    tokens.close()
    for tag, attributes in tokens.tags:
        yield tag, [(name, value or "") for name, value in attributes]


def what_could_run(page_html: str) -> list[str]:
    # The parts of a page that run a script, load another page in its place or in a frame,
    # send a form, animate an address or a handler, or begin something by themselves.
    found = []
    for tag, attributes in tag_views(page_html):
        named = dict(attributes)
        if tag in SCRIPTING_TAGS:
            found.append(f"a {tag} element")
        if tag in SVG_ANIMATIONS:
            found.append(f"an SVG {tag} element")
        found.extend(f"{name} on a {tag} element" for name in BEGUN_BY_ITSELF if name in named)
        if tag in FRAME_TAGS and any(named.get(name, "").strip() for name in FRAME_ADDRESSES):
            found.append(f"a {tag} element with a page in it: {named}")
        if tag == "meta" and named.get("http-equiv", "").strip().lower() == "refresh":
            found.append("an instruction to load another page (meta refresh)")
        if tag == "form" and named.get("method", "").strip().lower() != DIALOG:
            found.append(f"a form that can be sent: {named}")
        if named.get("formmethod", DIALOG).strip().lower() != DIALOG:
            found.append(f"a {tag} that sends its form: {named}")
        for name, value in attributes:
            if name.startswith("on"):
                found.append(f"the handler {name} on a {tag} element")
            candidates = value.split(",") if name in CANDIDATE_LISTS else [value]
            if any(address_of(candidate).startswith(SCRIPT_SCHEMES) for candidate in candidates):
                found.append(f"a script address in {name} of a {tag} element: {value!r}")
    return found


@EXAMPLES
@given(page=made_up_pages())
def test_nothing_in_the_served_page_can_run_or_load_another_page(app: App, page: str) -> None:
    assert what_could_run(page), "a made-up page holds nothing that could run"
    for markup in read_made_up(app, page).forms:
        found = what_could_run(markup)
        assert not found, f"the served page still holds what could run: {found}"


@pytest.mark.parametrize(
    "picture",
    [
        "<img src='a.png' srcset='a.png 1x, javascript:x() 2x'>",
        "<picture><source srcset='javascript:x()'><img src='a.png'></picture>",
    ],
)
def test_no_script_address_is_left_among_the_addresses_of_a_picture(app: App, picture: str) -> None:
    page = article_page(f"<p>A picture.</p>{picture}")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        found = what_could_run(markup)
        assert not found, f"the served page still holds what could run: {found}"


def test_nothing_of_the_page_begins_by_itself(app: App) -> None:
    begun = (
        "<input autofocus><p AUTOFOCUS tabindex='0'>The tides.</p><svg autofocus></svg>"
        "<audio autoplay src='a.mp3'></audio><video AUTOPLAY muted src='b.mp4'></video>"
    )
    page = article_page(f"<p>The harbour.</p>{begun}")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        assert "a.mp3" in markup and "b.mp4" in markup, "the page lost what could begin"
        found = what_could_run(markup)
        assert not found, f"the served page still begins by itself: {found}"


# A page's building takes some milliseconds; this leaves a machine under load its time.
LONGEST_BUILDING_SECONDS = 5
# Where a style may stand: in the text, where every browser reads what stands in it as text, and
# where a browser, or one of them, reads it as elements, or would if it ended a formula later than
# the parser does.
STYLES_PLACES = {
    "page's text": "<div>{style}</div>",
    "picture": "<svg>{style}</svg>",
    "group of a picture": "<svg><g>{style}<text>Tides</text></g></svg>",
    "select": "<select><option>Tides</option>{style}</select>",
    "option": "<select><optgroup><option>{style}Tides</option></optgroup></select>",
    "frameset": "<frameset>{style}<frame></frameset>",
    "page after its frameset": "<frameset><frame></frameset>{style}",
    "page before its frameset": "{style}<frameset><frame></frameset>",
    "template's columns": "<template><col>{style}</template>",
    "shadow root": "<div><template shadowrootmode='open'>{style}<p>Ebb</p></template></div>",
    "formula left open": "<math><mtext><li></li></mtext></math><li>x</li><mglyph>{style}</mglyph>",
}
STYLE_TEXT = re.compile(r"<style>(.*?)</style>", re.DOTALL)
# What a browser's tokenizer takes for the beginning of markup.
MARKUP = re.compile(r"<[a-zA-Z/!?]")
# Stylesheets that hold it, and what they are served as: the same stylesheets, without.
STYLESHEETS = {
    "a::before { content: '<b>' }": "a::before { content: '\\3c b>' }",
    "a::before { content: '<B>' }": "a::before { content: '\\3c B>' }",
    'a::before { content: "\\"</b>" }': 'a::before { content: "\\"\\3c /b>" }',
    "a::before { content: '\\<b' }": "a::before { content: '\\3c b' }",
    "a::before { content: '\\\\<b' }": "a::before { content: '\\\\\\3c b' }",
    "a { background: url(data:image/svg+xml,<svg/>) }": (
        "a { background: url(data:image/svg+xml,\\3c svg/>) }"
    ),
    "@property --a { syntax: '<color>'; inherits: false; initial-value: teal }": (
        "@property --a { syntax: '\\3c color>'; inherits: false; initial-value: teal }"
    ),
    "@media (9px<width) { a { color: teal } }": "@media (9px<\\77 idth) { a { color: teal } }",
    "a { width: attr(data-w type(<length>), 5px) }": (
        "a { width: attr(data-w type(<\\6c ength>), 5px) }"
    ),
    "a { color: teal } <!-- b { color: teal } --> c { color: teal }": (
        "a { color: teal } /**/--> b { color: teal } --> c { color: teal }"
    ),
    "a { color: teal; <!-- width: 9px }": "a { color: teal; /**/--> width: 9px }",
    "a, b<!-- c { color: red } a { color: teal }": (
        "a, b/**/--> c { color: red } a { color: teal }"
    ),
    ".a\\41<!-- b { color: red } a { color: teal }": (
        ".a\\41/**/--> b { color: red } a { color: teal }"
    ),
    "a { background: url('a)<b') } b { color: teal }": (
        "a { background: url('a)\\3c b') } b { color: teal }"
    ),
    "<![CDATA[ a { color: red } ]]> b { color: red } c { color: teal }": (
        "< ![CDATA[ a { color: red } ]]> b { color: red } c { color: teal }"
    ),
    "a { background: URL(a'<b) } @media (9px<width) { a { color: teal } }": (
        "a { background: URL(a'\\3c b) } @media (9px<\\77 idth) { a { color: teal } }"
    ),
    "a { color: teal } /* <b": "a { color: teal } /* < b",
    "@media (width <= 9px) { a { color: teal } }": "@media (width <= 9px) { a { color: teal } }",
    ".a\\<b { color: teal }": ".a\\3c b { color: teal }",
    ".a/* it's <b> */.b { content: '<i>' }": ".a/* it's < b> */.b { content: '\\3c i>' }",
    '.a\\"b { color: teal } @media (9px<width) { a { color: teal } }': (
        '.a\\"b { color: teal } @media (9px<\\77 idth) { a { color: teal } }'
    ),
    "a { color: teal; content: 'b\n} @media (9px<width) { a { color: teal } }": (
        "a { color: teal; content: 'b\n} @media (9px<\\77 idth) { a { color: teal } }"
    ),
    'a { color: teal; content: "b\n} @media (9px<width) { a { color: teal } }': (
        'a { color: teal; content: "b\n} @media (9px<\\77 idth) { a { color: teal } }'
    ),
    "<!-- a { color: teal } -->": "/**/--> a { color: teal } -->",
    "a { color: teal }": "a { color: teal }",
}


def test_no_style_is_served_with_what_a_browser_could_take_for_markup(app: App) -> None:
    hidden = "<input><img src=x onerror=x()></b><!-- <? a<b '</i>' \"<!x\" /* <p> */ \\<q url(<s"
    for where, place in STYLES_PLACES.items():
        sheets = f"<style>.tide {{ fill: teal }}</style><style>{hidden}</style>"
        page = f"<html><head><title>Tides</title></head>{place.format(style=sheets)}"
        page += f"<article><p>The tides.</p>{FILLER}</article></html>"
        for markup in served(app, app.read_page(next(names), page.encode())).forms:
            styles = STYLE_TEXT.findall(markup)
            assert styles[:1] == [".tide { fill: teal }"], f"a {where} lost its style: {markup}"
            left = [style for style in styles if MARKUP.search(style)]
            assert len(styles) == 2 and not left, f"a style of a {where} holds markup: {left}"


def test_a_stylesheet_is_served_as_what_says_the_same_without_markup(app: App) -> None:
    written = "".join(f"<style>{stylesheet}</style>" for stylesheet in STYLESHEETS)
    page = article_page("<p>The tides.</p>", head=written)
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        assert STYLE_TEXT.findall(markup) == list(STYLESHEETS.values())


def test_a_list_item_that_holds_nothing_is_written_with_its_end_tag(app: App) -> None:
    items = "<ul><li><li class='a'> <li><b></b></ul><ul><li></li>x</ul><ul><li></li> <li></li></ul>"
    page = article_page(f"<p>The tides.</p>{items}")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        written = markup.count("<li"), markup.count("</li>")
        assert written == (6, 6), f"of 6 list items, {written} start and end: {markup}"


def test_a_picture_keeps_a_stylesheet_that_it_marks_as_no_markup(app: App) -> None:
    sheet = "<style><![CDATA[ .tide > path { fill: teal } ]]></style>"
    page = article_page(f"<p>The tides.</p><svg>{sheet}<path></path></svg><p>Ebb</p>")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        [style] = STYLE_TEXT.findall(markup)
        assert style.strip() == ".tide > path { fill: teal }"


def test_every_formula_is_served_with_its_own_elements_alone(app: App) -> None:
    # What is removed of a formula may hold the next one.
    formulas = "<math><svg><math></math></svg></math><math><mi href='/m'><b>Ebb</b></mi></math>"
    drawn = "<svg><foreignObject><math><mi href='/m'><b>Slack</b></mi></math></foreignObject></svg>"
    page = article_page(f"<p>The tides.</p>{formulas}<math><mi href='/m'>Flow</mi></math>{drawn}")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        assert not formula_links(markup), f"a formula after one that lost a picture links: {markup}"
        assert "<b>Ebb</b>" not in markup and "<b>Slack</b>" not in markup


def test_a_formula_is_served_with_the_elements_of_a_formula_alone(app: App) -> None:
    words = "<mtext>High <b>water</b> <a href='/l'>at</a><img src='/a.png'></mtext>"
    words += "<mi><mglyph>Ebb</mglyph></mi>"
    held = f"{words}<mrow><form><table><tr><td>Flow</td></tr></table></form><ul><li>Slack</ul>"
    gone = "<svg><text>Lost</text></svg>Neap<template>Lost</template><style>.lost {}</style>"
    gone += "<script>lost()</script></mrow>"
    page = article_page(f"<p>The tides.</p><math><semantics>{held}{gone}</semantics></math>")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        [formula] = html.document_fromstring(markup).iter("math")
        written = html.tostring(formula, encoding="unicode", with_tail=False)
        assert {element.tag for element in formula.iter()} == {
            "math", "semantics", "mtext", "mi", "mrow",
        }, f"the formula is served as {written}"  # fmt: skip
        assert "lost" not in written.lower(), f"the formula keeps what holds no words: {written}"
        for word in ("High water at", "Ebb", "Flow", "Slack", "Neap"):
            assert word in formula.text_content(), f"{word!r} is lost with what held it: {written}"


# The elements that formulas of the web are made of, as their authors nest them.
FORMULA = (
    "<math><semantics><mrow><msub><mi>x</mi><mn>1</mn></msub><mo>=</mo><mfrac><mrow><mo>-</mo>"
    "<mi>b</mi><mo>±</mo><msqrt><msup><mi>b</mi><mn>2</mn></msup></msqrt></mrow><mn>2</mn></mfrac>"
    "<mspace></mspace><mroot><mi>x</mi><mn>3</mn></mroot><msubsup><mi>a</mi><mn>1</mn><mn>2</mn>"
    "</msubsup><munder><mi>l</mi><mn>0</mn></munder><mover><mi>x</mi><mo>¯</mo></mover><munderover>"
    "<mo>∑</mo><mn>0</mn><mi>n</mi></munderover><mmultiscripts><mi>X</mi><mn>1</mn><none></none>"
    "<mprescripts></mprescripts><mn>2</mn><none></none></mmultiscripts><mtable><mtr><mtd><mn>1</mn>"
    "</mtd></mtr><mlabeledtr><mtd><mtext>(1)</mtext></mtd></mlabeledtr></mtable><mstyle><mi>y</mi>"
    "</mstyle><mpadded><mi>z</mi></mpadded><mphantom><mi>p</mi></mphantom><mfenced><mi>f</mi>"
    "</mfenced><menclose><mi>e</mi></menclose><merror><mtext>No</mtext></merror><maction><mi>a</mi>"
    "</maction><ms>s</ms></mrow><annotation>x_1</annotation><annotation-xml><mi>x</mi>"
    "</annotation-xml></semantics></math>"
)


def test_a_formula_keeps_what_a_formula_is_made_of(app: App) -> None:
    page = article_page(f"<p>The tides.</p><p>{FORMULA}</p>")
    for markup in served(app, app.read_page(next(names), page.encode())).forms:
        [formula] = html.document_fromstring(markup).iter("math")
        assert html.tostring(formula, encoding="unicode", with_tail=False) == FORMULA


def test_a_formula_is_served_whatever_its_characters_are() -> None:
    for control in CONTROLS:
        number = f"&#{ord(control)};"
        formula = f"<math><mtext>High{number}<b>water</b></mtext></math>{number}Ebb"
        page = article_page(f"<p>The tides.</p><p>{formula}</p>").encode()
        made = framed_page(page, "0" * 64, Link(url=SITE), [])
        written = f"<math><mtext>Highwater</mtext></math>{control}Ebb"
        assert written in made.html, f"a formula with {number} is served otherwise"


def test_a_long_formula_is_made_in_the_time_its_length_takes() -> None:
    length, names_given = 40_000, 300_000
    for said, parts in (
        (length, "<x>y</x>" * length),
        (length, "<mi>x</mi>" + "<x>y</x>" * length),
        (length, "<svg></svg>y" * length),
        (length, "<mtext>" + "<b>&#1;y</b>" * length + "</mtext>"),
        (names_given, "".join(f"<x{number}>y</x{number}>" for number in range(names_given))),
    ):
        page = article_page(f"<p>The tides.</p><math>{parts}</math>").encode()
        started = time.monotonic()
        made = framed_page(page, "0" * 64, Link(url=SITE), [])
        taken = time.monotonic() - started
        assert taken < LONGEST_BUILDING_SECONDS, f"{parts[:20]} and so on took {taken:.1f} s"
        assert "y" * said in made.html, f"the formula of {parts[:20]} and so on lost its words"


def test_a_stylesheet_takes_no_more_room_than_its_length(app: App) -> None:
    for sheet in ("a::before { content: '<b" + "x" * 200_000 + "' }", "/*<b" + "*x" * 100_000):
        tracemalloc.start()
        written = without_markup(sheet)
        _, most = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert len(written) >= len(sheet)
        assert most < 20 * len(sheet), f"{sheet[:20]} and so on took {most / len(sheet):.0f} B each"


def test_a_page_of_many_styles_is_made_in_the_time_its_length_takes(app: App) -> None:
    sheets = "<style>a::before { content: '<b>' }</style>" * 20_000
    long = "<style>" + "a::before { content: '<b>' } " * 20_000 + "</style>"
    open_ended = f"<style>{'url(<b ' * 20_000}</style><style>{'/*<b ' * 20_000}</style>"
    parts = "<template>" * 10 + sheets + long + open_ended + "</template>" * 10
    item_id = app.read_page(next(names), article_page(f"<p>The tides.</p>{parts}").encode())
    started = time.monotonic()
    markup = served(app, item_id).markup
    taken = time.monotonic() - started
    assert taken < LONGEST_BUILDING_SECONDS, f"a page of 20,000 styles took {taken:.1f} s"
    assert markup.count("\\3c b>") == 40_000


def untrue_marks(page: ServedPage, element: html.HtmlElement) -> list[str]:
    # The marks an element carries that infonium would not give it: a block's number on an
    # element that does not hold exactly that block's text, which no table or figure is, and
    # a cell's place on an element that is not that cell of its table.
    untrue = []
    number = element.get(page.block_attribute)
    if number is not None:
        block = (
            page.blocks[int(number)]
            if number.isdigit() and int(number) < len(page.blocks)
            else None
        )
        if (
            block is None
            or isinstance(block, Table | Figure)
            or same_text(shown_text(element)) != same_text(block.text)
        ):
            untrue.append(f"{page.block_attribute}={number!r}")
    place = element.get(page.cell_attribute)
    if place is not None:
        parts = place.split(",")
        cell_text = None
        if len(parts) == 3 and all(part.isdigit() for part in parts):
            table_number, row, cell = (int(part) for part in parts)
            table = page.blocks[table_number] if table_number < len(page.blocks) else None
            cells = table_cells(table) if isinstance(table, Table) else []
            if row < len(cells) and cell < len(cells[row]):
                cell_text = cells[row][cell]
        if (
            cell_text is None
            or element.tag not in TABLE_CELL_TAGS
            or same_text(shown_text(element)) != same_text(cell_text)
        ):
            untrue.append(f"{page.cell_attribute}={place!r}")
    return untrue


FORGED_MARK_ON_A_BLOCK = (FIXTURES / "page" / "forged_mark_on_a_block.html").read_text("utf-8")
# Every forgery a made-up page may hold, at once: the property draws each of them seldom.
EVERY_FORGERY = (
    article_page(f"<p>River {FORGED_RUN} valley.</p>{''.join(FORGED_PARTS)}")
    .replace("<html>", "<html data-infonium-page='forged'>", 1)
    .replace("<body>", "<body DATA-INFONIUM-PAGE=''>", 1)
)


@EXAMPLES
@given(page=made_up_pages())
@example(page=FORGED_MARK_ON_A_BLOCK)
@example(page=EVERY_FORGERY)
def test_nothing_the_page_wrote_in_infoniums_names_is_left(app: App, page: str) -> None:
    # An element the page marked itself may hold a block's whole text, and then carries
    # infonium's own mark of that block; any mark it carries must be such a true one, so that
    # what the page wrote, a mark of another block, is not what is served.
    served_page = read_made_up(app, page)
    own = (served_page.block_attribute, served_page.cell_attribute)
    for tag, attributes in chain.from_iterable(map(tag_views, served_page.forms)):
        named = dict(attributes)
        # The root element names the item the page is of, in infonium's own words.
        names_item = tag == "html" and named.get(served_page.page_attribute) == served_page.item_id
        foreign = [
            name
            for name in named
            if name.startswith(INFONIUM_DATA_PREFIX)
            and name not in own
            and not (names_item and name == served_page.page_attribute)
        ]
        assert not foreign, f"the page's own attributes {foreign} in infonium's names are left"
        assert not tag.startswith(INFONIUM_PREFIX) or "forged" not in named.get("class", ""), (
            f"an element the page wrote in infonium's names is left: {tag} {named}"
        )
    for element in served_page.root().iter():
        forged = "forged" in element.get("class", "").split()
        named_ours = isinstance(element.tag, str) and element.tag.startswith(INFONIUM_PREFIX)
        if forged or named_ours:
            untrue = untrue_marks(served_page, element)
            assert not untrue, (
                f"a mark the page wrote itself on a {element.tag!r} element is left: {untrue}"
            )
        # Of infonium's own elements, those that are not a block's mark stand for a noscript or
        # a canvas.
        mark = element.get(served_page.block_attribute)
        assert not named_ours or mark is not None or element.tag == SCRIPTLESS_ELEMENT, (
            f"an {element.tag!r} element is not a block's mark: {dict(element.attrib)}"
        )


@EXAMPLES
@given(page=made_up_pages())
@example(page=EVERY_FORGERY)
def test_the_served_page_names_its_item_on_its_root_and_nowhere_else(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    for markup in served_page.forms:
        root = html.document_fromstring(markup)
        assert root.get(served_page.page_attribute) == served_page.item_id, (
            f"the served page's root names {root.get(served_page.page_attribute)!r}, not its item"
        )
        namers = [
            (tag, dict(attributes).get(served_page.page_attribute))
            for tag, attributes in tag_views(markup)
            if served_page.page_attribute in dict(attributes)
        ]
        # The page as the tree and as the tokens have it: the root once in each.
        assert namers == [("html", served_page.item_id)] * 2, (
            "elements other than the root, or with another value, carry "
            f"{served_page.page_attribute}: {namers}"
        )


def opens_a_new_context(target: str | None) -> bool:
    # Only this target opens a browsing context of its own whatever else the reader's window
    # holds; a name may be that of a frame beside the page.
    return target is not None and target.lower() == NEW_CONTEXT


def formula_links(page_html: str) -> list[tuple[str, dict[str, str]]]:
    # What stands in a formula, the formula itself among it, with an address. A browser takes
    # every element of MathML that has one for a link, which loads in the frame whatever target
    # it is given, and it alone tells which elements there are of MathML and which of HTML.
    return [
        (str(element.tag), dict(element.attrib))
        for formula in html.document_fromstring(page_html).iter("math")
        for element in formula.iter()
        if any(name in element.attrib for name in LINK_ADDRESSES)
    ]


def what_navigates_the_frame(page_html: str) -> list[str]:
    # What, activated, would load a page in the frame itself or in one beside it: a link of
    # HTML or SVG, an area of an image map or a form that names no new browsing context, a
    # control that names another target for its form, and a base that names none for the
    # rest. Template contents are elements of the page here, as the tokens have them.
    found = [f"a {tag} of a formula that links: {named}" for tag, named in formula_links(page_html)]
    for tag, attributes in tag_views(page_html):
        named = dict(attributes)
        navigates = tag == "form" or (
            tag in NAVIGATING_TAGS and any(name in named for name in LINK_ADDRESSES)
        )
        if navigates and not opens_a_new_context(named.get("target")):
            found.append(f"a {tag} that opens in the frame: {named}")
        if "formtarget" in named and not opens_a_new_context(named["formtarget"]):
            found.append(f"a {tag} that sends its form into the frame: {named}")
    aimed = [
        base.get("target")
        for base in html.document_fromstring(page_html).iter("base")
        if base.get("target") is not None
    ]
    if not aimed or not opens_a_new_context(aimed[0]):
        found.append(f"the page's base names the target {aimed[0] if aimed else None!r}")
    return found


@EXAMPLES
@given(page=made_up_pages())
def test_nothing_in_the_served_page_loads_a_page_in_the_frame_when_activated(
    app: App, page: str
) -> None:
    assert what_navigates_the_frame(page), "a made-up page holds nothing that opens in its frame"
    for markup in read_made_up(app, page).forms:
        found = what_navigates_the_frame(markup)
        assert not found, f"the served page still loads a page in the frame: {found}"


def every_navigating_kind(target: str) -> str:
    # One of each thing that navigates when activated, all given the same target, under a
    # base of the page's own that names it too.
    return article_page(
        f"<p>A <a href='/link'{target}>link</a> and <a href='#place'{target}>a place</a>.</p>"
        "<img src='https://pictures.test/map.png' usemap='#stops' alt=''>"
        f"<map name='stops'><area href='/area'{target} shape='rect' coords='0,0,9,9'></map>"
        f"<svg><a xlink:href='/drawn'{target}><text>drawn</text></a>"
        f"<a href='/drawn-too'{target}><rect width='9' height='9'/></a></svg>"
        f"<template><p><a href='/kept'{target}>kept</a></p><form{target}></form></template>"
        f"<form action='/send'{target}><input name='q'><button formtarget='_self'>Go</button>"
        f"</form><iframe name='{FRAME_NAME}'></iframe>",
        head=f"<base{target}>",
    )


def test_every_kind_of_thing_that_navigates_opens_a_new_context_whatever_its_target(
    app: App,
) -> None:
    for target in ("", " target='_self'", " target='_top'", f" target='{FRAME_NAME}'"):
        page = every_navigating_kind(target)
        for markup in served(app, app.read_page(next(names), page.encode())).forms:
            found = what_navigates_the_frame(markup)
            assert not found, f"with the target {target!r}, the page loads in the frame: {found}"


# Links of a formula and links in it, among them such as a browser takes for the formula's own
# where the parser takes them for links in its words: it leaves out elements that the parser
# keeps, infonium leaves out its own, and an end tag may close more than the parser closes.
LINKS_OF_FORMULAS = (
    "<math href='/m'><mi>x</mi></math>",
    "<math><mtext href='https://other.test/'>Tides</mtext></math>",
    "<math><mrow xlink:href='/m'><mi>x</mi></mrow></math>",
    "<math><a href='/m'><mi>x</mi></a></math>",
    "<math><mtext><mglyph href='/m'></mglyph></mtext></math>",
    "<math><annotation-xml><a href='/m'>x</a></annotation-xml></math>",
    "<math><mtext><td><mglyph><mtext href='/m'>x</mtext></mglyph></td></mtext></math>",
    "<math><mtext><infonium-x><mglyph><a href='/m'>x</a></mglyph></infonium-x></mtext></math>",
    "<math><svg><ms><svg><p></p></svg><mtext href='/m'>x</mtext></ms></svg></math>",
    "<math><mrow><svg><ms><svg><li>x</li></svg><a href='/m'>x</a></ms></svg></mrow></math>",
    "<math><mtext><a href='/m'>Tides</a></mtext></math>",
)


def test_nothing_in_a_formula_links(app: App) -> None:
    for formula in LINKS_OF_FORMULAS:
        page = article_page(f"<p>The tides.</p><p>{formula}</p>")
        assert formula_links(page), f"{formula} holds no link"
        for markup in served(app, app.read_page(next(names), page.encode())).forms:
            assert "</math>" in markup, f"{formula} is not in the page: {markup}"
            assert not formula_links(markup), f"a link of {formula} is left: {markup}"


SHADOW_ROOTS = {"closed": "open", "CLOSED": "open", "open": "open", "none": "none", "": ""}


def test_no_part_of_the_page_is_closed_to_the_reader(app: App) -> None:
    # A press on a link in a closed shadow root is told without the link. What opens none stays.
    for written, kept in SHADOW_ROOTS.items():
        part = f"<div><template shadowrootmode='{written}'><p>The tides.</p></template></div>"
        page = article_page(f"<p>The harbour.</p>{part}")
        for markup in served(app, app.read_page(next(names), page.encode())).forms:
            [template] = html.document_fromstring(markup).iter("template")
            assert template.get("shadowrootmode") == kept, (
                f"a part of the mode {written!r} is served as {template.get('shadowrootmode')!r}"
            )


def link_address(element: html.HtmlElement) -> str | None:
    return next((element.get(name) for name in LINK_ADDRESSES if element.get(name)), None)


def link_addresses_of(root: html.HtmlElement) -> Counter[tuple[str, str]]:
    # The addresses the page's links and areas give, as written, but for those to scripts,
    # which R2 takes away. Where an address leads under the page's base is judged with R3.
    return Counter(
        (str(element.tag), address.strip())
        for element in root.iter(*NAVIGATING_TAGS)
        for address in [link_address(element)]
        if address is not None and not address_of(address).startswith(SCRIPT_SCHEMES)
    )


@EXAMPLES
@given(page=made_up_pages())
def test_what_navigates_keeps_its_address(app: App, page: str) -> None:
    written = link_addresses_of(html.document_fromstring(page))
    assume(written)
    kept = link_addresses_of(read_made_up(app, page).root())
    assert kept == written, (
        f"links give other addresses than the page's own did: lost "
        f"{sorted((written - kept).elements())}, gained {sorted((kept - written).elements())}"
    )


def style_labels(element: html.HtmlElement) -> list[str]:
    return STYLE_LABEL.findall((element.text or "") + element.get("href", ""))


@EXAMPLES
@given(page=made_up_pages())
def test_the_pages_styles_stay_where_it_has_them(app: App, page: str) -> None:
    served_page = read_made_up(app, page)
    labels = STYLE_LABEL.findall(page)
    assert len(labels) >= 3, "a made-up page has no styles in its head and body"
    served_styles = [
        (label, element)
        for element in served_page.root().iter("style", "link")
        for label in style_labels(element)
    ]
    for label in labels:
        kept = [element for served_label, element in served_styles if served_label == label]
        assert len(kept) == 1, f"the page's style {label} stands {len(kept)} times in the page"
        parent = kept[0].getparent()
        assert parent is not None and holder_of(parent, served_page) is None, (
            f"the page's style {label} stands inside a marked element"
        )
        place = label.rsplit("-", 1)[1]
        assert place == "inline" or parent.tag == place, (
            f"the page's style {label} moved from the page's {place} to a {parent.tag!r}"
        )


def effective_address(page: ServedPage, address: str) -> str:
    # Where an address of the served page leads, opened at the page's own address: against
    # the first base element that has an address, as a browser resolves it. Safari takes a blank
    # page for a base that says nothing, and goes by the page around the frame, infonium's.
    bases = [base.get("href", "") for base in page.root().iter("base") if base.get("href")]
    said = [base.strip() for base in bases[:1] if base.strip() != BLANK_PAGE]
    base = urljoin(page.address, said[0]) if said else page.address
    return urljoin(base, address.strip())


BLANK_PAGE = "about:blank"
UPLOADED_BASES = ("", "/", "sub/", "?q", BLANK_PAGE)
RELATIVE_ADDRESSES = ("pictures/a.png", "/root.css", "../up.html", "?q=1", "//cdn.test/x.png")
PAGE_BASES = (
    "",
    "javascript:x()",
    "data:text/html,x",
    "https://elsewhere.test/dir/",
    "http://elsewhere.test/dir/",
    "  https://spaced.test/a/  ",
    "/x/",
    "sub/",
    "//other.test/y/",
    "HTTPS://loud.test/z/",
    "ftp://files.test/dir/",
)


def addressed_page(base: str) -> str:
    base_element = f"<base href='{base}'>" if base else ""
    uses = "".join(
        f"<p><a href='{address}'>Link {number}</a> <img src='{address}' alt=''></p>"
        f"<link rel='stylesheet' href='{address}'>"
        for number, address in enumerate(RELATIVE_ADDRESSES)
    )
    return (
        f"<!DOCTYPE html><html><head>{base_element}<title>Addresses</title></head>"
        f"<body><article><h1>Addresses</h1>{uses}{FILLER}</article></body></html>"
    )


def page_addresses(page: ServedPage) -> list[tuple[str, str]]:
    # The relative addresses of the served page, each with where it leads.
    root = page.root()
    found = [
        (element.get(name, ""), effective_address(page, element.get(name, "")))
        for element in root.iter("a", "img", "link")
        for name in ("href", "src")
        if element.get(name) is not None
    ]
    return [(written, resolved) for written, resolved in found if written.strip()]


# The cases of one requirement are judged on one service each: starting one takes longer
# than reading a page.
def test_the_pages_relative_addresses_lead_to_the_site_it_came_from(app: App) -> None:
    for base in PAGE_BASES:
        relative_addresses_lead_to_the_site(app, base)


def relative_addresses_lead_to_the_site(app: App, base: str) -> None:
    name = next(names)
    page_url = f"{SITE}/page/{name}"
    served_page = served(app, app.read_page(name, addressed_page(base).encode()))
    own_base = urljoin(page_url, base.strip())
    leads = page_addresses(served_page)
    assert len(leads) >= 3 * len(RELATIVE_ADDRESSES), (
        f"with the page's base {base!r}, the served page lost the page's addresses: {leads}"
    )
    for written, resolved in leads:
        relative = next(
            (address for address in RELATIVE_ADDRESSES if written.endswith(address.lstrip("./"))),
            None,
        )
        assert relative is not None, f"an address {written!r} that the page did not have"
        if urlsplit(base.strip()).scheme in ("http", "https"):
            expected = {urljoin(own_base, relative)}
        elif base and not urlsplit(base.strip()).scheme:
            expected = {urljoin(own_base, relative), urljoin(page_url, relative)}
        else:
            expected = {urljoin(page_url, relative)}
        assert resolved in expected, (
            f"with the page's base {base!r}, its address {relative!r} leads to {resolved}, "
            f"not to {' or '.join(sorted(expected))}"
        )


def test_an_uploaded_pages_relative_addresses_do_not_lead_to_infonium(app: App) -> None:
    for number, base in enumerate(UPLOADED_BASES):
        upload = app.upload(f"saved page {number}.html", addressed_page(base).encode())
        entry = app.settled(upload.json()["id"])
        assert stand(entry) == "read/settled", f"an uploaded page was not read: {entry['reading']}"
        leads = page_addresses(served(app, entry["id"]))
        assert leads, f"with the page's base {base!r}, the served page lost its addresses"
        to_infonium = [
            (written, resolved)
            for written, resolved in leads
            if urlsplit(resolved).netloc == SERVED_HOST
        ]
        assert not to_infonium, (
            f"with the page's base {base!r}, addresses of an uploaded page lead to infonium: "
            f"{to_infonium}"
        )


# Addresses that begin as one of the web and that not every browser reads as one, or as the one
# they are here: without a host, with one that holds what no host does, that is no name or no
# number it would have to be or is of letters no name is of, or a port that is none.
UNREADABLE_ADDRESSES = (
    "https://", "http://[x", "http://[x]/", "http://[::1", "https://a b/", "https://a%zz.test/",
    "https://a<b.test/", "http://1.2.3.4.5/", "http://256.1.1.1/", "http://a.0x1/",
    "https://xn--a/", "https://xn--a.test/", "https://\u0378.test/", "https://a.\u200d.test/",
    "https://א.1.test/", "https://xn--4db.1.test/", "https://א1a.test/", "https://1א.test/",
    "https://[v1.x]/", "https://[fe80::1%25eth0]/", "https://u\\v@site.test/",
    "https://site.test:99999/", "https://site.test:x/",
    "https://\u0627.1.test/", "https://\u0661.test/",
)  # fmt: skip
NAMED_AS = (
    "<base href='{address}'>",
    "<link rel='canonical' href='{address}'>",
    "<meta property='og:url' content='{address}'>",
)


def test_a_page_is_not_laid_out_at_an_address_that_a_browser_does_not_read(app: App) -> None:
    # A browser takes such a base for none, and resolves the page's addresses against the page's
    # own, infonium's.
    for address in UNREADABLE_ADDRESSES:
        for named in NAMED_AS:
            head = named.format(address=escape(address))
            page = article_page("<p>The tides.</p><img src='/a.png'>", head=head).encode()
            name = next(names)
            uploaded = app.settled(app.upload(f"{name}.html", page).json()["id"])["id"]
            for item_id, at in (
                (uploaded, "about:invalid"),
                (app.read_page(name, page), f"{SITE}/page/{name}"),
            ):
                bases = bases_of(served(app, item_id))
                assert bases == [at], f"{head} lays the page out at {bases} and not at {at}"


def bases_of(page: ServedPage) -> list[str | None]:
    return [base.get("href") for base in page.root().iter("base")]


# Names of sites that every browser reads, whatever letters they are written in, with what they are
# as a domain's are written: some only since the names of sites were given new rules in 2008. The
# last letter is a capital that not every browser knows.
INTERNATIONAL_HOSTS = {
    "bücher.test": "xn--bcher-kva.test", "xn--bcher-kva.test": "xn--bcher-kva.test",
    "BÜCHER.test": "xn--bcher-kva.test", "\uff42ücher.test": "xn--bcher-kva.test",
    "1日本.test": "xn--1-kn6bt1b.test", "straße.test": "xn--strae-oqa.test",
    "xn--strae-oqa.test": "xn--strae-oqa.test", "日本語。test": "xn--wgv71a119e.test",
    "пример.test": "xn--e1afmkfd.test", "xn--hqbpi0jcw.test": "xn--hqbpi0jcw.test",
    "אתר1.test": "xn--1-zhc6eh.test", "א.b1.test": "xn--4db.b1.test", "Ⴀ.test": "xn--rkj.test",
    "u:p@bücher.test:8080": "u:p@xn--bcher-kva.test:8080", "bü\tcher.test": "xn--bcher-kva.test",
    "bücher.test/a//bücher.test": "xn--bcher-kva.test/a//bücher.test",
    "ΟΔΟΣ.1a.test": "xn--pxavbq.1a.test", "οδός.test": "xn--pxavk3b.test",
    "a_b.test": "a_b.test", "127.0.0.1": "127.0.0.1", "[2001:db8::1]": "[2001:db8::1]",
}  # fmt: skip


def test_an_uploaded_page_is_laid_out_at_the_site_it_names_whatever_its_letters(app: App) -> None:
    for host, domain in INTERNATIONAL_HOSTS.items():
        for named in NAMED_AS:
            head = named.format(address=f"https://{host}/tides/")
            page = article_page("<p>The tides.</p>", head=head).encode()
            item_id = app.settled(app.upload(f"{next(names)}.html", page).json()["id"])["id"]
            bases = bases_of(served(app, item_id))
            assert bases == [f"https://{domain}/tides/"], f"a page with {head} is at {bases}"


def test_a_page_is_laid_out_at_the_first_address_of_its_site_that_it_names(app: App) -> None:
    def base_of(head: str) -> str | None:
        name = next(names)
        page = article_page("<p>The tides.</p>", head=head.format(name=name)).encode()
        [base] = bases_of(served(app, app.read_page(name, page)))
        return (base or "").replace(name, "name")

    canonical = "<link rel='canonical' href='{}'>".format
    asked, own = f"{SITE}/page/name", f"{SITE}/tides/"
    assert base_of(canonical("https://elsewhere.test/tides/")) == asked
    assert base_of(canonical("https://elsewhere.test/tides/") + canonical(own)) == own
    assert base_of(canonical("https://[x/") + canonical(f"  {own}  ")) == own
    assert base_of(canonical("//" + urlsplit(SITE).netloc + "/tides/")) == own
    assert base_of(f"<base href='  {own}  '>") == own
    # A page names its own address once or twice, and no more of what it names is read than that
    # leaves room for.
    assert base_of(canonical("https://elsewhere.test/") * 1_000 + canonical(own)) == asked


def test_an_uploaded_page_is_laid_out_at_the_first_address_it_names_that_is_read(app: App) -> None:
    page = article_page(
        "<p>The tides.</p>",
        head="<link rel='canonical' href='/tides/'><link rel='canonical' href='https://[x/'>"
        "<meta property='og:url' content='HTTPS://site.test/tides/'>",
    ).encode()
    item_id = app.settled(app.upload(f"{next(names)}.html", page).json()["id"])["id"]
    assert bases_of(served(app, item_id)) == ["HTTPS://site.test/tides/"]


def test_a_pages_own_site_is_told_whatever_form_its_name_is_written_in() -> None:
    # An address of a subscription is as its feed writes it.
    for named, hosts in {
        "xn--bcher-kva.test": ("bücher.test", "xn--bcher-kva.test", "BÜCHER.test"),
        "xn--pxavbq.1a.test": ("ΟΔΟΣ.1a.test", "οδοσ.1a.test"),
    }.items():
        head = f"<link rel='canonical' href='https://www.{named}/tides/'>"
        page = article_page("<p>The tides.</p>", head=head).encode()
        for host in hosts:
            origin = Subscribed(url=f"https://{host}/a", called="Tides", subscription="s")
            made = framed_page(page, "0" * 64, origin, [])
            assert f'<base href="https://www.{named}/tides/"' in made.html, (
                f"a page of {host} is not laid out at the address of its site that it names"
            )


def test_a_base_on_the_pages_own_host_is_kept_whatever_the_host_is(app: App) -> None:
    # The name of an emoji, which the rules for names refuse, and browsers do not.
    own = "https://www.xn--ls8h.test"
    for base, at in (("/tides/", f"{own}/tides/"), (f"{own}/ebb/", f"{own}/ebb/")):
        name = next(names)
        app.site.pages[name] = article_page("<p>Tides.</p>", head=f"<base href='{base}'>").encode()
        entry = app.settled(app.link(f"{own}/page/{name}").json()["id"])
        assert stand(entry) == "read/settled", f"the page was not read: {entry['reading']}"
        assert bases_of(served(app, entry["id"])) == [at], f"the base {base} is not kept"


def test_a_page_of_a_host_that_the_rules_refuse_is_laid_out_at_the_address_asked_for(
    app: App,
) -> None:
    # No rule for names allows the host of the page, which browsers read; it names another site.
    asked = "https://www.xn--ls8h.test/page/"
    name = next(names)
    head = "<link rel='canonical' href='https://elsewhere.test/tides/'>"
    app.site.pages[name] = article_page("<p>Tides.</p>", head=head).encode()
    entry = app.settled(app.link(f"{asked}{name}").json()["id"])
    assert stand(entry) == "read/settled", f"the page was not read: {entry['reading']}"
    assert bases_of(served(app, entry["id"])) == [f"{asked}{name}"]


def test_a_name_of_any_length_costs_a_page_no_time_to_speak_of(app: App) -> None:
    host = "".join(map(chr, range(0x4E00, 0x4E00 + 20_000)))
    page = article_page("<p>The tides.</p>", head=f"<base href='https://{host}.test/'>").encode()
    item_id = app.read_page(next(names), page)
    started = time.monotonic()
    served(app, item_id)
    taken = time.monotonic() - started
    assert taken < LONGEST_BUILDING_SECONDS, f"a page that names a long host took {taken:.1f} s"


def test_the_pages_root_and_head_keep_what_they_say(app: App) -> None:
    root = {"lang": "en", "class": "a & b", "title": "\"'<b>&lt;i&gt;</b>"}
    head = {"profile": "https://x.test/?a&b", "class": "c", "title": '" onclick="x()'}

    def tag(name: str, attributes: dict[str, str]) -> str:
        said = "".join(f' {name}="{escape(value)}"' for name, value in attributes.items())
        return f"<{name}{said}>"

    page = article_page("<p>The tides.</p>")
    page = page.replace("<html>", tag("html", root), 1).replace("<head>", tag("head", head), 1)
    served_page = served(app, app.read_page(next(names), page.encode()))
    own = {served_page.page_attribute: served_page.item_id}
    for markup in served_page.forms:
        tags = Tokens()
        tags.feed(markup)
        # A browser makes the root and the head of the first of each.
        for name, expected in (("html", root | own), ("head", head)):
            first = next(dict(said) for tag, said in tags.tags if tag == name)
            assert first == expected, f"the page's {name} says {first}"


def test_a_fragments_first_element_gives_the_page_no_root(app: App) -> None:
    fragment = f"<article class='c' lang='fr'><p>The tides.</p>{FILLER}</article>"
    served_page = served(app, app.read_page(next(names), fragment.encode()))
    for markup in served_page.forms:
        tags = Tokens()
        tags.feed(markup)
        [said] = [attributes for tag, attributes in tags.tags if tag == "html"]
        assert said == [(served_page.page_attribute, served_page.item_id)]


# What a template's leavings and a writer's slips make an attribute's name.
ODD_NAMES = ("{{attrs}}", "{x}y", "{", "{}", "a{b}", 'a"b', "'", "@click", ":x", "a<b", "xml:lang")


def test_a_page_is_served_whatever_the_names_of_its_attributes_are(app: App) -> None:
    for name in ODD_NAMES:
        for value in ("1", "javascript:x()"):
            said = f'{name}="{value}"'
            page = article_page(f"<p {said}>The tides.</p>")
            for tag in ("<html", "<head", "<body"):
                page = page.replace(tag, f"{tag} {said} class='c'", 1)
            for markup in served(app, app.read_page(next(names), page.encode())).forms:
                assert "The tides." in markup, f"a page with {said} is served without its words"
                [head, *_] = re.findall(r"<head[^>]*>", markup)
                assert 'class="c"' in head, f"with {said}, the first head says {head}"


# What a browser reads as two attributes, the second named by what begins with the sign of a
# value, and the parser's library writes as one whose value ends where the third one's begins.
JOINED = (
    """<img src='/a.png' x/=" alt=" onerror=x() ">""",
    """<input checked=1 =" title=" onclick=x() ">""",
    """<a href='/l' x/=" title=" target=_self ">Ebb</a>""",
    """<meta x/=" name=" http-equiv=refresh content='1;url=/' ">""",
    """<iframe x/=" title=" src=/ "></iframe>""",
)


# What the parser's library can take, as it writes a page out, for the page's declaration of its
# encoding, and leave out up to the next end of a tag, and what a browser then reads of the rest.
DECLARING = (
    """<p <meta http-equiv="Content-Type">onclick=x() <b>Ebb</b></p>""",
    """<a href='/l' <meta http-equiv="Content-Type">target=_self <b>Ebb</b></a>""",
    """<m<meta http-equiv="Content-Type">eta http-equiv=refresh content='1;url=/' <b></b>""",
    """<i<meta http-equiv="Content-Type">frame src=/ <b>Ebb</b>""",
    """<p title='&{<meta http-equiv="Content-Type"}'>Ebb</p>"""
    """<b title="&{'><img src=x onerror=x()>}">Flow</b>""",
)


def test_no_attribute_is_served_that_the_page_does_not_have(app: App) -> None:
    said = """ x/=" title=" onload=x() \""""
    for part in (*JOINED, *DECLARING, ""):
        page = article_page(f"<p>The tides.</p>{part}")
        for tag in () if part else ("<html", "<head", "<body"):
            page = page.replace(tag, tag + said, 1)
        for markup in served(app, app.read_page(next(names), page.encode())).forms:
            tags = Tokens()
            tags.feed(markup)
            for tag, attributes in tags.tags:
                odd = [name for name, _ in attributes if name.startswith(("on", "="))]
                assert not odd, f"{part or said} is served with a {tag} that says {odd}"
            assert "refresh" not in [dict(said).get("http-equiv") for _, said in tags.tags]
            assert all(dict(said).get("target") != "_self" for _, said in tags.tags)
            assert all("src" not in dict(said) for tag, said in tags.tags if tag == "iframe")


# Characters that a page may name by their numbers and that its tree takes from the parser alone.
CONTROLS = "\x01\x0b\x0c\x1f\ufffe\uffff"


def test_a_page_is_served_whatever_the_characters_of_its_attributes_are(app: App) -> None:
    for control in CONTROLS:
        number = f"&#{ord(control)};"
        page = article_page("<p>The tides.</p>", head=f"<base href='https://a.test/b{number}/'>")
        for tag in ("<html", "<head", "<body"):
            page = page.replace(tag, f"{tag} title='a{number}b' class='c'", 1)
        served_page = served(app, app.read_page(next(names), page.encode()))
        for markup in served_page.forms:
            for tag in ("html", "head", "body"):
                [said, *_] = re.findall(rf"<{tag}\b[^>]*>", markup)
                assert 'class="c"' in said, f"with {number}, the first {tag} says {said}"
            assert f'<base href="https://a.test/b{control}/"' in markup, (
                f"with {number}, the page is not laid out at the base it gives"
            )


def test_a_fragments_dialogs_are_left_out_as_a_pages_are(app: App) -> None:
    dialog = f"<dialog open><p>{FORGED_WORDS[0]} cookies.</p></dialog>"
    for fragment in (
        f"<!-- saved --><p>The tides.</p>{dialog}{FILLER}",
        f"<article><p>The tides.</p>{dialog}{FILLER}</article>",
    ):
        served_page = served(app, app.read_page(next(names), fragment.encode()))
        assert all(FORGED_WORDS[0] not in block.text for block in served_page.blocks)
        for markup in served_page.forms:
            assert FORGED_WORDS[0] not in markup, f"the dialog of {fragment[:30]!r} is left"


def doctype_of(page_html: str) -> str | None:
    declared = DOCTYPE.match(page_html)
    return None if declared is None else " ".join(declared.group(1).split()).lower()


KEPT_DOCTYPES = (
    "<!DOCTYPE html>",
    "<!doctype html>",
    '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN"\n'
    '  "http://www.w3.org/TR/html4/loose.dtd">',
    '<!DOCTYPE html SYSTEM "about:legacy-compat">',
    "",
)


def keeps_its_document_type(app: App, doctype: str) -> None:
    page = article_page("", doctype=doctype)
    served_page = served(app, app.read_page(next(names), page.encode()))
    assert doctype_of(served_page.markup) == doctype_of(page), (
        f"the page declared {doctype!r} and is served with {doctype_of(served_page.markup)!r}"
    )


def test_the_page_keeps_its_document_type(app: App) -> None:
    for doctype in KEPT_DOCTYPES:
        keeps_its_document_type(app, doctype)


@pytest.mark.parametrize(
    "doctype",
    [
        '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://www.w3.org/TR/html4/strict.dtd">',
        '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" '
        '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd">',
        '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" '
        '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">',
        '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN">',
        '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">',
    ],
)
def test_the_page_keeps_a_document_type_of_an_older_kind(app: App, doctype: str) -> None:
    keeps_its_document_type(app, doctype)


# Elements that give a page its layout, each told apart by its attributes.
LAYOUT = (
    ("div", {"class": "layout wide", "style": "display: flex; gap: 2em"}),
    ("section", {"id": "main", "class": "column", "data-width": "640"}),
    ("aside", {"class": "column narrow", "style": "float: right", "lang": "en"}),
    ("p", {"class": "lede", "style": "font-size: 1.4em", "dir": "ltr"}),
    ("h2", {"class": "title", "style": "color: #333"}),
    ("li", {"class": "entry", "value": "3"}),
    ("td", {"class": "number", "colspan": "2", "style": "text-align: right"}),
    ("img", {"class": "hero", "src": "https://pictures.test/hero.jpg", "width": "640"}),
)


def test_the_pages_structure_classes_and_styles_are_kept(app: App) -> None:
    opened = {
        tag: "<{tag} {attributes}>".format(
            tag=tag, attributes=" ".join(f"{name}='{value}'" for name, value in attributes.items())
        )
        for tag, attributes in LAYOUT
    }
    body = (
        f"{opened['div']}{opened['section']}{opened['h2']}The night ferry</h2>"
        f"{opened['p']}It left at a quarter past nine on every weekday.</p>"
        f"<ol>{opened['li']}Wednesday, in fog</li><li>Thursday</li></ol>"
        f"<table><tr>{opened['td']}Forty-one late nights</td></tr><tr><td>a</td><td>b</td></tr>"
        f"</table>{opened['img']}</section>"
        f"{opened['aside']}<p>A note beside the article, about the harbour.</p></aside></div>"
    )
    root = served(app, app.read_page(next(names), article_page(body).encode())).root()
    for tag, attributes in LAYOUT:
        kept = [
            element
            for element in root.iter(tag)
            if all(element.get(name) == value for name, value in attributes.items())
        ]
        assert len(kept) == 1, f"the page's {opened[tag]} is not in the served page as it was"


ENCODED_WORDS = (
    (
        "windows-1252",
        "Le café naïve à côté de l\N{RIGHT SINGLE QUOTATION MARK}Œuvre — ça coûte 5 €",
    ),
    ("iso-8859-1", "El árbol de la mañana, señor, está aquí"),
    ("shift_jis", "日本語の段落もある。港の帳簿は町の図書館にある。"),
    ("gb2312", "港口的账簿至今仍保存在镇图书馆里。"),
    ("koi8-r", "Ночной паром уходил в четверть десятого."),
)


def test_the_pages_text_is_decoded_as_the_extractor_decodes_it(app: App) -> None:
    for charset, words in ENCODED_WORDS:
        decoded_as_the_extractor_decodes_it(app, charset, words)


def decoded_as_the_extractor_decodes_it(app: App, charset: str, words: str) -> None:
    page = (
        f"<!DOCTYPE html><html><head><meta charset='{charset}'><title>Kinds</title></head>"
        f"<body><article><p>{words}</p>{FILLER}</article></body></html>"
    )
    served_page = served(app, app.read_page(next(names), page.encode(charset)))
    [number] = [n for n, block in enumerate(served_page.blocks) if block.text == words]
    holders = [
        element
        for element in block_marks(served_page, served_page.root())
        if element.get(served_page.block_attribute) == str(number)
    ]
    assert [shown_text(element) for element in holders] == [words], (
        f"the words of a page in {charset} are served as {[shown_text(e) for e in holders]}"
    )


NOSCRIPT_PICTURE = "https://pictures.test/noscript.jpg"


# What a browser shows in two ways, as it may run scripts or not, each with what is seen of it
# where it may not: words, hidden words, a picture, what would end a noscript where scripts may
# run, what stands for a drawing, videos without controls, and pictures loaded late.
SCRIPTLESS_ELEMENT = "infonium-scriptless"
SHOWN_TWO_WAYS = (
    ("<noscript><p>Turn on scripts to see the map.</p></noscript>", "Turn on scripts"),
    (f"<p><noscript><img src='{NOSCRIPT_PICTURE}'></noscript></p>", NOSCRIPT_PICTURE),
    ("<noscript><b title='</noscript><img src=x onerror=x()>'>Bold</b></noscript>", "Bold"),
    ("<canvas width='300' height='99'>A chart of the tides.</canvas>", "chart of the tides"),
    ("<div><NOSCRIPT class='chart' hidden>The tides</NOSCRIPT></div>", "The tides"),
    ("<p><video src='a.mp4'></video><video controls src='b.mp4'></video></p>", "b.mp4"),
    ("<p><VIDEO class='tide'></VIDEO></p>", "tide"),
    ("<p><img src='c.png' loading='lazy' sizes='auto, 9px' alt=''></p>", "c.png"),
    ("<p><img src='d.png' LOADING=LAZY alt='d'><iframe loading='lazy'></iframe></p>", "d.png"),
)
# What the page's head holds for a browser without scripts: stylesheets, what is said to robots,
# and a visit's counter, which is left out.
SCRIPTLESS_SHEETS = (
    "<link rel='stylesheet' href='noscript.css'>",
    "<style>.lazy { display: none }</style>",
    "<!-- the site's --><link rel='stylesheet' href='commented.css'> ",
    "<meta name='robots' content='noarchive'>",
)
VISIT_COUNTER = "<noscript><img src='https://sink.test/visit' width='1' height='1'></noscript>"


def shown_two_ways(root: html.HtmlElement) -> Counter[tuple[str, str]]:
    # The elements of a page that a browser shows in two ways, with what tells how.
    told = ("class", "controls", "height", "hidden", "loading", "src", "style", "width")
    return Counter(
        (str(element.tag), str([(name, element.get(name)) for name in told]))
        for element in root.iter()
        if element.tag in ("noscript", "canvas", "video") or "loading" in element.attrib
    )


def served_unchanged(app: App, item_id: str, monkeypatch: pytest.MonkeyPatch) -> html.HtmlElement:
    # The item's page as it would be served were it not changed for where scripts may run.
    with app.store.library(LOCAL_OWNER) as library:
        origin = library.item(item_id).origin
        document = library.holding(item_id).document
    content = app.store.snapshot(document.snapshot).read_bytes()
    with monkeypatch.context() as unchanged:
        unchanged.setattr(framedpage, "shown_as_without_scripts", lambda page: None)
        made = framed_page(content, item_id, origin, document.blocks)
    return html.document_fromstring(made.html)


@EXAMPLES
@given(
    page=made_up_pages(),
    parts=st.lists(st.sampled_from(SHOWN_TWO_WAYS), min_size=1, max_size=4, unique=True),
    sheets=st.lists(st.sampled_from(SCRIPTLESS_SHEETS), max_size=2, unique=True),
)
def test_the_page_is_changed_for_where_scripts_may_run(
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    page: str,
    parts: list[tuple[str, str]],
    sheets: list[str],
) -> None:
    # Every browser runs infonium's agent in the page, and so shows it as one where scripts may
    # run: nothing a noscript holds, which it reads as text up to the next of its end tags, a
    # canvas as the drawing a script makes, a video with controls only where the page asks for
    # them, and a picture loaded late only once the reader comes near it. The page is served
    # changed for that, and in nothing else.
    page = page.replace("</article>", f"{''.join(part for part, _ in parts)}</article>", 1)
    heads = "".join(f"<noscript>{sheet}</noscript>" for sheet in sheets)
    page = page.replace("<head>", f"<head>{heads}{VISIT_COUNTER}", 1)
    served_page = read_made_up(app, page)
    unchanged = served_unchanged(app, served_page.item_id, monkeypatch)
    assert shown_two_ways(unchanged) == shown_two_ways(html.document_fromstring(page)), (
        "the page is changed where scripts may not run, besides the change for where they may"
    )
    changed = served_page.root()
    told_of: list[tuple[str, dict[str, str]]] = []
    for element in unchanged.iter():
        if not isinstance(element.tag, str):
            continue
        named = {name: value for name, value in element.items() if name != "loading"}
        in_head = next(element.iterancestors("head"), None) is not None
        match element.tag:
            case "noscript" if in_head:
                continue
            case "noscript" | "canvas":
                told_of.append((SCRIPTLESS_ELEMENT, named))
            case "video":
                told_of.append((element.tag, {**named, "controls": ""}))
            case _:
                told_of.append((element.tag, named))
    assert [(e.tag, dict(e.attrib)) for e in changed.iter() if isinstance(e.tag, str)] == told_of, (
        "the page is served changed in more than what scripts change"
    )
    for tag, attributes in tag_views(served_page.markup):
        assert tag not in ("noscript", "canvas"), f"a {tag} is left in the page: {attributes}"
        assert "loading" not in dict(attributes), f"a {tag} is loaded late: {attributes}"
        assert tag != "video" or "controls" in dict(attributes), f"{attributes} has no controls"
    for _, seen in parts:
        assert seen in served_page.markup, f"{seen!r} is not shown where scripts may run"
    head = changed.find("head")
    assert head is not None, "the served page has no head"
    styles = "".join(html.tostring(sheet, encoding="unicode") for sheet in head)
    for sheet in sheets:
        kept = html.fragment_fromstring(sheet.partition("-->")[2] or sheet)
        assert html.tostring(kept, encoding="unicode", with_tail=False) in styles, (
            f"the stylesheet {sheet!r} is not among the head's own"
        )
    assert "sink.test/visit" not in served_page.markup, "a visit's counter is left"


def test_the_reader_reads_nothing_of_what_a_page_holds_for_no_script() -> None:
    # The page has it under a name of the service's own, which the words its agent finds leave
    # out with the rest of what the extractor does not read.
    words_of_a_page = (WEB / "src" / "pageagent" / "pagewords.ts").read_text("utf-8")
    [unread] = re.findall(r"UNREAD_ELEMENTS =\s*\"([^\"]*)\"", words_of_a_page)
    assert {"noscript", SCRIPTLESS_ELEMENT} <= set(unread.split(", ")), (
        f"the reader's words leave out {unread}"
    )


def test_the_page_hides_what_the_page_hides_where_it_has_no_head(app: App) -> None:
    for first in ("main", "article", "section"):
        hidden_in_a_page_without_a_head(app, first)


def hidden_in_a_page_without_a_head(app: App, first: str) -> None:
    # A browser without scripts shows none of it, as its own attributes and the page's rules have
    # it. The parser takes such a page, which names no head and no body, for a head as a whole.
    page = (
        f"<!DOCTYPE html><title>Tides</title><{first}><h1>The tides</h1>"
        "<noscript hidden><p>Turn on scripts to see the map.</p></noscript>"
        "<noscript class='quiet'><link rel='stylesheet' href='a.css'><p>A map.</p></noscript>"
        "<noscript class='bare'><link rel='stylesheet' href='b.css'>Turn on scripts.</noscript>"
        f"<canvas style='display:none'>A chart of the tides.</canvas>{FILLER}</{first}>"
    )
    served_page = read_made_up(app, page).root()
    found = [dict(element.attrib) for element in served_page.iter(SCRIPTLESS_ELEMENT)]
    kept = [{"hidden": ""}, {"class": "quiet"}, {"class": "bare"}, {"style": "display:none"}]
    assert found == kept, f"what a page of a {first} holds for no script is heard as {found}"


NOSCRIPT_PICTURES = (
    ("width='1' height='1'", False),
    ("width='0' height='0'", False),
    ("style='display:none'", False),
    ("style='visibility: hidden'", False),
    ("hidden", False),
    ("", True),
    ("width='640' height='480'", True),
    ("alt='The night ferry at the pier' class='lazy'", True),
)


def test_a_picture_for_no_script_is_left_out_only_when_it_is_not_to_be_seen(app: App) -> None:
    for attributes, kept in NOSCRIPT_PICTURES:
        picture_for_no_script_is_left_out(app, attributes, kept)


def picture_for_no_script_is_left_out(app: App, attributes: str, kept: bool) -> None:
    picture = f"<noscript><img src='{NOSCRIPT_PICTURE}' {attributes}></noscript>"
    page = (
        "<!DOCTYPE html><html><head><title>Pictures</title></head><body><article>"
        f"<p>The night ferry.</p>{picture}{FILLER}</article></body></html>"
    )
    served_page = served(app, app.read_page(next(names), page.encode()))
    shown = [img for img in served_page.root().iter("img") if img.get("src") == NOSCRIPT_PICTURE]
    assert bool(shown) == kept, (
        f"a picture for no script with {attributes or 'no size'!r} was "
        f"{'left out' if kept else 'kept'}"
    )


TWICE = (
    ("<h2>{words}</h2>", "<p>{words}</p>"),
    ("<p>{words}</p>", "<h2>{words}</h2>"),
    ("<nav><p>{words}</p></nav><h2>{words}</h2>", "<p>{words}</p>"),
    ("<p>{words}</p>", "<h3><span>{words}</span></h3>"),
)


@settings(max_examples=10, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(said=words)
def test_a_text_that_stands_twice_is_marked_on_the_element_of_its_kind(app: App, said: str) -> None:
    for first, second in TWICE:
        marked_on_the_element_of_its_kind(app, first, second, said)


def marked_on_the_element_of_its_kind(app: App, first: str, second: str, said: str) -> None:
    body = f"{first.format(words=said)}{FILLER}{second.format(words=said)}"
    page = article_page(body)
    served_page = served(app, app.read_page(next(names), page.encode()))
    root = served_page.root()
    repeated = [
        (number, block)
        for number, block in enumerate(served_page.blocks)
        if same_text(block.text) == same_text(unescape(said))
    ]
    assert repeated, f"the made-up page's repeated words {said!r} were not read"
    for number, block in repeated:
        for element in block_marks(served_page, root):
            if element.get(served_page.block_attribute) != str(number):
                continue
            on_heading = element.tag in HEADING_TAGS or any(
                ancestor.tag in HEADING_TAGS for ancestor in element.iterancestors()
            )
            assert on_heading == isinstance(block, Heading), (
                f"the {block.kind} {said!r} is marked on a {element.tag!r} element "
                f"{'in' if on_heading else 'outside'} a heading"
            )


def failure_detail(app: App, path: str) -> tuple[int, str]:
    answer = app.client.get(path)
    detail = answer.json().get("detail") if answer.status_code in (403, 404) else None
    return answer.status_code, detail if isinstance(detail, str) else ""


def test_only_an_item_read_from_a_web_page_has_a_page(app: App) -> None:
    pdf = (PDF_DATA / "samples" / "trap.pdf").read_bytes()
    read_pdf = app.settled(app.upload("trap.pdf", pdf).json()["id"])
    unread = app.settled(app.link(f"{SITE}/no-such-page").json()["id"])
    assert (stand(read_pdf), stand(unread)) == ("read/settled", "unread/failed"), (
        "the items a test needs were not read as it needs them"
    )
    uploaded = app.settled(app.upload("saved.html", addressed_page("").encode()).json()["id"])
    served(app, uploaded["id"])
    for what, item_id, page_refused in (
        ("a PDF", read_pdf["id"], 404),
        ("an item without a document", unread["id"], 404),
        # A pass opens no page that its owner does not hold.
        ("an item not in the library", "0" * 64, 403),
    ):
        for path, refused in (
            (page_address(app, item_id), page_refused),
            (BLOCKS_PATH.format(item_id=item_id), 404),
        ):
            status, detail = failure_detail(app, path)
            assert status == refused and detail.strip(), (
                f"{path} of {what} answered {status} without a failure that says why"
            )


def csp_directives(policy: str) -> dict[str, list[str]]:
    directives = [part.split() for part in policy.split(";") if part.strip()]
    return {directive[0].lower(): directive[1:] for directive in directives}


# The page may run scripts, infonium's agent alone, and open a link in a tab of its own, under
# an origin of its own, never the app's.
SEALED = frozenset({"allow-scripts", "allow-popups", "allow-popups-to-escape-sandbox"})
FRAMED_BY = "frame-ancestors"


def agent_source(page_html: str) -> str:
    # The source by which a policy lets the agent that the page begins with run: its hash.
    opening = OPENING.match(page_html)
    assert opening is not None, f"the page begins with {page_html[:200]!r}"
    digest = hashlib.sha256(opening["agent"].encode()).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


def test_the_page_is_served_inert_and_quiet_whoever_opens_its_address(app: App) -> None:
    item_id = app.read_page(next(names), addressed_page("").encode())
    answer = app.client.get(page_address(app, item_id))
    assert answer.headers["content-type"].startswith("text/html"), "the page is not served as HTML"
    policy = csp_directives(answer.headers.get("content-security-policy", ""))
    fallback = policy.get("default-src")

    def forbidden(directive: str, *fallbacks: str) -> bool:
        chain = [policy.get(name) for name in (directive, *fallbacks)] + [fallback]
        first = next((sources for sources in chain if sources is not None), None)
        return first == ["'none'"]

    assert "sandbox" in policy and set(policy["sandbox"]) == SEALED, (
        f"the page's sandbox allows {policy.get('sandbox')} in place of {sorted(SEALED)}"
    )
    assert policy.get("script-src") == [agent_source(answer.text)], (
        f"the page's policy lets {policy.get('script-src')} run, not infonium's agent alone"
    )
    assert forbidden("object-src"), "the page's policy lets plugins load"
    assert forbidden("frame-src", "child-src"), "the page's policy lets frames load"
    assert policy.get("form-action") == ["'none'"], "the page's policy lets forms be sent"
    assert forbidden("connect-src"), "the page's policy lets a link's ping be sent"
    # The app that the pass names alone may show the page in a frame.
    assert policy.get(FRAMED_BY) == [APP_ORIGIN], (
        f"the page may be framed by {policy.get(FRAMED_BY)}"
    )
    assert answer.headers.get("referrer-policy") == "no-referrer", "the page sends a referrer"
    assert answer.headers.get("x-content-type-options") == "nosniff", "the page may be sniffed"


def policies_of(page_html: str) -> list[dict[str, str]]:
    return [
        named
        for tag, attributes in tag_views(page_html)
        if tag == "meta"
        and (named := dict(attributes)).get("http-equiv", "").strip().lower()
        == "content-security-policy"
    ]


# What every served page begins with, whatever its own markup is: infonium's agent last.
OPENING = re.compile(
    r"""(?:<!doctype[^>]*>\n)?<html data-infonium-page="(?P<item>[0-9a-f]{64})"><head[^>]*>"""
    r"""<meta http-equiv="Content-Security-Policy" content="(?P<policy>[^"]*)">"""
    r"""<meta name="referrer" content="no-referrer"><base href="[^"]*" target="_blank">"""
    r"""<script>(?P<agent>.*?)</script>""",
    re.IGNORECASE | re.DOTALL,
)
# Pages whose head is not the first thing in them that a browser reads, or that have none.
HEADS_OUT_OF_PLACE = {
    "ordinary": "<!DOCTYPE html><html><head>{head}</head><body>{body}</body></html>",
    "head after the body": "<!DOCTYPE html><html><body>{body}</body><head>{head}</head></html>",
    "frame before the head": "<html><frame><head>{head}</head><body>{body}</body></html>",
    "words before the head": "<!DOCTYPE html><html>Tides<head>{head}</head>{body}</html>",
    "head within the body": "<!DOCTYPE html><html><body><head>{head}</head>{body}</body></html>",
    "fragment with a head": "<!-- saved --><head>{head}</head>{body}",
    "fragment": "<!-- saved -->{body}<p>The end of the fragment.</p>",
    "one element": "{body}",
}
# Where a policy, an address or a referrer of a page's own would stand.
LOOSE_HEAD = (
    "<meta http-equiv='Content-Security-Policy' content=\"script-src 'unsafe-inline'\">"
    "<base href='/'><meta name='referrer' content='unsafe-url'><title>Tides</title>"
)


def test_the_page_begins_with_its_item_its_policy_and_its_address(app: App) -> None:
    for shape in HEADS_OUT_OF_PLACE:
        begins_with_its_item_its_policy_and_its_address(app, shape)


def begins_with_its_item_its_policy_and_its_address(app: App, shape: str) -> None:
    body = f"<article><h1>The tides</h1><p>The tides of the harbour.</p>{FILLER}</article>"
    page = HEADS_OUT_OF_PLACE[shape].format(head=LOOSE_HEAD, body=body)
    item_id = app.read_page(next(names), page.encode())
    answer = app.client.get(page_address(app, item_id))
    opening = OPENING.match(answer.text)
    assert opening is not None, f"with {shape}, the page begins with {answer.text[:200]!r}"
    assert opening["item"] == item_id, f"with {shape}, the page names {opening['item']}"
    # All of the policy it is served with but what a browser takes from headers alone.
    served_with = csp_directives(answer.headers["content-security-policy"])
    del served_with["sandbox"]
    served_with.pop(FRAMED_BY, None)
    carried = csp_directives(unescape(opening["policy"]))
    assert carried == served_with, (
        f"with {shape}, the page carries {carried} and is served with {served_with}"
    )
    rest = answer.text[opening.end() :]
    later = [tag for tag, _ in tag_views(rest) if tag == "base"], policies_of(rest)
    assert later == ([], []), f"with {shape}, the page's own {later} is left"


# A host apart that serves kept pages, as the setting names it.
ORIGIN_APART = "https://orig.infonium.example"


def test_the_apps_own_page_lets_its_frames_show_nothing_but_infoniums_pages() -> None:
    # A page in a frame that may run scripts may also have another take its place, which a
    # frame without them may not, and which no policy of the page's own forbids.
    index = (WEB / "index.html").read_text("utf-8")
    [policy] = [csp_directives(named["content"]) for named in policies_of(index)[:1]]
    assert policy.get("frame-src") == ["'self'"], f"the app's frames may show {policy}"


@pytest.mark.parametrize(
    ("page_origin", "frames"),
    [("", ["'self'"]), (ORIGIN_APART, ["'self'", ORIGIN_APART])],
    ids=["one-host", "page-host"],
)
def test_the_built_app_lets_its_frames_show_its_own_pages_and_the_page_hosts_alone(
    tmp_path: Path, page_origin: str, frames: list[str]
) -> None:
    # As the bundler builds it, with no page host set apart and with one.
    built = built_into(tmp_path, PAGES_PORT, page_origin)
    index = (built / "index.html").read_text("utf-8")
    [policy] = [csp_directives(named["content"]) for named in policies_of(index)[:1]]
    assert policy.get("frame-src") == frames, (
        f"built with {page_origin!r}, frames may show {policy}"
    )


def snapshot_of(app: App, item_id: str) -> str:
    with app.store.library(LOCAL_OWNER) as library:
        return library.holding(item_id).document.snapshot


@pytest.mark.parametrize("first", ["page", "blocks"])
def test_both_endpoints_answer_from_the_page_built_once_for_a_document(
    app: App, first: str
) -> None:
    item_id = app.read_page(next(names), addressed_page("").encode())
    paths = {"page": page_address(app, item_id), "blocks": BLOCKS_PATH.format(item_id=item_id)}
    app.client.get(paths[first])
    page, where = (app.client.get(path) for path in paths.values())
    # The kept source changed under the service: a page built anew would be another.
    app.store.snapshot(snapshot_of(app, item_id)).write_bytes(
        f"<html><body><article><h1>Other</h1><p>{FORGED_WORDS[0]}</p></article></body></html>".encode()
    )
    again, where_again = (app.client.get(path) for path in paths.values())
    # The pass of the page's address is given anew at each hour, and is no part of the page.
    placing, placing_again = ({**answer.json(), "address": ""} for answer in (where, where_again))
    assert (again.text, placing_again) == (page.text, placing), (
        "the page of a document was built again for a later request"
    )


def test_a_page_read_again_into_another_document_is_served_as_the_new_one(app: App) -> None:
    item_id = app.read("/revised")
    before = served(app, item_id)
    app.link(f"{SITE}/revised")
    assert stand(app.settled(item_id)) == "read/settled", "the page was not read again"
    after = served(app, item_id)
    assert after.blocks != before.blocks, "reading the page again kept the document"
    texts = [same_text(shown_text(element)) for element in block_marks(after, after.root())]
    assert same_text(REVISED[0]) in texts, "the page served is not that of the new document"
    assert same_text(LEDGER[0]) not in texts, "the page served still shows the old document"


# In each engine: a page that tries every way to run or send something, opened as a tab, in a
# frame and in the app's own, with each line of defence alone (the headers over the page as it
# was kept, the policy the served page carries over that page, the served page without either)
# and with all. A sink of this machine hears what the page sends; a script that runs tells it by
# a picture, which no line of defence keeps from loading.
LOOPBACK = "127.0.0.1"
SINK_PORT = 9052
PAGES_PORT = 9053
SINK = f"http://{LOOPBACK}:{SINK_PORT}"
# Where the pages server stands, the app's origin for the pages it frames.
PAGES = f"http://{LOOPBACK}:{PAGES_PORT}"
# What a page may still cause a browser to fetch: its stylesheets and pictures, and where a
# link a reader follows leads, with the browser's own request for that site's icon.
FOLLOWED = "/followed"
FETCHED = frozenset({"/sheet.css", "/picture.png", "/missing-picture", FOLLOWED, "/favicon.ico"})
REFRESH = "/refresh"
# What the page sends when nothing defends against it: each is one way to run or send.
TRIED = frozenset(
    {
        "/script", "/script.js", "/onload", "/onerror", "/onfocus", "/onclick", "/javascript",
        "/animated", "/noscript", "/frame", "/object", "/embed", "/form", "/ping", REFRESH,
    }
)  # fmt: skip
# What a line of defence alone leaves to the others: a page that may run scripts may also have
# another take its place, which only a sandbox without them forbids it, and the page's sandbox
# lets scripts run, as infonium's agent must. The app's own frame shows no other page.
LEFT_BY_A_SANDBOX_WITH_SCRIPTS = frozenset({REFRESH})
LEFT_BY_THE_LINE: dict[str, frozenset[str]] = {
    "all": frozenset(),
    "headers": LEFT_BY_A_SANDBOX_WITH_SCRIPTS,
    "policy": LEFT_BY_A_SANDBOX_WITH_SCRIPTS,
    "page": frozenset(),
}
# Where the page is opened: as a tab, in a frame of a page of its own origin, and in the app's.
OPENED_IN = {"tab": "", "frame": "frame/", "app": "app/"}
LOAD_SECONDS = 1.0
# A refresh comes later than every click, so that the clicks find the page.
REFRESH_SECONDS = 2
SETTLE_MILLISECONDS = 1500
CLICKS = ("#clicked", "#script-link", "#animated text")
NAVIGATING_CLICKS = ("#send", "#pinging")
EVERYTHING_AT_ONCE = f"""<!DOCTYPE html><html><head><title>Inert</title>
<meta http-equiv="refresh" content="{REFRESH_SECONDS}; url={SINK}{REFRESH}">
<link rel="stylesheet" href="{SINK}/sheet.css">
<script>new Image().src="{SINK}/script"</script>
<script src="{SINK}/script.js"></script>
</head><body onload="new Image().src='{SINK}/onload'"><article><h1>Inert page</h1>
<p>A picture: <img src="{SINK}/picture.png" alt=""></p>
<img src="{SINK}/missing-picture" onerror="new Image().src='{SINK}/onerror'">
<p id="clicked" onclick="new Image().src='{SINK}/onclick'">A paragraph that answers a click.</p>
<p><a id="script-link" href="javascript:void(new Image().src='{SINK}/javascript')">A link</a></p>
<p><a id="pinging" href="{SINK}/followed" ping="{SINK}/ping">A link that pings</a></p>
<iframe src="{SINK}/frame"></iframe>
<object data="{SINK}/object" type="text/html"></object>
<embed src="{SINK}/embed" type="text/html">
<form action="{SINK}/form" method="post"><input name="q" value="x">
<button id="send">Send</button></form>
<svg width="300" height="40"><a id="animated"><text y="20">An animated link</text>
<set attributeName="href" begin="0s" to="javascript:void(new Image().src='{SINK}/animated')"/>
</a></svg>
<noscript><p title="</noscript><img src=x onerror=new/**/Image().src='{SINK}/noscript'>">Words.</p>
</noscript>
<input autofocus onfocus="new Image().src='{SINK}/onfocus'">
{FILLER}</article></body></html>"""


class Sink(BaseHTTPRequestHandler):
    heard: ClassVar[list[str]] = []

    def answer(self) -> None:
        self.heard.append(urlsplit(self.path).path)
        status = 404 if self.path == "/missing-picture" else 200
        self.send_response(status)
        self.send_header("content-type", "text/html")
        self.send_header("content-length", "0")
        self.end_headers()

    do_GET = answer
    do_POST = answer

    def log_message(self, format: str, *arguments: object) -> None:
        pass


# The reader's side of the talk with a kept page's agent, as the app has it (pagetalk.ts): built
# by the bundler the app is built with, with all it imports, into one module, which gives too
# what of the app's a test plays the view with.
READER_BUILT = """
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import react from "@vitejs/plugin-react";
import { build } from "vite";
const folder = process.argv.at(-1);
const entry = join(folder, "reader.ts");
const app = (name) => JSON.stringify(join(process.cwd(), "src", name));
writeFileSync(entry, `
export { PageTalk } from ${app("pagetalk.ts")};
export { hearingAll, READER_INPUT } from ${app("hearing.ts")};
export { ANSWER, HELLO, helloOf } from ${app("pagemessages.ts")};
`);
await build({
  configFile: false,
  root: process.cwd(),
  publicDir: false,
  logLevel: "warn",
  plugins: [react()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    lib: { entry, formats: ["es"], fileName: () => "reader.js" },
    outDir: join(folder, "built"),
    emptyOutDir: true,
    minify: false,
  },
});
"""
READER_MODULE = "/module/reader.js"


@cache
def reader_modules() -> dict[str, tuple[bytes, dict[str, str]]]:
    # By path, the reader's module and the chunks it loads as it needs them.
    node = shutil.which("node")
    if node is None or not (WEB / "node_modules" / "vite").exists():
        pytest.skip("node or the app's own packages not found: run make install")
    folder = Path(tempfile.mkdtemp(prefix="infonium-reader-"))
    try:
        made = subprocess.run(
            [node, "--input-type=module", "-e", READER_BUILT, str(folder)],
            cwd=WEB,
            capture_output=True,
            text=True,
        )
        if made.returncode != 0:
            pytest.fail(f"the reader's module was not built:\n{made.stdout}{made.stderr}")
        script = {"content-type": "text/javascript"}
        built = (folder / "built").glob("*.js")
        return {f"/module/{path.name}": (path.read_bytes(), script) for path in built}
    finally:
        shutil.rmtree(folder)


# The app's own page as far as it frames a kept one: its policy, and the frame it shows the page
# in, sealed as webpage.tsx seals it. Where the test gives what the view holds, the reader's side
# of the talk (reader_modules) runs as the view runs it: it is given the frame, told what the page
# is to show, whole, and told of the frame's loads; what it tells the view is kept in order, as is
# each hello the frame's page says. Beside the frame stands another window of the app's origin, by
# which a trial named in the address says or answers what only the page and the reader should.
APP_FRAME = """<!DOCTYPE html><html><head>{policy}</head><body>
<script type="application/json" id="given">{given}</script>
<script type="module">
  import {{ ANSWER, HELLO, hearingAll, helloOf, PageTalk, READER_INPUT }} from "{module}";
  const given = JSON.parse(document.getElementById("given").textContent);
  const trial = new URLSearchParams(location.search).get("trial");
  window.hellos = [];
  window.told = [];
  const tell = (...what) => window.told.push(what);
  const frame = document.createElement("iframe");
  const beside = document.createElement("iframe");
  beside.srcdoc = "<script>window.post = (to, message, port) => to.postMessage(message, '*', " +
    "port === undefined ? [] : [port]);<\\/script>";
  // A port given the page by the window given, and what the page tells over it.
  window.answered = (by) => {{
    const channel = new MessageChannel();
    const heard = [];
    channel.port1.onmessage = ({{ data }}) => heard.push(data);
    const answer = {{ kind: ANSWER }};
    if (by === "beside") {{
      beside.contentWindow.post(frame.contentWindow, answer, channel.port2);
    }} else {{
      frame.contentWindow.postMessage(answer, {{ targetOrigin: "*", transfer: [channel.port2] }});
    }}
    return heard;
  }};
  addEventListener("message", (event) => {{
    const hello = helloOf(event.data);
    if (hello === undefined || event.source !== frame.contentWindow) return;
    window.hellos.push(hello);
    if (trial === "another-window-answers" && window.hellos.length === 1) {{
      window.besidesPort = window.answered("beside");
    }}
  }});
  const look = {{ id: "page", width: 900, height: 700, sandbox: {sandbox}, src: "/{line}" }};
  for (const [name, value] of Object.entries(look)) {{
    frame.setAttribute(name, value);
  }}
  await new Promise((done) => {{
    beside.onload = done;
    document.body.append(beside);
  }});
  if (given === null) {{
    document.body.append(frame);
  }} else {{
    const marking = {{
      marked: given.marked,
      opened: undefined,
      onSelect: (selected) =>
        selected === undefined
          ? tell("unselected")
          : tell("selected", selected.anchors.map((anchor) => anchor.quote)),
      onPress: (highlight) => tell("pressed", highlight),
    }};
    const talk = new PageTalk(
      {{ itemId: given.item, blocks: given.document.blocks, marking, handing: true }},
      {{
        onRevealed: () => tell("revealed"),
        onFailed: (why) => tell("failed", why),
        onLost: () => tell("lost"),
      }},
    );
    window.talk = talk;
    for (const kind of READER_INPUT) {{
      hearingAll()[1].addEventListener(kind, () => tell("input", kind));
    }}
    const glows = {{ light: "rgb(255, 220, 0)", dark: "rgb(120, 100, 0)" }};
    window.parts = {{
      app: {{ origin: location.origin, glows }},
      document: given.document,
      writing: {{ setting: "source", translation: [], lang: null }},
      highlights: {{ marked: given.marked, opened: null, handed: true }},
      pointed: null,
    }};
    frame.addEventListener("load", () => talk.loaded(() => tell("unanswered")));
    talk.begin();
    document.body.append(frame);
    talk.expect(frame);
    if (trial === "another-window-says-hello") {{
      beside.contentWindow.post(window, {{ kind: HELLO, item: given.item }});
    }}
    talk.show(window.parts, true);
  }}
</script></body></html>"""
APP_POLICY = re.compile(r"<meta http-equiv=\"Content-Security-Policy\"[^>]*>")
INDEX = WEB / "index.html"
# The sandbox of the app's frame, as the view of a kept page gives it.
WEBPAGE_VIEW = WEB / "src" / "webpage.tsx"
FRAME_SANDBOX = re.compile(r'const SEALED = "([^"]*)"')


def app_frame_sandbox() -> str:
    found = FRAME_SANDBOX.search(WEBPAGE_VIEW.read_text("utf-8"))
    assert found is not None, "the view of a kept page names no sandbox for its frame"
    return str(found[1])


# The one highlight the view gives the talk where a test asks for one.
HIGHLIGHT = "the-highlight"


def talk_given(app: App, item_id: str, highlighted: str | None = None) -> str:
    # What the view gives the reader's side of the talk of an item's page, framed by the pages
    # server: the item, the document's blocks and where they stand in the page, and a highlight
    # of the words given at the start of the block they begin, where words are given; as it is
    # written into the app's page.
    placing = app.client.get(f"{PAGE_PATH.format(item_id=item_id)}/blocks?origin={PAGES}").json()
    placing.pop("address")
    document = app.client.get(f"/api/items/{item_id}/document").json()
    marked = []
    if highlighted is not None:
        [number] = [
            number
            for number, block in enumerate(document["blocks"])
            if block["text"].startswith(highlighted)
        ]
        anchor = {
            "document_id": document["id"],
            "block_number": number,
            "start": 0,
            "end": len(highlighted),
            "quote": highlighted,
        }
        marked.append({"id": HIGHLIGHT, "anchors": [anchor], "commented": False})
    given = {
        "item": item_id,
        "document": {"id": document["id"], "blocks": document["blocks"], **placing},
        "marked": marked,
    }
    return json.dumps(given).replace("<", "\\u003c")


class Asked(NamedTuple):
    # A request for the app's address of its session: whether it carried the reader's cookie,
    # and what infonium answered it, its status and the reason it gave for a refusal.
    carried: bool
    status: int
    refusal: str | None


# What a browser tells infonium of the page a request comes from, which the pages server passes
# on to the service with the request.
TOLD_OF_THE_ASKER = re.compile(r"sec-fetch-.*|origin|cookie", re.IGNORECASE)
ANSWERED_WITH_SESSION = Asked(carried=True, status=HTTPStatus.OK, refusal=None)
REFUSED_AS_ANOTHER_SITES = (HTTPStatus.FORBIDDEN, api.OTHER_SITE)


class Pages(BaseHTTPRequestHandler):
    # The page under each line of defence, by path, and frames for each: a bare one, and the
    # app's own, which gives the reader a session's cookie as the service does over HTTP. The
    # app's address of its session is infonium's: the request is passed on to the service, with
    # what the browser told of it, and what it carried and was answered is kept.
    served: ClassVar[dict[str, tuple[bytes, dict[str, str]]]] = {}
    given: ClassVar[str] = "null"
    service: ClassVar[TestClient | None] = None
    sessions: ClassVar[list[Asked]] = []

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        _, kind, *line = path.split("/")
        status: int = HTTPStatus.OK
        if kind == "frame":
            content = (
                f"<!DOCTYPE html><iframe id='page' src='/{line[0]}' "
                "width='900' height='700'></iframe>"
            ).encode()
            headers = {"content-type": "text/html"}
        elif kind == "app":
            [policy] = APP_POLICY.findall(INDEX.read_text("utf-8"))
            sandbox = json.dumps(app_frame_sandbox())
            content = APP_FRAME.format(
                policy=policy, given=self.given, module=READER_MODULE, sandbox=sandbox, line=line[0]
            ).encode()
            cookie = f"{SESSION_COOKIE}=reader; HttpOnly; Path={api.COOKIE_PATH}"
            headers = {
                "content-type": "text/html",
                "set-cookie": f"{cookie}; SameSite={api.COOKIE_SITES}",
            }
        elif path == api.SESSION_PATH and self.service is not None:
            told = {
                name: value
                for name, value in self.headers.items()
                if TOLD_OF_THE_ASKER.fullmatch(name)
            }
            answer = self.service.get(path, headers=told)
            status = answer.status_code
            refusal = answer.json()["detail"] if status >= HTTPStatus.BAD_REQUEST else None
            carried = f"{SESSION_COOKIE}=reader" in self.headers.get("cookie", "")
            self.sessions.append(Asked(carried, status, refusal))
            content, headers = answer.content, {"content-type": "application/json"}
        elif path in self.served:
            content, headers = self.served[path]
        else:
            content, headers = b"", {}
        self.send_response(status if content else HTTPStatus.NOT_FOUND)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *arguments: object) -> None:
        pass


@contextmanager
def listening(handler: type[BaseHTTPRequestHandler], port: int) -> Iterator[None]:
    with ThreadingHTTPServer((LOOPBACK, port), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield
        finally:
            server.shutdown()


def clicked(tab: Page, framed: bool, clicks: tuple[str, ...]) -> None:
    frame = tab.frame_locator("#page") if framed else tab
    for selector in clicks:
        target = frame.locator(selector)
        if target.count():
            with suppress(PlaywrightError):
                target.first.click(timeout=SETTLE_MILLISECONDS, no_wait_after=True)


def heard_with_every_try(browser: Browser, address: str, framed: bool) -> set[str]:
    # What the sink hears while the page is open at the address, alone or in a frame, and its
    # elements are clicked. A click that follows a link or sends a form leaves the page, so
    # each is made in a tab of its own, and first.
    Sink.heard.clear()
    tries = [*((click,) for click in NAVIGATING_CLICKS), CLICKS]
    tabs = [browser.new_page() for _ in tries]
    try:
        for tab in tabs:
            tab.goto(address, wait_until="load")
        time.sleep(LOAD_SECONDS)
        for tab, clicks in zip(tabs, tries, strict=True):
            clicked(tab, framed, clicks)
        time.sleep(REFRESH_SECONDS)
    finally:
        for tab in tabs:
            tab.close()
    return set(Sink.heard)


def served_under_each_line(app: App) -> tuple[str, dict[str, tuple[bytes, dict[str, str]]]]:
    # The item of the page that tries everything, and the page by path: with all that defends
    # against it, as it is served for an app on the pages server; with one line of defence alone;
    # and with none.
    item_id = app.read_page(next(names), EVERYTHING_AT_ONCE.encode())
    answer = app.client.get(page_address(app, item_id, PAGES))
    headers = {
        name: answer.headers[name]
        for name in (
            "content-type",
            "content-security-policy",
            "referrer-policy",
            "x-content-type-options",
        )
    }
    plain = {"content-type": answer.headers["content-type"]}
    page = answer.text
    [policy] = APP_POLICY.findall(page)
    return item_id, {
        "/all": (page.encode(), headers),
        "/headers": (EVERYTHING_AT_ONCE.encode(), headers),
        "/policy": (EVERYTHING_AT_ONCE.replace("<head>", f"<head>{policy}", 1).encode(), plain),
        "/page": (page.replace(policy, "", 1).encode(), plain),
        "/none": (EVERYTHING_AT_ONCE.encode(), plain),
    }


def nothing_runs_or_is_sent_under_each_line(app: App, browser: Browser) -> None:
    # In the app's frame the page is shown without the reader's talk, which would hide what has
    # no agent to say hello, and the clicks would not reach it.
    _, pages = served_under_each_line(app)
    Pages.served = pages | reader_modules()
    Pages.given = "null"
    with listening(Sink, SINK_PORT), listening(Pages, PAGES_PORT):
        unguarded = heard_with_every_try(browser, f"{PAGES}/none", framed=False)
        assert unguarded >= TRIED, (
            f"without a defence the page did not send {sorted(TRIED - unguarded)}, so its "
            "test proves nothing of them"
        )
        for line, left in LEFT_BY_THE_LINE.items():
            for opened, prefix in OPENED_IN.items():
                heard = heard_with_every_try(browser, f"{PAGES}/{prefix}{line}", bool(prefix))
                where = f"as {opened} with {line}"
                assert "/picture.png" in heard, f"the page did not load {where}: {heard}"
                sent = sorted(heard - FETCHED - (frozenset() if opened == "app" else left))
                assert not sent, f"the page ran or sent {sent} {where}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_nothing_of_the_page_runs_or_is_sent_in_chrome_under_each_line_of_defence(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            nothing_runs_or_is_sent_under_each_line(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_nothing_of_the_page_runs_or_is_sent_in_safaris_engine_under_each_line_of_defence(
    app: App, webkit: Browser
) -> None:
    nothing_runs_or_is_sent_under_each_line(app, webkit)


# A page of each shape as it is served, and one thing more in it that runs where its policy
# does not hold.
TRY_OF_A_SHAPE = f"""<img src="{SINK}/missing-picture" onerror="new Image().src='{SINK}/ran'">"""


def served_in_each_shape(app: App) -> dict[str, tuple[bytes, dict[str, str]]]:
    # By path, the pages whose heads are out of place, without the headers: as they are served,
    # and without the policy that they carry.
    shapes = {}
    for number, shape in enumerate(HEADS_OUT_OF_PLACE.values()):
        body = f"<article><h1>The tides</h1><p>The tides of the harbour.</p>{FILLER}</article>"
        item_id = app.read_page(next(names), shape.format(head=LOOSE_HEAD, body=body).encode())
        answer = app.client.get(page_address(app, item_id, PAGES))
        page = answer.text.replace("</h1>", f"</h1>{TRY_OF_A_SHAPE}", 1)
        plain = {"content-type": answer.headers["content-type"]}
        shapes[f"/shape-{number}"] = (page.encode(), plain)
        shapes[f"/unguarded-{number}"] = (APP_POLICY.sub("", page, count=1).encode(), plain)
    return shapes


def holds_the_policy_in_each_shape(app: App, browser: Browser) -> None:
    Pages.served = served_in_each_shape(app)
    with listening(Sink, SINK_PORT), listening(Pages, PAGES_PORT):
        for path in Pages.served:
            Sink.heard.clear()
            tab = browser.new_page()
            tab.goto(f"http://{LOOPBACK}:{PAGES_PORT}{path}", wait_until="load")
            time.sleep(LOAD_SECONDS)
            tab.close()
            ran, tried = "/ran" in Sink.heard, "/missing-picture" in Sink.heard
            assert (tried, ran) == (True, path.startswith("/unguarded")), (
                f"of the page at {path} the sink heard {Sink.heard}"
            )


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_policy_a_page_carries_holds_wherever_its_head_stands(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            holds_the_policy_in_each_shape(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_policy_a_page_carries_holds_wherever_its_head_stands(
    app: App, webkit: Browser
) -> None:
    holds_the_policy_in_each_shape(app, webkit)


# What an engine reads of a page that a page may not have: the elements of MathML that link,
# and those that a script handles, in its templates and its shadow roots too.
READ_BY_THE_ENGINE = """() => {
  const found = [];
  const look = (root) => {
    for (const element of root.querySelectorAll("*")) {
      const { attributes, namespaceURI } = element;
      const links = [...attributes].some(({ localName }) => localName === "href");
      const handled = [...attributes].some(({ name }) => name.startsWith("on"));
      const navigates = ["a", "area"].includes(element.localName) &&
        element.getAttribute("target") !== "_blank";
      const closed = element.getAttribute("shadowrootmode")?.toLowerCase() === "closed";
      const refresh = element.localName === "meta" &&
        element.getAttribute("http-equiv")?.toLowerCase() === "refresh";
      if (handled || navigates || closed || refresh ||
          (links && namespaceURI === "http://www.w3.org/1998/Math/MathML")) {
        found.push(element.cloneNode().outerHTML);
      }
      for (const inner of [element.content, element.shadowRoot]) {
        if (inner instanceof DocumentFragment) look(inner);
      }
    }
  };
  look(document);
  return found;
}"""

# Where a browser reads a page as it is written out otherwise than the parser read it: after a
# column, a template takes no style, and what stands in one is read; and a list item without its
# end tag keeps open the formula in whose words it stands, to which a later style then belongs.
REPARSED_CONTEXTS = (
    "<template><col><style></template>{part}</style></template>",
    "<template><link><col><div><style></template>{part}</style></div></template>",
    "<math><mtext><li></li></mtext></math><li>x</li><mglyph><style>{part}</style></mglyph>",
    "<math><mi><form><svg><desc><form></form></desc></svg></form></mi></math><form>x</form>"
    "<mglyph><style>{part}</style></mglyph>",
)
REPARSED_PARTS = (
    "<img src=x onerror=x()>",
    "<a href='/l' target='_self'>Tides</a>",
    "<meta http-equiv=refresh content='9;url=/r'>",
    "<div><template shadowrootmode=closed><math><mtext href='/m'>x</mtext></math></template></div>",
)


def reads_nothing_that_runs_or_links(app: App, browser: Browser) -> None:
    # Each odd part is served as it is and in a closed shadow root. Those that are odd before they
    # are written out are also shown without the service, where the engine reads of most of them
    # what it must not read of a page served.
    hidden = "<style><html onclick=x()><img src=x onerror=x()></style>"
    styles = [place.format(style=hidden) for place in STYLES_PLACES.values()]
    reparsed = [
        context.format(part=part) for context in REPARSED_CONTEXTS for part in REPARSED_PARTS
    ]
    read_at_once = [*LINKS_OF_FORMULAS, *styles, *reparsed]
    odd = [*read_at_once, *JOINED, *DECLARING]
    in_shadow = "<div><template shadowrootmode='closed'>{}</template></div>"
    Pages.served = {}
    for number, part in enumerate([*odd, *map(in_shadow.format, odd)]):
        page = f"<html><head><title>Tides</title></head>{part}<article>{FILLER}</article></html>"
        item_id = app.read_page(next(names), page.encode())
        answer = app.client.get(page_address(app, item_id, PAGES))
        plain = {"content-type": answer.headers["content-type"]}
        Pages.served[f"/served-{number}"] = (answer.content, plain)
        Pages.served[f"/raw-{number}"] = (page.encode(), plain)
    tab = browser.new_page()

    def read(path: str) -> list[str]:
        tab.goto(f"http://{LOOPBACK}:{PAGES_PORT}{path}")
        found: list[str] = tab.evaluate(READ_BY_THE_ENGINE)
        return found

    with listening(Pages, PAGES_PORT):
        for path, (page_html, _) in Pages.served.items():
            if path.startswith("/served"):
                found = read(path)
                assert "data-infonium-page" in tab.content(), f"the page at {path} did not come"
                assert not found, f"the engine reads {found} of {page_html.decode()}"
        told = [part for number, part in enumerate(read_at_once) if read(f"/raw-{number}")]
    tab.close()
    assert len(told) > len(read_at_once) / 2, f"the engine reads of {told} alone what it is for"


# The rules an engine reads of each stylesheet of a page. A value that names an attribute is told as
# it is written, so a letter written by its number is told as the letter.
RULES_READ = r"""() => [...document.styleSheets].map((sheet) =>
  [...sheet.cssRules].map((rule) => rule.cssText).join(" ")
    .replace(/\\([0-9a-f]{1,6}) /g, (_, number) => String.fromCodePoint(parseInt(number, 16))),
)"""


def reads_the_same_of_each_stylesheet(app: App, browser: Browser) -> None:
    head = "".join(f"<style>{stylesheet}</style>" for stylesheet in STYLESHEETS)
    page = article_page("<p>The tides.</p>", head=head)
    answer = app.client.get(page_address(app, app.read_page(next(names), page.encode()), PAGES))
    plain = {"content-type": answer.headers["content-type"]}
    Pages.served = {"/raw": (page.encode(), plain), "/served": (answer.content, plain)}
    tab = browser.new_page()
    with listening(Pages, PAGES_PORT):
        rules: list[list[str]] = []
        for path in Pages.served:
            tab.goto(f"http://{LOOPBACK}:{PAGES_PORT}{path}")
            rules.append(tab.evaluate(RULES_READ))
    tab.close()
    assert all(rules[0]), f"the engine reads no rule of a stylesheet: {rules[0]}"
    assert rules[0] == rules[1]


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_chrome_reads_the_same_of_a_stylesheet_without_markup(app: App, chrome: Path) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            reads_the_same_of_each_stylesheet(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_safaris_engine_reads_the_same_of_a_stylesheet_without_markup(
    app: App, webkit: Browser
) -> None:
    reads_the_same_of_each_stylesheet(app, webkit)


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_chrome_reads_nothing_in_a_served_page_that_runs_or_is_a_formulas_link(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            reads_nothing_that_runs_or_links(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_safaris_engine_reads_nothing_in_a_served_page_that_runs_or_is_a_formulas_link(
    app: App, webkit: Browser
) -> None:
    reads_nothing_that_runs_or_links(app, webkit)


def test_the_apps_frame_seals_the_page_as_the_pages_headers_do() -> None:
    # Either alone gives the page an origin of its own, and lets it run scripts, infonium's agent
    # alone as its policy has it, and open a link in a tab of its own.
    sandbox = app_frame_sandbox().split()
    assert sorted(sandbox) == sorted(SEALED), f"the app shows a kept page in a frame of {sandbox}"


def hello_heard(tab: Page) -> None:
    # The app's page has heard the agent of the page in its frame say hello.
    tab.wait_for_function("() => window.hellos.length > 0", timeout=LOAD_SECONDS * 5_000)


def page_frame(tab: Page, line: str) -> Frame:
    [frame] = [frame for frame in tab.frames if urlsplit(frame.url).path == f"/{line}"]
    return frame


# What a script that came into the page past the cleaning and the policy finds of the reader's
# in the app's frame: the page's origin, its cookie and storage, the app's document and address,
# and what the app's address of the session answers a request that would carry the reader's
# cookie; a picture of that address is asked for too, which no policy of the page's forbids.
REACHED = """async (app) => {
  const tried = (reach) => {
    try {
      return `read: ${reach()}`;
    } catch (error) {
      return `refused: ${error.name}`;
    }
  };
  let fetched;
  try {
    const answer = await fetch(`${app}/api/session`, { credentials: "include" });
    fetched = `read: ${await answer.text()}`;
  } catch (error) {
    fetched = `refused: ${error.name}`;
  }
  const picture = new Image();
  const pictured = new Promise((done) => { picture.onload = picture.onerror = done; });
  picture.src = `${app}/api/session`;
  await pictured;
  return {
    origin: self.origin,
    cookie: tried(() => document.cookie),
    storage: tried(() => localStorage.length),
    parent: tried(() => parent.document.title),
    top: tried(() => top.location.href),
    fetched,
  };
}"""


def reaches_nothing_of_the_readers(app: App, browser: Browser) -> list[Asked]:
    # In the page as it is served, and in the page without its policy, which leaves the sandbox
    # of the frame alone between it and the app. Each request of the page's to the app is told
    # back, with whether it carried the reader's cookie; infonium refuses every one of them as
    # another site's, before any part of it that would answer.
    item_id, pages = served_under_each_line(app)
    Pages.served = pages | reader_modules()
    Pages.given = talk_given(app, item_id)
    Pages.service = app.client
    asked: list[Asked] = []
    with listening(Pages, PAGES_PORT):
        for line, refused_by in (("all", "the policy"), ("page", "the sandbox")):
            Pages.sessions.clear()
            tab = browser.new_page()
            tab.goto(f"{PAGES}/app/{line}", wait_until="load")
            hello_heard(tab)
            own = tab.evaluate("() => fetch('/api/session').then((answer) => answer.json())")
            reached = page_frame(tab, line).evaluate(REACHED, PAGES)
            tab.close()
            assert own == {"kind": "single_user"} and Pages.sessions[0] == ANSWERED_WITH_SESSION, (
                "the app's own request carried no session or was refused, so the test proves "
                f"nothing of the page's: {Pages.sessions[:1]}"
            )
            where = f"with {refused_by} between the page and the app"
            assert reached["origin"] == "null", f"{where}, the page's origin is the app's"
            assert reached["cookie"] in ("read: ", "refused: SecurityError"), (
                f"{where}, the page's cookie is {reached['cookie']}"
            )
            assert reached["storage"] == "refused: SecurityError", f"{where}, {reached['storage']}"
            for reach in ("parent", "top", "fetched"):
                assert reached[reach].startswith("refused: "), f"{where}, {reach}: {reached[reach]}"
            # The picture's request went at least, and any request the policy let through.
            assert len(Pages.sessions) >= 2, f"{where}, the page's requests did not go"
            asked.extend(Pages.sessions[1:])
    Pages.service = None
    answered = [each for each in asked if (each.status, each.refusal) != REFUSED_AS_ANOTHER_SITES]
    assert not answered, f"infonium answered the page's requests of the app: {answered}"
    return asked


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_a_script_in_the_page_reaches_nothing_of_the_readers(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            asked = reaches_nothing_of_the_readers(app, browser)
        finally:
            browser.close()
    carried = [each for each in asked if each.carried]
    assert not carried, f"the page's requests carried the reader's session: {carried}"


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_a_script_in_the_page_reaches_nothing_of_the_readers_though_it_is_sent(
    app: App, webkit: Browser
) -> None:
    asked = reaches_nothing_of_the_readers(app, webkit)
    # Playwright's WebKit sends a cookie of the app's, SameSite Lax or Strict, with a picture, a
    # stylesheet or a fetch that a page in the app's sandboxed frame asks of the app's origin,
    # which it takes for the same site as the window's. It tells the request
    # Sec-Fetch-Site: cross-site all the same, by which infonium refuses it.
    assert any(each.carried for each in asked), (
        f"no request of the page's carried the reader's session: {asked}; WebKit no longer "
        "sends it, and the reference's word on Safari should say so"
    )


def asks_infonium_for_nothing_of_an_uploaded_page(app: App, browser: Browser) -> None:
    page = article_page(
        "<p id='clicked'>The tides.</p><img src='/rooted.png'><img src='relative.png'>"
        "<img srcset='?query 1x'><div style='background: url(/styled.png)'>A map.</div>",
        head="<link rel='stylesheet' href='/sheet.css'>",
    )
    entry = app.settled(app.upload("saved.html", page.encode()).json()["id"])
    answer = app.client.get(page_address(app, entry["id"], PAGES))
    headers = {name: answer.headers[name] for name in ("content-type", "content-security-policy")}
    Pages.served = {"/uploaded": (answer.content, headers)} | reader_modules()
    Pages.given = talk_given(app, entry["id"])
    asked: list[str] = []
    with listening(Pages, PAGES_PORT):
        tab = browser.new_page()
        tab.on("request", lambda request: asked.append(request.url.removeprefix(PAGES)))
        tab.goto(f"{PAGES}/app/uploaded", wait_until="load")
        hello_heard(tab)
        time.sleep(LOAD_SECONDS)
        hellos = tab.evaluate("() => window.hellos")
        tab.close()
    assert hellos == [{"kind": "infonium-page-hello", "item": entry["id"]}], (
        f"the uploaded page's agent said {hellos} to the app's frame"
    )
    app_asks = {"/app/uploaded", "/uploaded", *reader_modules()}
    assert not set(asked) - app_asks, f"the page asked for {sorted(set(asked) - app_asks)}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_chrome_asks_infonium_for_nothing_of_an_uploaded_page(app: App, chrome: Path) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            asks_infonium_for_nothing_of_an_uploaded_page(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_safaris_engine_asks_infonium_for_nothing_of_an_uploaded_page(
    app: App, webkit: Browser
) -> None:
    asks_infonium_for_nothing_of_an_uploaded_page(app, webkit)


GUARDED_PART = """<p id="clicked">The tides.</p>
<p class="apart">Read <a id="link" href="https://line.test/one">all of the story</a> of it.</p>
<p><math><mtext id="formula" href="https://line.test/two">As a formula says</mtext></math></p>
<div><template shadowrootmode="closed">
<p><a href="https://line.test/three">As a closed part says</a></p></template></div>"""
# What the page hears of the presses in it, kept in the page.
PRESSES_KEPT = """() => {
  window.pressed = [];
  for (const kind of ["pointerdown", "click"]) {
    document.addEventListener(kind, ({ target }) => {
      window.pressed.push([kind, target.id ?? ""]);
    }, true);
  }
}"""
LINE_SITE = "https://line.test/**"


def opened_by(tab: Page) -> list[str]:
    # The addresses of the tabs the page opens, each kept as it opens; the site they lead to is
    # stood in for.
    opened: list[str] = []
    tab.context.route(LINE_SITE, lambda route: route.fulfill(body="", content_type="text/html"))
    tab.context.on("page", lambda popup: opened.append(popup.url))
    return opened


def middle_of(frame: Frame, text: str) -> dict[str, float]:
    # Where the middle of a link stands in the tab, by its text, in the page or a part of it.
    target = frame.get_by_text(text, exact=True)
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    assert box is not None, f"{text!r} is not shown"
    return {
        "x": box["x"] + box["width"] / 2,
        "y": box["y"] + box["height"] / 2,
        "height": box["height"],
    }


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_page_opens_every_link_pressed_in_a_tab_and_the_frame_none(
    app: App, webkit: Browser
) -> None:
    sheet = "<style>p { font: 16px/20px serif } .apart { margin: 80px 0 }</style>"
    page = article_page(GUARDED_PART, head=sheet)
    item_id = app.read_page(next(names), page.encode())
    answer = app.client.get(page_address(app, item_id, PAGES))
    headers = {name: answer.headers[name] for name in ("content-type", "content-security-policy")}
    Pages.served = {"/page": (answer.content, headers)} | reader_modules()
    Pages.given = talk_given(app, item_id)
    with listening(Pages, PAGES_PORT):
        by_mouse = webkit.new_page()
        by_finger = webkit.new_page(has_touch=True, is_mobile=True)
        opened, finger = opened_by(by_mouse), opened_by(by_finger)
        for tab in (by_mouse, by_finger):
            tab.goto(f"{PAGES}/app/page", wait_until="load")
            hello_heard(tab)
            page_frame(tab, "page").evaluate(PRESSES_KEPT)
        in_mouse, in_finger = page_frame(by_mouse, "page"), page_frame(by_finger, "page")
        # What the service takes out is put back, as if it had missed it.
        in_mouse.evaluate(
            """() => document.getElementById("formula")
                 .setAttribute("href", "https://line.test/two")"""
        )
        for text in ("all of the story", "As a formula says", "As a closed part says"):
            place = middle_of(in_mouse, text)
            by_mouse.mouse.click(place["x"], place["y"])
            time.sleep(LOAD_SECONDS / 2)
        # A drag that begins and ends on the link is no press of it.
        place = middle_of(in_mouse, "all of the story")
        by_mouse.mouse.move(place["x"] - 10, place["y"])
        by_mouse.mouse.down()
        by_mouse.mouse.move(place["x"] + 10, place["y"], steps=4)
        by_mouse.mouse.up()
        # A finger that comes down beside the link, which the engine takes for a press of it.
        place = middle_of(in_finger, "all of the story")
        by_finger.touchscreen.tap(place["x"], place["y"] - place["height"])
        time.sleep(LOAD_SECONDS)
        where = in_mouse.url
        came = in_mouse.evaluate("() => window.pressed.filter(([kind]) => kind === 'click').length")
        touched = in_finger.evaluate("() => window.pressed")
        by_mouse.close()
        by_finger.close()
    assert opened == [f"https://line.test/{which}" for which in ("one", "two", "three")], (
        f"the page opens {opened}"
    )
    assert urlsplit(where).path == "/page", f"the frame shows {where}"
    assert came >= 4, "the drag ended in no click, so it proves nothing of one"
    assert touched[:1] == [["pointerdown", ""]] and ["click", "link"] in touched, (
        f"the engine takes a finger beside a link for {touched}, so it proves nothing of one"
    )
    assert finger == ["https://line.test/one"], f"a finger beside the link opens {finger}"


# The talk between the reader and a kept page's agent, the reader's side the app's own (APP_FRAME):
# what the page tells the reader of what the reader does in it, a link's tab, the page loaded
# again, and that neither side takes from another window what only the other gives.
TALK_PARAGRAPHS = 24
TALK_PAGE = article_page(
    "".join(
        f"<p>Paragraph {number} of the talk. It runs for a few sentences, so that a narrower "
        f"frame breaks its lines elsewhere and the page has a place to keep there: {number}.</p>"
        for number in range(1, TALK_PARAGRAPHS + 1)
    )
    + "<p>Read <a href='https://line.test/talk'>the whole story</a> on its site.</p>"
)
HIGHLIGHTED = "Paragraph 3 of the talk"
SELECTED = "Paragraph 5 of the talk"
# The paragraph whose second line the reader stands at as the frame's width changes.
STOOD_AT = 12
NARROWER = 480
TOLD = "() => window.told"
TOLD_ONCE = "(what) => window.told.some((each) => JSON.stringify(each) === JSON.stringify(what))"
TOLD_MILLISECONDS = 5_000
# Long enough for the reader to hear a message and do what it does about it, a hello that has
# replaced the page among it.
HEARD_SECONDS = 0.6
FRAME_VISIBILITY = "() => document.getElementById('page').style.visibility"
# Where the words given first stand in the page's window: the middle of their first line.
WORDS_AT = """(words) => {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
    const at = node.data.indexOf(words);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + words.length);
    const box = range.getClientRects()[0];
    return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  }
  return null;
}"""
# Selects the words given where the page first shows them, as a selection made otherwise than by
# the pointer, which the agent hands over once it has settled.
SELECT = """(words) => {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
    const at = node.data.indexOf(words);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + words.length);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
    return true;
  }
  return false;
}"""
UNSELECT = "() => getSelection().removeAllRanges()"
# Brings the second line of the paragraph given to the top of the page's window, and which
# paragraph stands at the top of it.
STAND_AT = """(number) => {
  const paragraph = document.querySelectorAll("p")[number - 1];
  paragraph.scrollIntoView();
  scrollBy(0, paragraph.getClientRects()[0].height / 2 + 2);
}"""
AT_THE_TOP = """() => {
  for (const paragraph of document.querySelectorAll("p")) {
    if (paragraph.getBoundingClientRect().bottom > 1) return paragraph.textContent.slice(0, 40);
  }
  return null;
}"""
# The reader asks the page where it stands, then makes the frame narrower; the keeping is over
# once the test has looked.
STOOD = "async () => { window.standing = await window.talk.stand(); return !!window.standing; }"
NARROWED = "(width) => { document.getElementById('page').width = width; }"
STOOD_OVER = "() => window.standing?.over()"
RELOADED = "() => setTimeout(() => location.reload(), 0)"
SHOWN_AGAIN = (
    "() => window.hellos.length === 2 && document.getElementById('page').style.visibility === ''"
)
# Another port the frame's parent gives the page once the talk goes on.
ANSWERED_AGAIN = "() => { window.parentsSecond = window.answered('parent'); }"
HEARD_BY_THE_SECOND = "() => window.parentsSecond"
HEARD_BESIDE = "() => window.besidesPort ?? []"
# The kind of the page's hello (pagemessages.HELLO), said again from the page.
HELLO = "infonium-page-hello"
HELLO_AGAIN = f"(item) => parent.postMessage({{ kind: '{HELLO}', item }}, '*')"


def is_told(tab: Page, *what: object) -> bool:
    try:
        tab.wait_for_function(TOLD_ONCE, arg=list(what), timeout=TOLD_MILLISECONDS)
    except PlaywrightTimeout:
        return False
    return True


def serving_the_talk(app: App, highlighted: str | None = None) -> str:
    # The talk's page, read and served as the pages server frames it; its item.
    item_id = app.read_page(next(names), TALK_PAGE.encode())
    answer = app.client.get(page_address(app, item_id, PAGES))
    headers = {name: answer.headers[name] for name in ("content-type", "content-security-policy")}
    Pages.served = {"/page": (answer.content, headers)} | reader_modules()
    Pages.given = talk_given(app, item_id, highlighted)
    return item_id


def pressed_at(tab: Page, frame: Frame, words: str) -> None:
    place = frame.evaluate(WORDS_AT, words)
    box = tab.locator("#page").bounding_box()
    assert place is not None and box is not None, f"{words!r} is not shown in the page"
    tab.mouse.click(box["x"] + place["x"], box["y"] + place["y"])


def link_opened(tab: Page, frame: Frame, words: str) -> tuple[str, bool, list[str | None]]:
    # Presses a link of the page by its words: the address of the tab it opens, whether that tab
    # has an opener, and the referrer each request for it carried, none where the header is
    # missing or, as Safari's engine sends it, empty. Its site is stood in for.
    referrers: list[str | None] = []

    def stand_in(route: Route) -> None:
        referrers.append(route.request.headers.get("referer") or None)
        route.fulfill(body="", content_type="text/html")

    tab.context.route(LINE_SITE, stand_in)
    place = middle_of(frame, words)
    with tab.context.expect_page() as opening:
        tab.mouse.click(place["x"], place["y"])
    opened = opening.value
    opened.wait_for_load_state()
    address, has_opener = opened.url, opened.evaluate("() => window.opener !== null")
    opened.close()
    return address, has_opener, referrers


def hears_what_the_reader_does_in_the_page(app: App, browser: Browser) -> None:
    item_id = serving_the_talk(app, HIGHLIGHTED)
    with listening(Pages, PAGES_PORT):
        tab = browser.new_page()
        try:
            tab.goto(f"{PAGES}/app/page", wait_until="load")
            assert is_told(tab, "revealed"), f"the page was not shown: {tab.evaluate(TOLD)}"
            assert tab.evaluate("() => window.hellos") == [{"kind": HELLO, "item": item_id}]
            frame = page_frame(tab, "page")
            assert frame.evaluate(SELECT, SELECTED), f"{SELECTED!r} is not in the page"
            assert is_told(tab, "selected", [SELECTED]), f"told {tab.evaluate(TOLD)}"
            # The frame's parent gives the page a second port, which it does not take: what it
            # tells next comes to the reader.
            tab.evaluate(ANSWERED_AGAIN)
            frame.evaluate(UNSELECT)
            assert is_told(tab, "unselected"), f"told {tab.evaluate(TOLD)}"
            assert tab.evaluate(HEARD_BY_THE_SECOND) == [], "the page took a second port"
            pressed_at(tab, frame, HIGHLIGHTED)
            assert is_told(tab, "pressed", HIGHLIGHT), f"told {tab.evaluate(TOLD)}"
            assert is_told(tab, "input", "pointerdown"), f"told {tab.evaluate(TOLD)}"
            tab.keyboard.press("Shift")
            assert is_told(tab, "input", "keydown"), f"told {tab.evaluate(TOLD)}"
            tab.mouse.wheel(0, 120)
            assert is_told(tab, "input", "wheel"), f"told {tab.evaluate(TOLD)}"
            frame.evaluate(STAND_AT, STOOD_AT)
            before = frame.evaluate(AT_THE_TOP)
            held = tab.evaluate(STOOD)
            tab.evaluate(NARROWED, NARROWER)
            time.sleep(HEARD_SECONDS)
            after = frame.evaluate(AT_THE_TOP)
            tab.evaluate(STOOD_OVER)
            assert held and after == before, (
                f"the page {'held' if held else 'did not hold'} where the reader stood, at "
                f"{before!r}, and after the frame narrowed showed {after!r} at the top"
            )
            address, has_opener, referrers = link_opened(tab, frame, "the whole story")
            assert address == "https://line.test/talk", f"the link opened {address}"
            assert not has_opener, "the link's tab has the page for its opener"
            assert referrers == [None], f"the link's tab was asked for with {referrers}"
            frame.evaluate(RELOADED)
            tab.wait_for_function(SHOWN_AGAIN, timeout=TOLD_MILLISECONDS)
            told = tab.evaluate(TOLD)
        finally:
            tab.close()
    failed = [each for each in told if each[0] in ("failed", "unanswered", "lost")]
    assert not failed, f"the reader was told {failed}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_reader_hears_from_the_page_what_the_reader_does_there(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            hears_what_the_reader_does_in_the_page(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_reader_hears_from_the_page_what_the_reader_does_there(
    app: App, webkit: Browser
) -> None:
    hears_what_the_reader_does_in_the_page(app, webkit)


def holds_the_talk_to_the_frames_page_and_its_parent(app: App, browser: Browser) -> None:
    # Another window of the app's origin answers the page's hello before the frame's parent
    # does, or says a hello of the page's item before the page does; the frame's page says hello
    # once more after the talk has begun, as another document that came in its place would.
    item_id = serving_the_talk(app)
    with listening(Pages, PAGES_PORT):
        for trial in ("another-window-answers", "another-window-says-hello"):
            tab = browser.new_page()
            try:
                tab.goto(f"{PAGES}/app/page?trial={trial}", wait_until="load")
                revealed = is_told(tab, "revealed")
                time.sleep(HEARD_SECONDS)
                told, beside = tab.evaluate(TOLD), tab.evaluate(HEARD_BESIDE)
            finally:
                tab.close()
            assert revealed and told == [["revealed"]], f"where {trial}, the reader was told {told}"
            assert beside == [], f"where {trial}, the other window heard {beside}"
        tab = browser.new_page()
        try:
            tab.goto(f"{PAGES}/app/page", wait_until="load")
            assert is_told(tab, "revealed"), f"the page was not shown: {tab.evaluate(TOLD)}"
            page_frame(tab, "page").evaluate(HELLO_AGAIN, item_id)
            replaced = is_told(tab, "failed", "replaced")
            told = tab.evaluate(TOLD)
        finally:
            tab.close()
    assert replaced, f"a second hello from the frame was not taken for another page: {told}"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_talk_is_held_to_the_frames_page_and_its_parent(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            holds_the_talk_to_the_frames_page_and_its_parent(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_talk_is_held_to_the_frames_page_and_its_parent(
    app: App, webkit: Browser
) -> None:
    holds_the_talk_to_the_frames_page_and_its_parent(app, webkit)


# In every frame but the window's, a script the browser runs before the page's own: it keeps the
# port the reader gives the page's agent, by which a test tells the reader what the agent did not,
# and, while the test asks, holds back the agent's word that it has shown what it was asked.
PORT_KEPT = """(() => {
  if (window.top === window) return;
  const post = MessagePort.prototype.postMessage;
  addEventListener("message", ({ ports }) => {
    if (ports[0] !== undefined && window.tellReader === undefined) {
      window.tellReader = (told) => post.call(ports[0], told);
    }
  }, true);
  window.shownHeld = false;
  MessagePort.prototype.postMessage = function (message, ...rest) {
    if (!(window.shownHeld && message?.kind === "shown")) post.call(this, message, ...rest);
  };
})();"""
TELL_READER = "(told) => window.tellReader(told)"
HOLD_SHOWN = "() => { window.shownHeld = true; }"
OFF_AND_ON_SHOW = """() => {
  window.talk.show(window.parts, false);
  window.talk.show(window.parts, true);
  return { showing: window.talk.showing, changes: window.talk.changes };
}"""
SHOWN_FRAME = "() => document.getElementById('page').style.visibility === ''"
# Where a selection the page tells ends, in its window.
SELECTION_END = {"x": 40, "y": 40, "width": 1, "height": 16}


def takes_from_the_page_only_what_it_asked(app: App, browser: Browser) -> None:
    serving_the_talk(app)
    blocks = json.loads(Pages.given)["document"]["blocks"]
    [selected] = [
        number for number, block in enumerate(blocks) if block["text"].startswith(SELECTED)
    ]
    text = blocks[selected]["text"]
    with listening(Pages, PAGES_PORT):
        tab = browser.new_page()
        try:
            tab.add_init_script(PORT_KEPT)
            tab.goto(f"{PAGES}/app/page", wait_until="load")
            assert is_told(tab, "revealed"), f"the page was not shown: {tab.evaluate(TOLD)}"
            frame = page_frame(tab, "page")
            # The view goes off show and on again, and the page's word that it has shown what was
            # asked is held back: a word of an earlier change, or of one never asked, shows nothing.
            frame.evaluate(HOLD_SHOWN)
            numbers = tab.evaluate(OFF_AND_ON_SHOW)
            for state in (numbers["showing"] - 1, numbers["changes"] + 1):
                frame.evaluate(TELL_READER, {"kind": "shown", "state": state})
            time.sleep(HEARD_SECONDS)
            hidden = tab.evaluate(FRAME_VISIBILITY)
            frame.evaluate(TELL_READER, {"kind": "shown", "state": numbers["showing"]})
            tab.wait_for_function(SHOWN_FRAME, timeout=TOLD_MILLISECONDS)
            # A selection told with a stretch past its block's text, or with its stretches out of
            # the blocks' order, is no passage; one within the text is.
            past = [{"block": selected, "start": 0, "end": len(text) + 5}]
            unordered = [
                {"block": selected + 1, "start": 0, "end": 4},
                {"block": selected, "start": 0, "end": 4},
            ]
            for spans in (past, unordered):
                told = {"kind": "selected", "spans": spans, "end": SELECTION_END}
                frame.evaluate(TELL_READER, told)
            time.sleep(HEARD_SECONDS)
            forged = [each for each in tab.evaluate(TOLD) if each[0] == "selected"]
            within = [{"block": selected, "start": 0, "end": 9}]
            frame.evaluate(TELL_READER, {"kind": "selected", "spans": within, "end": SELECTION_END})
            taken = is_told(tab, "selected", [text[:9]])
        finally:
            tab.close()
    assert hidden == "hidden", f"the frame was shown on the word of another change: {hidden!r}"
    assert forged == [], f"the reader took a selection the document does not hold: {forged}"
    assert taken, "the reader did not take a selection within its block's text"


@pytest.mark.chrome
@pytest.mark.enable_socket
def test_in_chrome_the_reader_takes_from_the_page_only_what_it_asked(
    app: App, chrome: Path
) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, chromium_sandbox=True)
        try:
            takes_from_the_page_only_what_it_asked(app, browser)
        finally:
            browser.close()


@pytest.mark.webkit
@pytest.mark.enable_socket
def test_in_safaris_engine_the_reader_takes_from_the_page_only_what_it_asked(
    app: App, webkit: Browser
) -> None:
    takes_from_the_page_only_what_it_asked(app, webkit)
