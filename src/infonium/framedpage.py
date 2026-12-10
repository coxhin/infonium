import base64
import hashlib
import re
from collections import OrderedDict
from contextlib import suppress
from html import escape
from importlib.resources import files
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from unicodedata import bidirectional
from urllib.parse import SplitResult, urljoin, urlsplit

import idna
import trafilatura
from lxml import etree, html
from pydantic import BaseModel
from trafilatura.utils import decode_file

from infonium.blockholders import (
    OWN_ELEMENT_PREFIX,
    PAGE_ATTRIBUTE,
    SCRIPTLESS,
    drop_own_names,
    placed_blocks,
    unread_parts,
)
from infonium.document import (
    NO_TEXT,
    WEB_SCHEMES,
    Block,
    BlockNumber,
    Document,
    UnreadableSource,
)
from infonium.htmlpage import (
    HEAD,
    IS_HIDDEN,
    PICTURE,
    REFERENCE_ADDRESS,
    STYLE_ATTRIBUTE,
    drop_dialogs,
)
from infonium.library import Link, Origin, Subscribed, Upload

# infonium's one script in a kept page (web/src/pageagent, built by `make agent`), which the page
# is served with in its head, and which alone it lets run, by the hash of its text.
AGENT_FILE = "pageagent.js"
try:
    PAGE_AGENT = files("infonium").joinpath(AGENT_FILE).read_text(encoding="utf-8")
except FileNotFoundError:
    raise RuntimeError(
        f"src/infonium/{AGENT_FILE}, the script of every kept page, is missing: run make agent"
    ) from None
AGENT_SOURCE = f"'sha256-{base64.b64encode(hashlib.sha256(PAGE_AGENT.encode()).digest()).decode()}'"
# What the browser is told of a page, by the headers it is served with and by the page itself:
# no script runs in it but infonium's agent, no plugin or frame, no form is sent from it, and
# nothing in it connects to an address, as a link's ping.
PAGE_POLICY = (
    f"script-src {AGENT_SOURCE}; object-src 'none'; frame-src 'none'; form-action 'none';"
    " connect-src 'none'"
)
CONTENT_POLICY = "Content-Security-Policy"

