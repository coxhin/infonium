import re
from collections import Counter
from itertools import islice
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from threading import Event

from lxml import etree
from lxml.cssselect import CSSSelector
from pydantic import BaseModel

from infonium import browser as renderer
from infonium.document import UnreadableSource
from infonium.subscriptions.discovery import PAGE_LIMIT_BYTES
from infonium.subscriptions.feed import UnreadableFeed
from infonium.subscriptions.page_links import article_link, link_key, page_base, page_link, text_of

PAGE_CHANGED = "the page may have changed; choose the article list again"


class PageChoice(BaseModel):
    title: str
    address: str
    selector: str


class PageGroup(BaseModel):
    label: str
    items: list[PageChoice]
    count: int


def dynamic_page(address: str, browser: Path, given_up: Event | None = None) -> tuple[str, str]:
    # Run before the feed parser sets its own data limit. The renderer checks its
    # confinement on every launch and bounds time, memory, disk and the resulting DOM.
    if page_link(address, "") is None:
        raise UnreadableFeed("give a public web address")
    with TemporaryDirectory() as work:
        try:
            page = renderer.rendered_page(address, Path(work), browser, given_up)
        except UnreadableSource as failure:
            raise UnreadableFeed(str(failure), failure.shared) from failure
        except (CalledProcessError, OSError) as failure:
            raise UnreadableFeed("the browser could not load the page") from failure
        if page_link(page.address, "") is None:
            raise UnreadableFeed("the browser did not reach a public web address")
        if page.broken_off_by_network:
            raise UnreadableFeed("a network change interrupted the page")
        if page.file.stat().st_size > PAGE_LIMIT_BYTES:
            raise UnreadableFeed("the rendered page is too large")
        return page.address, page.file.read_text(encoding="utf-8-sig")


def check_page_matches(matched: int, usable: int) -> None:
    # An empty check must not replace the last working list. It can also be a
    # temporary landing page, so leave the saved rule in place for the next check.
    if not matched or not usable:
        raise UnreadableFeed(PAGE_CHANGED)


# Bound the work spent looking for repeated cards, and the samples that cross
# into the reader. A card with several links contributes just one article.
LINK_LIMIT = 3000
GROUP_LIMIT = 12
SAMPLE_LIMIT = 5
MOST_POSTINGS = 500
NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_-]{0,47}")
CARDS = {"article", "li", "tr"}
OUTSIDE = {"nav", "footer", "aside", "template", "noscript", "script", "style"}
MENU = re.compile(r"(?:^|[-_ ])(?:menu|nav|pagination|breadcrumbs?|pager)(?:$|[-_ ])", re.I)


DISPLAY_NONE = re.compile(r"(?:^|;)\s*display\s*:\s*none\s*(?:!\s*important\s*)?(?:;|$)", re.I)


def clean_list(tree: etree._Element, *, picked: bool) -> None:
    # Remove whole subtrees before choosing links, including links in a menu
    # inside a card. Never mutate the iterator while looking for hidden siblings.
    def excluded(node: etree._Element) -> bool:
        if node.tag in {"template", "noscript"} or "hidden" in node.attrib:
            return True
        if node.get("aria-hidden", "").lower() == "true":
            return True
        if not picked:
            return False
        if DISPLAY_NONE.search(node.get("style", "")):
            return True
        # An article's own header often holds its headline.
        if node.tag == "header" and not any(p.tag == "article" for p in node.iterancestors()):
            return True
        return (
            node.tag in OUTSIDE
            or node.get("role", "").lower() in {"navigation", "menu"}
            or bool(MENU.search(node.get("class", "")[:200]))
        )

    for node in [node for node in tree.iter(etree.Element) if excluded(node)]:
        node.clear(keep_tail=True)


def classes(node: etree._Element) -> list[str]:
    return sorted(word for word in node.get("class", "")[:256].split() if NAME.fullmatch(word))


def card_selector(card: etree._Element, name: str) -> str:
    # Keep the surrounding list's name, not the card's id (often a posting key).
    # Use only names in the feed rule grammar. A malformed class must never add
    # another step to a selector.
    parts = [str(card.tag)]
    if not NAME.fullmatch(parts[0]):
        return ""
    if name:
        parts[0] += f".{name}"
    for parent in islice(card.iterancestors(), 5):
        tag = str(parent.tag)
        if not NAME.fullmatch(tag) or tag == "html":
            break
        mark = parent.get("id", "")
        if NAME.fullmatch(mark):
            parts.append(f"#{mark}")
            break
        # Two sections may share a list class. Keep walking to the section's
        # id, even when the nested list already carries that class.
        names = classes(parent)
        parts.append(f"{tag}.{names[0]}" if names and tag != "body" else tag)
        if tag in {"body", "main"}:
            break
    return " > ".join(reversed(parts))


