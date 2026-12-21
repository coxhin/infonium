"""Publication dates a page states in its metadata or beside the article title."""

import json
import re
from collections.abc import Iterator
from datetime import date, datetime
from itertools import chain

from lxml import etree

# A standalone calendar day is independent of the time zone of the reader.
MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
MONTH_NUMBER = {name: i for i, month in enumerate(MONTHS, 1) for name in (month, month[:3])}
NUMERIC_DAY = re.compile(r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})")
ISO_DAY = re.compile(r"(?:\d{4}-\d{2}-\d{2}|\d{8})")
CHINESE_DAY = re.compile(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日")
MONTH_FIRST = re.compile(r"([a-z]+)\.? (\d{1,2}),? (\d{4})")
DAY_FIRST = re.compile(r"(\d{1,2}) ([a-z]+)\.? (\d{4})")
PUBLISHED = re.compile(
    r"^(?:published(?: on)?|发表于|發表於|发布日期|发布时间|发布于)\s*[:\uff1a]?\s*", re.I
)
UPDATED = re.compile(r"updat|modifi|revised|更新|修改|修订|修訂", re.I)
OTHER_DATES = re.compile(
    r"(?:^|[ _-])(?:comments?|related|events?|replies|responses?|recommended|copyright|"
    r"post-body|article-body|entry-content|prose)(?:$|[ _-])",
    re.I,
)
DATE_LABEL = re.compile(r"(?:^|[ _-])(?:date|meta|byline|published|pubdate)(?:$|[ _-])", re.I)
PUBLICATION_KEYS = {
    "article:published_time",
    "datepublished",
    "pubdate",
    "publishdate",
    "publication_date",
    "citation_publication_date",
    "dc.date.issued",
    "dcterms.issued",
}
ARTICLE_TYPES = {
    "Article",
    "BlogPosting",
    "NewsArticle",
    "Report",
    "ScholarlyArticle",
    "TechArticle",
    "AnalysisNewsArticle",
    "SocialMediaPosting",
    "WebPage",
}
MAX_SCHEMA_LENGTH = 512 * 1024


def written_day(text: str) -> date | None:
    """Only complete, unambiguous dates. Never fill missing parts from today's calendar."""
    if len(text) > 100:
        return None
    text = PUBLISHED.sub("", " ".join(text.split())).lower()
    try:
        if ISO_DAY.fullmatch(text):
            return date.fromisoformat(text)
        if numeric := NUMERIC_DAY.fullmatch(text):
            return date(int(numeric[1]), int(numeric[3]), int(numeric[4]))
        if chinese := CHINESE_DAY.fullmatch(text):
            return date(*map(int, chinese.groups()))
        if month_first := MONTH_FIRST.fullmatch(text):
            month, day, year = month_first.groups()
        elif day_first := DAY_FIRST.fullmatch(text):
            day, month, year = day_first.groups()
        else:
            return None
        return date(int(year), MONTH_NUMBER[month], int(day))
    except (KeyError, ValueError):
        return None


def metadata_day(value: str) -> date | None:
    if len(value) > 100:
        return None
    if not ISO_DAY.match(value.strip()):
        return written_day(value)
    try:
        return datetime.fromisoformat(value.strip()).date()
    except ValueError:
        return written_day(value)


def schema_dates(script: str) -> Iterator[str]:
    # Only the top-level article or graph members count. Linked stories and comments
    # often carry dates of their own in nested objects.
    if len(script) > MAX_SCHEMA_LENGTH:
        return
    try:
        data = json.loads(script)
    except (ValueError, RecursionError):
        return
    if isinstance(data, dict):
        data = data.get("@graph", [data])
    if not isinstance(data, list):
        return
    for obj in data:
        if not isinstance(obj, dict):
            continue
        kinds = obj.get("@type", [])
        kinds = kinds if isinstance(kinds, list) else [kinds]
        value = obj.get("datePublished")
        if isinstance(value, str) and any(
            isinstance(kind, str) and kind in ARTICLE_TYPES for kind in kinds
        ):
            yield value


def unrelated(node: etree._Element) -> bool:
    # A comment or a linked story can have perfectly valid datePublished metadata.
    for element in chain([node], node.iterancestors()):
        if element.tag in ("aside", "footer", "nav", "blockquote", "template"):
            return True
        if any(OTHER_DATES.search(element.get(key, "")) for key in ("class", "id")):
            return True
        if element.get("itemtype", "").rsplit("/", 1)[-1].lower() in ("comment", "event"):
            return True
    return False


def marked_update(node: etree._Element) -> bool:
    # The label can precede a time as plain text or in a neighbouring span.
    previous = node.getprevious()
    parent = node.getparent()
    before = parent.text if parent is not None else None
    if previous is not None:
        before = (previous.tail or "").strip()
        if not before and previous.tag in ("span", "b", "strong", "small"):
            before = previous.text
    for element in (node, parent):
        if element is not None and any(
            UPDATED.search(element.get(key, ""))
            for key in ("class", "id", "itemprop", "title", "aria-label")
        ):
            return True
    return bool(UPDATED.search((before or "")[-50:]) or UPDATED.search(node.text or ""))


def date_text(node: etree._Element) -> str:
    return node.get("datetime") or node.get("content") or " ".join(node.itertext()).strip()


def beside_title(container: etree._Element) -> Iterator[str]:
    # A card or an article header can give a plain date in its byline. Never scan the
    # article body, links, URLs or copyright notices for something resembling a year.
    for node in container.iter("time", "span", "p", "div", "small"):
        if node.tag == "time" or node.get("itemprop", "").lower() == "datepublished":
            if not marked_update(node) and not unrelated(node):
                yield date_text(node)
        elif not len(node) and node.text and len(node.text) <= 100:
            parent = node.getparent()
            if (
                (
                    PUBLISHED.match(node.text.strip())
                    or DATE_LABEL.search(node.get("class", ""))
                    or (parent is not None and DATE_LABEL.search(parent.get("class", "")))
                )
                and not marked_update(node)
                and not unrelated(node)
            ):
                yield node.text.strip()


def next_to_heading(heading: etree._Element) -> Iterator[str]:
    # A compact line right above or below the title may have a section label
    # followed by a date. Only take a complete date, never a fragment of prose.
    for neighbour in (heading.getprevious(), heading.getnext()):
        if neighbour is None or neighbour.tag not in ("time", "span", "p", "div", "small"):
            continue
        if len(neighbour) > 4 or marked_update(neighbour) or unrelated(neighbour):
            continue
        if len(neighbour) == 0:
            yield date_text(neighbour)
        elif (
            len(neighbour) == 1
            and neighbour[0].tag in ("span", "a", "strong")
            and not marked_update(neighbour[0])
        ):
            yield neighbour[0].tail or ""
        if DATE_LABEL.search(neighbour.get("class", "")):
            yield from beside_title(neighbour)
        else:
            # A block following the title can be the entire article. Only a time
            # directly beside the heading can stand alone without a byline.
            if (neighbour.text or "").strip() and not PUBLISHED.match(
                (neighbour.text or "").strip()
            ):
                continue
            for child in neighbour.iterchildren("time"):
                if not marked_update(child) and not unrelated(child):
                    yield date_text(child)


def page_publication(page: etree._Element) -> date | None:
    # Prefer explicit publication metadata. Conflicting claims at the same level
    # leave the date unknown, including a page describing several articles.
    declared: set[date] = set()
    for node in page.iter("meta", "script", "time"):
        if node.tag == "script":
            if node.get("type", "").lower() == "application/ld+json" and not unrelated(node):
                for value in schema_dates(node.text or ""):
                    if day := metadata_day(value):
                        declared.add(day)
        elif (
            any(
                node.get(key, "").lower() in PUBLICATION_KEYS
                for key in ("itemprop", "property", "name")
            )
            and not marked_update(node)
            and not unrelated(node)
            and (day := metadata_day(date_text(node)))
        ):
            declared.add(day)
    if declared:
        return next(iter(declared)) if len(declared) == 1 else None
    headings = list(page.iter("h1"))
    if len(headings) != 1:
        return None
    heading = headings[0]
    header = next(heading.iterancestors("header"), None)
    candidates = beside_title(header) if header is not None else next_to_heading(heading)
    days = {day for value in candidates if (day := metadata_day(value))}
    return next(iter(days)) if len(days) == 1 else None