# What a page holds that would run, send or load another page where it is shown. The headers
# the page is served with forbid this to the browser; taking it out of the page itself is the
# second line of defence, which holds wherever the page is shown without those headers. A
# script is removed with what it holds. An object or an applet is replaced by its
# fallback content, which a browser shows where it cannot show the object; so is an embed,
# which holds nothing in a browser, but which the parser takes for an element that holds
# what follows it. A frame keeps its box but not its page. An animation of a picture is
# removed: it can set an attribute to a value that the page does not hold, such as a link's
# address to a script's.
SCRIPT = "script"
STYLE_ELEMENT = "style"
# A style element is written out as it was read, its text without the escapes of any other. There
# are places where a browser reads what stands in one as elements, as in a picture and a formula,
# and only a browser tells all of them, so no stylesheet keeps what a browser would take for markup
# there, and each says the same without. In a string, an address and a name, the sign that begins
# markup is written by its number. Before a word, as in a comparison of widths and the name of a
# type, the word's first letter is. In a comment a space follows the sign. The sign that hid a
# stylesheet from browsers that knew none is written as the one that ended it: where both may stand
# they say nothing, and elsewhere both make the rule none. A comment keeps it apart from the name
# before it, which it would be a part of. In a picture a browser reads a stylesheet as elements in
# any case, and as its text what is marked there as no markup.
MARKUP = re.compile(r"<(?=[a-zA-Z/!?])")
SIGN_BY_NUMBER = r"\3c "
SIGN_APART = "< "
HIDING_ENDS = "/**/-->"
SAID_IN_STRING = re.compile(r"(?P<sign>\\?<(?=[a-zA-Z/!?]))|\\.", re.DOTALL)
STYLESHEET_PARTS = re.compile(
    r"""(?P<comment>/\*(?:[^*]++|\*(?!/))*+(?:\*/)?)"""
    r"""|(?P<string>"[^"\\\n]*+(?:\\.[^"\\\n]*+)*+"?|'[^'\\\n]*+(?:\\.[^'\\\n]*+)*+'?"""
    r"""|url\((?!\s*["'])[^)\\]*+(?:\\.[^)\\]*+)*+\)?)"""
    r"""|(?P<sign>\\<)|(?P<escaped>\\.)|(?P<hiding><!--)|(?P<word><[a-zA-Z])""",
    re.IGNORECASE | re.DOTALL,
)
PICTURE_DRAWN = "svg"
CHARACTER_DATA = re.compile(r"<!\[CDATA\[|\]\]>")
ANIMATIONS = frozenset({"animate", "animatecolor", "animatemotion", "animatetransform", "set"})
# A page runs infonium's agent, so a browser would show it as one with scripts does, though none
# of the page's own runs: of a noscript, which holds stylesheets and the pictures of an article
# among other things, nothing, since it reads what stands in it as text; of a canvas a blank
# drawing in place of what it holds; a video without controls where the page gives it none; and a
# picture only as the reader comes near it where the page has it loaded late. The page is changed
# so that a browser shows it as it does without scripts. A noscript and a canvas are given a name
# of infonium's own, under which every browser shows what they hold, though no rule of the page's
# that names them. In the page's head, where no element of that name can stand, a noscript is
# replaced by what it holds, where that is nothing but what stands in a head: what the parser
# takes for a head may be all of a page that names none.
DRAWN_BY_SCRIPT = "canvas"
OWN_SCRIPTLESS = f"{OWN_ELEMENT_PREFIX}scriptless"
VIDEO = "video"
CONTROLS = "controls"
LOADED_LATE = "loading"
# A picture in a noscript that says of itself that it is not to be seen is left out, as one
# that is only there to count the visit: one whose sizes, by its attributes or its style, are a
# pixel or less, and one that is hidden.
SCRIPTLESS_PICTURES = etree.XPath(f"//{SCRIPTLESS}//{PICTURE}")
SIZE_ATTRIBUTES = ("width", "height")
STYLED_SIZE = re.compile(
    r"(?:^|[;\s])(?:width|height)\s*:\s*([0-9.]+)(?:px)?\s*(?:;|$)", re.IGNORECASE
)
PIXEL_SIZE = re.compile(r"\s*([0-9.]+)(?:px)?\s*", re.IGNORECASE)
LARGEST_COUNTER_SIZE = 1.0
REPLACED_BY_CONTENT = frozenset({"object", "applet", "param", "embed"})
FRAMES = ("iframe", "frame", "fencedframe", "portal")
FRAMED_PAGE = ("src", "srcdoc")
FORM = "form"
# What navigates when it is activated: a link of HTML or SVG, an area of an image map, a form,
# wherever it stands, in a template too, and the base that sets the target of them all. Each
# opens a new browsing context, so that a click, Enter or a sent form loads nothing in the frame,
# whatever target the page gave it. The agent takes every click on a link from the page and opens
# the link itself, where it opens one, so the addresses stay; and a form sends nothing (below).
NAVIGATING = frozenset({"a", "area", FORM})
TARGET = "target"
NEW_CONTEXT = "_blank"
# A formula keeps the elements a formula is made of, without an address, and nothing else. An
# element of one with an address is a link too, whatever its name, in Safari and in Firefox, and
# loads what it leads to in the frame whatever target it is given. And what is HTML in a formula's
# words, a form, a table or a list, can make a browser, each browser by others, end the formula
# later than the parser does, and take what comes after it for the formula's own. It is replaced by
# what it holds, and what holds no words, such as a picture, is removed. The two elements of a
# formula that are left out here stand among its words, where a browser takes every other for HTML.
FORMULA = "math"
FORMULA_ELEMENTS = frozenset(
    {
        "math", "semantics", "annotation", "annotation-xml", "maction", "maligngroup", "menclose",
        "merror", "mfenced", "mfrac", "mi", "mlabeledtr", "mlongdiv", "mmultiscripts", "mn", "mo",
        "mover", "mpadded", "mphantom", "mprescripts", "mroot", "mrow", "ms", "mscarries",
        "mscarry", "msgroup", "msline", "mspace", "msqrt", "msrow", "mstack", "mstyle", "msub",
        "msubsup", "msup", "mtable", "mtd", "mtext", "mtr", "munder", "munderover", "none",
    }
)  # fmt: skip
WORDLESS = frozenset({SCRIPT, STYLE_ELEMENT, PICTURE_DRAWN, "template"})
# The one name that what is replaced is given first: the parser's library looks for each name that
# it is told in each element.
STRANGE = "strange"
# What is taken out leaves the texts around it apart, and the parser's library counts its way to
# each of them from the first, so they are joined, without the characters that a page gives by their
# numbers and that the library does not take back, of which a browser shows nothing.
NOT_TAKEN_BACK = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
LINK_ADDRESSES = (REFERENCE_ADDRESS, "xlink:href")
# The reader follows a link by the press it is told of, which names no element of a part of the
# page that is closed to scripts, a closed shadow root. Such a part is opened.
SHADOW_ROOT = "shadowrootmode"
CLOSED = "closed"
OPEN = "open"
# A form whose method is dialog sends nothing anywhere: it closes the dialog it stands in, if
# any. Its buttons may not name another method or address of their own.
FORM_METHOD = "method"
SENT_NOWHERE = "dialog"
DROPPED_ATTRIBUTES = frozenset(
    {
        "action",
        "formaction",
        "formmethod",
        "formenctype",
        "formtarget",
        "ping",
        "referrerpolicy",
        "autofocus",
        "autoplay",
        "attributionsrc",
    }
)
EVENT_HANDLER_PREFIX = "on"
# An attribute whose name begins so is dropped. The parser's library writes one that has no value,
# and such as checked, as its name alone, and a browser would take the sign that begins the next
# one's name for the sign of a value, and what is in that one's value for attributes.
SIGN_OF_A_VALUE = "="
DROPPED_PREFIXES = (EVENT_HANDLER_PREFIX, SIGN_OF_A_VALUE)
# The parser's library takes a name that begins with a brace, such as a template leaves behind,
# for one of a namespace, and can neither set nor drop it. A browser knows no such attribute.
BRACE = "{"
# A browser drops tabs and line breaks anywhere in an address, and spaces and control
# characters before it, so these do not hide a script's address from it.
ADDRESS_NOISE = re.compile(r"[\t\n\r]")
SCRIPT_ADDRESS = re.compile(r"[\x00-\x20]*javascript:", re.IGNORECASE)
# Attributes that hold several addresses, or an address beside other words, are looked at part
# by part, and dropped where any part is a script's address: the candidates of a srcset, the
# addresses of a ping or an archive, the content of a meta element (as a refresh's "0;
# url=…"), and the url() of a style.
ADDRESS_LISTS = frozenset({"srcset", "imagesrcset", "ping", "archive"})
ADDRESS_LIST_PARTS = re.compile(r"[\s,;=]+")
SCRIPT_IN_CSS = re.compile(r"url\(\s*['\"]?[\x00-\x20]*javascript:", re.IGNORECASE)
META = "meta"
META_INSTRUCTION = "http-equiv"
META_NAME = "name"
META_CONTENT = "content"
# The page's own declaration of its document type, which sets the mode a browser lays it out
# in. The extractor's parser is not told it: trafilatura removes a declaration that names a
# document type definition, a "/" in its first line, before it parses. It is taken from the
# decoded text as a browser's tokenizer reads it, after any spaces and comments, up to the
# first ">".
DOCUMENT_TYPE = re.compile(
    r"\A\ufeff?(?:\s|<!--.*?-->)*(<!doctype[^>]*>)", re.IGNORECASE | re.DOTALL
)
REFERRER = "referrer"
NO_REFERRER = "no-referrer"
LINKED_RESOURCE = "link"
HEAD_CONTENT = frozenset({LINKED_RESOURCE, META, STYLE_ELEMENT})
RELATION = "rel"
STYLESHEET = "stylesheet"
PRELOAD = "preload"
PRELOADED_KIND = "as"
STYLE_KIND = "style"
MEDIA = "media"
PRINT_MEDIA = "print"
ON_LOAD = "onload"