def list_name(card: etree._Element) -> str:
    for container in islice(card.iterancestors(), 3):
        if name := container.get("aria-label"):
            return " ".join(name.split())[:80]
        for heading in islice(container, 5):
            if heading.tag in {"h1", "h2", "h3"}:
                return text_of(heading)[:80]
        if container.tag in {"body", "main"}:
            break
    return ""


def page_groups(html: str | etree._Element, address: str) -> list[PageGroup]:
    tree = (
        etree.HTML(html.encode(), parser=etree.HTMLParser(encoding="utf-8"))
        if isinstance(html, str)
        else html
    )
    if tree is None:
        return []
    if isinstance(html, str):
        clean_list(tree, picked=True)
    base = page_base(tree, address)
    # Count only siblings with a link. In unmarked lists the closest repeated
    # wrapper usually carries the date and summary alongside the headline.
    links = islice(tree.iter("a"), LINK_LIMIT)
    paths = [[link, *islice(link.iterancestors(), 6)] for link in links]
    nodes = {node for path in paths for node in path}
    siblings = Counter((node.getparent(), node.tag) for node in nodes)
    shared = Counter(
        (node.getparent(), node.tag, name) for node in nodes for name in set(classes(node))
    )
    site = link_key(address)
    groups: dict[str, PageGroup] = {}
    seen: set[etree._Element] = set()
    addresses: dict[str, set[str]] = {}
    scores: dict[str, int] = {}
    for path in paths:
        repeated = [node for node in path if siblings[node.getparent(), node.tag] > 1]
        card = next((node for node in repeated if node.tag in CARDS), None)
        if card is None:
            card = repeated[0] if repeated else path[0]
        if card in seen:
            continue
        seen.add(card)
        # A class shared among siblings can separate columns or streams of
        # different kinds. A unique class would freeze this one posting.
        name = max(
            classes(card), key=lambda mark: shared[card.getparent(), card.tag, mark], default=""
        )
        selector = card_selector(card, name if shared[card.getparent(), card.tag, name] > 1 else "")
        if not selector or len(selector) > 256:
            continue
        choice = article_link(card, base)
        if choice is None:
            continue
        title, target = choice
        key = link_key(target)
        if key == site or key in addresses.setdefault(selector, set()):
            continue
        addresses[selector].add(key)
        if selector not in groups:
            groups[selector] = PageGroup(label=list_name(card), items=[], count=0)
            scores[selector] = (
                10 * (card.tag == "article")
                + 5 * (card.tag in CARDS)
                + 5 * (card.find(".//time") is not None)
                + 3 * any(node.tag == "main" for node in card.iterancestors())
            )
        group = groups[selector]
        group.count += 1
        if group.count <= SAMPLE_LIMIT:
            group.items.append(PageChoice(title=title[:180], address=target, selector=selector))

    def rank(selector: str) -> tuple[bool, float]:
        group = groups[selector]
        typical = sum(min(30, len(item.title)) for item in group.items) / len(group.items)
        return group.count > 1, scores[selector] + typical + min(10, group.count)

    # A plain selector can include cards which also have their own, more
    # specific candidate. Count and sample the actual selection, bounded to
    # the few suggestions shown and the number of articles a check keeps.
    suggestions = []
    for written in sorted(groups, key=rank, reverse=True)[:GROUP_LIMIT]:
        selected = CSSSelector(written, translator="html")(tree)
        matches = PageGroup(label=groups[written].label, items=[], count=0)
        targets = {site}
        for item in selected:
            choice = article_link(item, base)
            if choice is None:
                continue
            title, target = choice
            key = link_key(target)
            if key in targets:
                continue
            targets.add(key)
            matches.count += 1
            if matches.count <= SAMPLE_LIMIT:
                matches.items.append(
                    PageChoice(title=title[:180], address=target, selector=written)
                )
            if matches.count >= MOST_POSTINGS:
                break
        if matches.count:
            suggestions.append(matches)
    return suggestions
