import hashlib
import re
from datetime import date
from http import HTTPStatus
from typing import Annotated
from urllib.parse import parse_qsl, unquote

from lxml import etree
from lxml.cssselect import CSSSelector
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, ValidationError

from infonium.announcement import ANNOUNCED_CHARACTERS
from infonium.document import error_status
from infonium.publication import beside_title, date_text, marked_update
from infonium.subscriptions import pageview
from infonium.subscriptions.discovery import MOST_REQUESTS, PAGE_LIMIT_BYTES, PAGE_LIMIT_SECONDS
from infonium.subscriptions.feed import (
    KEY_CHARACTERS,
    TITLE_CHARACTERS,
    Feed,
    Posting,
    UnreadableFeed,
    cut,
    declared_charset,
    decoded,
    is_page,
    moment_of,
)
from infonium.subscriptions.fetcher import Allowance, Limit, Validators, answer_within, ends_in
from infonium.subscriptions.page_links import (
    article_link,
    first,
    link_key,
    page_base,
    page_link,
    text_of,
)

# Only simple selectors joined by descendant and child combinators, or the card itself.
# Reject anything else before calling cssselect, including pseudo-classes and escapes.
NAME = r"[A-Za-z_][A-Za-z_0-9-]*"
PART = re.compile(rf"(?:{NAME})?(?:[.#]{NAME})*")
SELECTOR_ERROR = "use tag, .class or #id with spaces or >, or :scope for the item itself"
LEGACY = "rsshub://rsshub/transform/html/"
FIELDS = {
    "item": "item",
    "itemTitle": "title",
    "itemLink": "link",
    "itemDesc": "summary",
    "itemPubDate": "date",
}
Selector = Annotated[str, StringConstraints(strip_whitespace=True, max_length=256)]


class PageRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: Selector
    title: Selector = ""
    link: Selector = ""
    date: Selector = ""
    summary: Selector = ""
    dynamic: StrictBool = False
    picked: StrictBool = False

    def check_selectors(self) -> None:
        check_selector(self.item)
        for value in (self.title, self.link, self.date, self.summary):
            if value and value != ":scope":
                check_selector(value)


class PagePreview(BaseModel):
    rule: PageRule | None
    feed: Feed | None
    groups: list[pageview.PageGroup]


def check_selector(written: str) -> None:
    parts = re.split(r"\s*>\s*|\s+", written)
    if (
        not written.isascii()
        or len(parts) > 8
        or not all(part and PART.fullmatch(part) for part in parts)
    ):
        raise UnreadableFeed(SELECTOR_ERROR)


def selector(written: str) -> CSSSelector:
    check_selector(written)
    return CSSSelector(written, translator="html")


def legacy_page(feed: str) -> tuple[str, PageRule] | None:
    # Older subscriptions keep RSSHub's canonical spelling (the colon may be unescaped).
    # Leave unsupported transformations to the route as before.
    if not feed.startswith(LEGACY):
        return None
    site, _, options = feed[len(LEGACY) :].partition("/")
    address = page_link(unquote(site), "")
    if not address or "/" in options or "?" in options:
        return None
    fields: dict[str, str] = {}
    for key, value in parse_qsl(options, keep_blank_values=True):
        if key not in FIELDS or FIELDS[key] in fields:
            return None
        fields[FIELDS[key]] = value
    try:
        rule = PageRule.model_validate(fields)
        rule.check_selectors()
    except (ValidationError, UnreadableFeed):
        return None
    return address, rule


def html_charset(content: bytes) -> str:
    # Inspect the head as single-byte text so that markup and ASCII encoding
    # names survive even when the page cannot yet be read as UTF-8.
    tree = etree.HTML(content[:4096], parser=etree.HTMLParser(encoding="iso-8859-1"))
    if tree is not None:
        for meta in tree.iter("meta"):
            name = meta.get("charset", "").strip()
            if not name and meta.get("http-equiv", "").lower() == "content-type":
                name = next(iter(declared_charset(meta.get("content", ""))), "")
            if name and name.isascii() and len(name) <= 64:
                return name
    return ""