ROOT = "html"
LIST_ITEM = "li"
# Where the page's relative addresses lead. A base that leads nowhere makes the browser fail
# to resolve them, so a page with no address of its own loads nothing from infonium's origin;
# a base of the page's own is kept only where it is a web address, since any other, such as a
# data: address, makes the browser resolve the page's addresses against infonium's. So does one
# that the browser cannot read, and in Safari a blank page.
BASE = "base"
NOWHERE = "about:invalid"
# The hosts that every browser reads, as a domain's names are written: a name whose last part is
# no number, which would make all of it an address of IPv4.
HOST_NAME = re.compile(r"(?:[a-z0-9_-]+\.)*(?!(?:[0-9]+|0x[0-9a-f]*)\.?$)[a-z0-9_-]+\.?")
UNREAD_IN_HOSTS = re.compile(r"[\x00-\x20%\\]")
BRACKET = "["
# What a part of a name begins with that stands for one of other letters than a domain's, and the
# directions, as Unicode names them, of the letters that are written from right to left.
INTERNATIONAL = "xn--"
RIGHT_TO_LEFT = frozenset({"R", "AL"})
# A capital that Python writes small in two ways, by whether it ends a word, and browsers in one.
SIGMA, SMALL_SIGMA = "\N{GREEK CAPITAL LETTER SIGMA}", "\N{GREEK SMALL LETTER SIGMA}"
# A page names its own address once or twice.
NAMES_READ = 16
WORLD_WIDE_WEB_PREFIX = "www."
NAMED_ADDRESSES = etree.XPath(
    "//link[@rel = 'canonical']/@href | //meta[@property = 'og:url']/@content"
)
OWN_BASE = etree.XPath("//base[@href]/@href")


class FramedPage(BaseModel):
    # The page as every browser is given it, and the blocks that have their elements in it.
    html: str
    placed: list[BlockNumber]


def page_tree(text: str, address: str) -> html.HtmlElement:
    # The page's decoded text is parsed as the extractor parses it.
    page = trafilatura.load_html(text)
    if page is None:
        raise UnreadableSource(NO_TEXT.format(source=address))
    return page


def is_script_address(value: str) -> bool:
    return SCRIPT_ADDRESS.match(ADDRESS_NOISE.sub("", value)) is not None


def names_script(element: html.HtmlElement, name: str, value: str) -> bool:
    listed = name in ADDRESS_LISTS or (element.tag == META and name == META_CONTENT)
    parts = ADDRESS_LIST_PARTS.split(ADDRESS_NOISE.sub("", value)) if listed else []
    in_css = name == STYLE_ATTRIBUTE and SCRIPT_IN_CSS.search(ADDRESS_NOISE.sub("", value))
    return is_script_address(value) or any(map(is_script_address, parts)) or bool(in_css)


def picture_sizes(picture: html.HtmlElement) -> list[float]:
    given = [PIXEL_SIZE.fullmatch(picture.get(name, "")) for name in SIZE_ATTRIBUTES]
    styled = STYLED_SIZE.findall(picture.get(STYLE_ATTRIBUTE, ""))
    numbers = [size.group(1) for size in given if size is not None] + styled
    return [float(number) for number in numbers if number.count(".") <= 1 and number != "."]


def is_visit_counter(picture: html.HtmlElement) -> bool:
    sizes = picture_sizes(picture)
    no_larger_than_a_pixel = bool(sizes) and all(size <= LARGEST_COUNTER_SIZE for size in sizes)
    return no_larger_than_a_pixel or bool(IS_HIDDEN(picture))


def holds_head_content(element: html.HtmlElement) -> bool:
    # Whether an element of the page's head holds nothing but what stands in a head.
    words = (element.text or "") + "".join(child.tail or "" for child in element)
    return (
        next(element.iterancestors(HEAD), None) is not None
        and not words.strip()
        and all(child.tag in HEAD_CONTENT for child in element.iterchildren(etree.Element))
    )