def static_page(address: str) -> tuple[str, str]:
    allowance = Allowance(MOST_REQUESTS, ends_in(PAGE_LIMIT_SECONDS))
    limit = Limit(most_bytes=PAGE_LIMIT_BYTES, most_seconds=PAGE_LIMIT_SECONDS)
    answer = answer_within(address, Validators(), allowance, lambda status, declared: limit)
    if answer.status != HTTPStatus.OK:
        raise UnreadableFeed(error_status(answer.address, answer.status))
    if not is_page(answer.content, answer.declared):
        raise UnreadableFeed("the address did not return an HTML page")
    return answer.address, decoded(
        answer.content, answer.declared, fallback=html_charset(answer.content)
    )


class Fields:
    def __init__(self, rule: PageRule) -> None:
        self.fields = {
            field: selector(value) if value != ":scope" else None
            for field, value in (
                ("title", rule.title),
                ("link", rule.link),
                ("date", rule.date),
                ("summary", rule.summary),
            )
            if value
        }

    def find(
        self, item: etree._Element, field: str, default: etree._Element | None
    ) -> etree._Element | None:
        if field not in self.fields:
            return default
        select = self.fields[field]
        if select is None:
            return item
        return next(iter(select(item)), None)

    def publication(self, item: etree._Element) -> date | None:
        if "date" in self.fields:
            node = self.find(item, "date", None)
            return (
                moment_of(date_text(node)) if node is not None and not marked_update(node) else None
            )
        found = {day for text in beside_title(item) if (day := moment_of(text))}
        return next(iter(found)) if len(found) == 1 else None

    def posting(self, item: etree._Element, base: str, address: str) -> Posting | None:
        heading = self.find(item, "title", None)
        link = self.find(item, "link", None)
        if ("title" in self.fields and heading is None) or ("link" in self.fields and link is None):
            return None
        article = article_link(item, base, title=heading, link=link)
        if article is None or link_key(article[1]) == link_key(address):
            return None
        title, target = article
        summary = self.find(item, "summary", first(item, ("p",)))
        return Posting(
            title=cut(title, TITLE_CHARACTERS),
            address=target,
            key=target
            if len(target) <= KEY_CHARACTERS
            else hashlib.sha256(target.encode()).hexdigest(),
            description=cut(text_of(summary), ANNOUNCED_CHARACTERS),
            published=self.publication(item),
        )


def extract_page(
    address: str,
    html: str,
    rule: PageRule | None = None,
    *,
    dynamic: bool = False,
    preview: bool = True,
) -> PagePreview:
    site = page_link(address, "")
    if not site:
        raise UnreadableFeed("give a public web address")
    tree = etree.HTML(html.encode(), parser=etree.HTMLParser(encoding="utf-8"))
    if tree is None:
        raise UnreadableFeed("the page has no HTML")
    picked = rule is None or rule.picked
    pageview.clean_list(tree, picked=picked)
    base = page_base(tree, site)
    groups = pageview.page_groups(tree, site) if picked and (preview or rule is None) else []
    # Only repeated lists can be proposed automatically. The chosen selector is
    # frozen in the subscription so a later redesign cannot silently switch lists.
    automatic = rule is None
    if rule is None:
        group = next((g for g in groups if g.count >= 2 and g.items), None)
        if group is None:
            return PagePreview(rule=None, feed=None, groups=groups)
        rule = PageRule(item=group.items[0].selector, dynamic=dynamic, picked=True)
    items = selector(rule.item)(tree)
    fields = Fields(rule)
    distinct: dict[str, Posting] = {}
    for item in items:
        posting = fields.posting(item, base, site)
        if posting:
            distinct.setdefault(link_key(posting.address), posting)
            if len(distinct) >= pageview.MOST_POSTINGS:
                break
    if automatic and len(distinct) < 2:
        return PagePreview(rule=None, feed=None, groups=groups)
    pageview.check_page_matches(len(items), len(distinct))
    title = text_of(tree.find(".//title")) or text_of(tree.find(".//h1")) or site
    feed = Feed(title=cut(title, TITLE_CHARACTERS), site=site, postings=list(distinct.values()))
    if preview and not picked:
        # A hand-written rule may explicitly include a menu. Show other
        # candidate lists only after reading that rule from the intact page.
        pageview.clean_list(tree, picked=True)
        groups = pageview.page_groups(tree, site)
    return PagePreview(rule=rule, feed=feed, groups=groups)