def shown_as_without_scripts(page: html.HtmlElement) -> None:
    for element in list(page.iter(SCRIPTLESS, DRAWN_BY_SCRIPT)):
        if element.tag == SCRIPTLESS and holds_head_content(element):
            element.drop_tag()
        else:
            element.tag = OWN_SCRIPTLESS
    for video in page.iter(VIDEO):
        video.set(CONTROLS, "")
    for element in page.iter(etree.Element):
        element.attrib.pop(LOADED_LATE, None)


def drop_visit_counters(page: html.HtmlElement) -> None:
    for picture in SCRIPTLESS_PICTURES(page):
        if is_visit_counter(picture):
            picture.drop_tree()


def attributes_of(element: html.HtmlElement) -> dict[str, str]:
    return {name: value for name, value in element.attrib.items() if not name.startswith(BRACE)}


def joined(text: str | None) -> str | None:
    return text and NOT_TAKEN_BACK.sub("", text)


def formulas_alone(page: html.HtmlElement) -> None:
    for formula in list(page.iter(FORMULA)):
        if next(formula.iterancestors(FORMULA), None) is not None:
            continue
        etree.strip_elements(formula, *WORDLESS, with_tail=False)
        for element in formula.iter(etree.Element):
            if element.tag not in FORMULA_ELEMENTS:
                element.tag = STRANGE
        etree.strip_tags(formula, STRANGE)
        for element in formula.iter(etree.Element):
            element.text = joined(element.text)
            if element is not formula:
                element.tail = joined(element.tail)
            for name in LINK_ADDRESSES:
                element.attrib.pop(name, None)


def made_inert(page: html.HtmlElement) -> None:
    formulas_alone(page)
    for element in list(page.iter(etree.Element)):
        tag = element.tag
        if tag == LINKED_RESOURCE:
            kept_resource(element)
        for name, value in attributes_of(element).items():
            dropped = name in DROPPED_ATTRIBUTES or name.startswith(DROPPED_PREFIXES)
            if dropped or names_script(element, name, value):
                del element.attrib[name]
        if tag in NAVIGATING:
            element.set(TARGET, NEW_CONTEXT)
        if element.get(SHADOW_ROOT, "").lower() == CLOSED:
            element.set(SHADOW_ROOT, OPEN)
        if tag in FRAMES:
            for name in FRAMED_PAGE:
                element.attrib.pop(name, None)
        elif tag == FORM:
            element.set(FORM_METHOD, SENT_NOWHERE)
        elif tag in REPLACED_BY_CONTENT:
            element.drop_tag()
        elif tag == STYLE_ELEMENT:
            stylesheet = element.text or ""
            if MARKUP.search(stylesheet):
                if next(element.iterancestors(PICTURE_DRAWN), None) is not None:
                    stylesheet = CHARACTER_DATA.sub(" ", stylesheet)
                element.text = without_markup(stylesheet)
        elif (
            tag in (SCRIPT, BASE) or str(tag).lower() in ANIMATIONS or is_page_instruction(element)
        ):
            element.drop_tree()


def without_markup(stylesheet: str) -> str:
    def sign_by_number(said: re.Match[str]) -> str:
        return said[0] if said["sign"] is None else SIGN_BY_NUMBER

    def part_without(part: re.Match[str]) -> str:
        match part.lastgroup:
            case "string":
                return SAID_IN_STRING.sub(sign_by_number, part[0])
            case "sign":
                return SIGN_BY_NUMBER
            case "hiding":
                return HIDING_ENDS
            case "word":
                return f"<\\{ord(part[0][1]):x} "
            case _:
                return part[0]

    return MARKUP.sub(SIGN_APART, STYLESHEET_PARTS.sub(part_without, stylesheet))


def is_page_instruction(element: html.HtmlElement) -> bool:
    # A meta element that tells the browser what to do with the page, such as load another in
    # its place, or which referrer to send.
    return element.tag == META and (
        element.get(META_INSTRUCTION) is not None or element.get(META_NAME, "").lower() == REFERRER
    )


def kept_resource(link: html.HtmlElement) -> None:
    # Only stylesheets are kept of what a page links to. Two ways in which a page's script
    # turns on a stylesheet once it has loaded are done here in its place: a stylesheet
    # preloaded becomes one, and one loaded for print is used for the screen.
    relations = link.get(RELATION, "").lower().split()
    preloaded_style = PRELOAD in relations and link.get(PRELOADED_KIND, "").lower() == STYLE_KIND
    if preloaded_style:
        link.set(RELATION, STYLESHEET)
    elif STYLESHEET not in relations:
        link.drop_tree()
    elif link.get(MEDIA, "").lower() == PRINT_MEDIA and link.get(ON_LOAD) is not None:
        del link.attrib[MEDIA]


def host_of(address: SplitResult) -> str:
    return address._replace(netloc=address.netloc.replace(SIGMA, SMALL_SIGMA)).hostname or ""


def domain_name(host: str) -> str:
    # A host's name as a domain's is written, whatever its letters. Where a part of it is written
    # from right to left, all its parts keep the rule for such names.
    domain = idna.encode(host, uts46=True).decode()
    parts = idna.decode(domain).removesuffix(".").split(".")
    if any(bidirectional(letter) in RIGHT_TO_LEFT for part in parts for letter in part):
        for part in parts:
            idna.check_bidi(part, check_ltr=True)
    return domain


def place_read(address: SplitResult) -> str:
    # Where an address leads, its host and its port, as every browser reads it: a name of whatever
    # letters, written as a domain's, since not every browser knows every letter, or a number.
    # Raises ValueError unless every browser reads it.
    host, _ = host_of(address), address.port
    if UNREAD_IN_HOSTS.search(address.netloc) is not None:
        raise ValueError(f"not every browser reads the host of {address.geturl()}")
    name = host if host.isascii() and INTERNATIONAL not in host else domain_name(host)
    if BRACKET in address.netloc or HOST_NAME.fullmatch(name) is None:
        ip_address(name)
    user, at, place = address.netloc.rpartition("@")
    return address.netloc if name == host else user + at + name + "".join(place.partition(":")[1:])


def site_of(address: str) -> str:
    host = host_of(urlsplit(address))
    with suppress(ValueError):
        host = domain_name(host)
    return host.removeprefix(WORLD_WIDE_WEB_PREFIX)


def web_address(written: str, beside: str) -> str | None:
    # Where an address leads from another, if that is an address of the web that every browser
    # reads: one on the other's own host, or on a host of which it is certain.
    try:
        address = urljoin(beside, ADDRESS_NOISE.sub("", written))
        parts = urlsplit(address)
        if not parts.netloc or parts.netloc != urlsplit(beside).netloc:
            address = address.replace(f"//{parts.netloc}", f"//{place_read(parts)}", 1)
    except ValueError:
        return None
    return address if address.lower().startswith(WEB_SCHEMES) else None


def base_address(page: html.HtmlElement, origin: Origin) -> str:
    # A page is laid out at the address it names as its own, where that is on the site a
    # person asked for: a site that redirects names there the address it served the page
    # from. Otherwise it is laid out at the address asked for. An uploaded page has only an
    # address it names, and a base of the page's own is taken relative to the page's address.
    names = [str(address).strip() for address in NAMED_ADDRESSES(page)[:NAMES_READ]]
    match origin:
        case Link(url=asked) | Subscribed(url=asked):
            named = [web_address(name, asked) for name in names]
            own = [address for address in named if address and site_of(address) == site_of(asked)]
            address = own[0] if own else asked
        case Upload():
            named = [web_address(name, NOWHERE) for name in names]
            address = next((address for address in named if address), NOWHERE)
    own_base = [str(base).strip() for base in OWN_BASE(page)][:1]
    bases = [web_address(base, address) for base in own_base]
    return next((base for base in bases if base), address)


def heading_address(origin: Origin) -> str:
    # The address the extractor was given, as far as it is kept: it tells marks that lead
    # to a heading's own place from links to elsewhere.
    match origin:
        case Link(url=asked) | Subscribed(url=asked):
            return asked
        case Upload(name=name):
            return name


def start_tag(name: str, attributes: dict[str, str]) -> str:
    # The parser's library does not take back every character that it reads in an attribute, such
    # as one that a page gives by its number.
    said = "".join(f' {attribute}="{escape(value)}"' for attribute, value in attributes.items())
    return f"<{name}{said}>"


def opening(page: html.HtmlElement, item_id: str, base: str) -> str:
    # What a served page begins with, before anything of its own: its root, which names its item,
    # and its head, with what the page's own say, and in it the policy the page is under, that it
    # sends no referrer, as its headers say too, where its addresses lead, and infonium's agent,
    # which runs before anything of the page is read. All of it is written before the page and not
    # put into its tree, whose head need not be what a browser reads first: a page may have it
    # after its body, or none. The root and the head that then come, the page's own, are nothing
    # new to a browser.
    root = attributes_of(page) if page.tag == ROOT else {}
    own_head = page.find(HEAD)
    head = attributes_of(own_head) if own_head is not None else {}
    return "".join(
        [
            start_tag(ROOT, {PAGE_ATTRIBUTE: item_id, **root}),
            start_tag(HEAD, head),
            start_tag(META, {META_INSTRUCTION: CONTENT_POLICY, META_CONTENT: PAGE_POLICY}),
            start_tag(META, {META_NAME: REFERRER, META_CONTENT: NO_REFERRER}),
            start_tag(BASE, {REFERENCE_ADDRESS: base, TARGET: NEW_CONTEXT}),
            f"{start_tag(SCRIPT, {})}{PAGE_AGENT}</{SCRIPT}>",
        ]
    )


def end_list_items(page: html.HtmlElement) -> None:
    # The parser's library writes a list item that holds nothing without its end tag, and a browser
    # puts in it what comes after it. One that holds a text, if an empty one, is written with it.
    for item in page.iter(LIST_ITEM):
        if item.text is None:
            item.text = ""


def framed_page(content: bytes, item_id: str, origin: Origin, blocks: list[Block]) -> FramedPage:
    # The page an item was read from, made ready to be shown with none of its scripts run,
    # with the elements that hold the blocks' text marked. Its dialogs are left out, as the
    # extractor leaves them out: shown without the script that closes them, they would cover
    # the page.
    text = decode_file(content)
    page = page_tree(text, heading_address(origin))
    declared = DOCUMENT_TYPE.match(text)
    doctype = declared.group(1) if declared else ""
    base = base_address(page, origin)
    made_inert(page)
    drop_own_names(page)
    drop_visit_counters(page)
    drop_dialogs(page)
    placed = placed_blocks(page, unread_parts(page, heading_address(origin)), blocks)
    end_list_items(page)
    shown_as_without_scripts(page)
    start = (f"{doctype}\n" if doctype else "") + opening(page, item_id, base)
    # html.tostring would leave out of what it has written, wherever that stands, what reads as a
    # declaration of the encoding, up to the next end of a tag.
    served = start + etree.tostring(page, encoding="unicode", method="html")
    return FramedPage(html=served, placed=placed)


class KeptPages:
    # The pages built last, kept by owner and document. A document changes only by the pictures
    # a later reading gives its figures, which a page does not show, so a page is dropped only
    # for room. functools.lru_cache keys a result on every argument it is built from, where a
    # page must be built from the document already read and kept by its name.
    def __init__(self, room: int) -> None:
        self.room = room
        self.pages: OrderedDict[tuple[str, str], FramedPage] = OrderedDict()
        self.lock = Lock()

    def forget(self, owner: str, documents: list[str]) -> None:
        # The pages of documents deleted for good are kept no longer.
        with self.lock:
            for document_id in documents:
                self.pages.pop((owner, document_id), None)

    def page(self, owner: str, document: Document, origin: Origin, snapshot: Path) -> FramedPage:
        key = (owner, document.id)
        with self.lock:
            kept = self.pages.get(key)
            if kept is not None:
                self.pages.move_to_end(key)
                return kept
        built = framed_page(snapshot.read_bytes(), document.item_id, origin, document.blocks)
        with self.lock:
            self.pages[key] = built
            self.pages.move_to_end(key)
            while len(self.pages) > self.room:
                self.pages.popitem(last=False)
        return built
