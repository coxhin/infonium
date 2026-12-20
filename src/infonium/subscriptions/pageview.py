import re
from collections import Counter
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree
from pydantic import BaseModel

from infonium import browser as renderer
from infonium.document import UnreadableSource
from infonium.subscriptions.discovery import PAGE_LIMIT_BYTES
from infonium.subscriptions.feed import UnreadableFeed
from infonium.subscriptions.page_links import article_link, page_base, page_link

PAGE_CHANGED = "the page may have changed; choose the article list again"


class PageChoice(BaseModel):
    title: str
    address: str
    selector: str


class PageGroup(BaseModel):
    label: str
    items: list[PageChoice]
    count: int


def dynamic_page(address: str, browser: Path) -> tuple[str, str]:
    # Run before the feed parser sets its own data limit. The renderer checks its
    # confinement on every launch and bounds time, memory, disk and the resulting DOM.
    if page_link(address, "") is None:
        raise UnreadableFeed("give a public web address")
    with TemporaryDirectory() as work:
        try:
            page = renderer.rendered_page(address, Path(work), browser)
        except UnreadableSource as failure:
            raise UnreadableFeed(str(failure), failure.shared) from failure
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
NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_-]{0,47}")
CARDS = {"article", "li", "tr"}
OUTSIDE = {"nav", "footer", "aside", "template", "noscript", "script", "style"}
MENU = re.compile(r"(?:^|[-_ ])(?:menu|nav|pagination|breadcrumbs?|pager)(?:$|[-_ ])", re.I)


def in_list(link: etree._Element) -> bool:
    # Headers in articles often hold the headline. Skip a site's masthead only.
    article = any(node.tag == "article" for node in link.iterancestors())
    for node in (link, *link.iterancestors()):
        if (
            node.tag in OUTSIDE
            or (node.tag == "header" and not article)
            or node.get("role") in {"navigation", "menu"}
            or "hidden" in node.attrib
            or node.get("aria-hidden") == "true"
            or MENU.search(node.get("class", "")[:200])
        ):
            return False
    return True


def card_selector(card: etree._Element) -> str:
    # Keep the surrounding list's name, not the card's id (often a posting key).
    # Use only names in the feed rule grammar. A malformed class must never add
    # another step to a selector.
    parts = [str(card.tag)]
    if not NAME.fullmatch(parts[0]):
        return ""
    for parent in islice(card.iterancestors(), 5):
        tag = str(parent.tag)
        if not NAME.fullmatch(tag) or tag in {"body", "html"}:
            break
        mark = parent.get("id", "")
        classes = parent.get("class", "")[:256].split()
        name = next((word for word in classes if NAME.fullmatch(word)), "")
        if NAME.fullmatch(mark):
            parts.append(f"#{mark}")
            break
        parts.append(f"{tag}.{name}" if name else tag)
        if name or tag == "main":
            break
    return " > ".join(reversed(parts))


def list_name(card: etree._Element) -> str:
    for container in islice(card.iterancestors(), 3):
        if name := container.get("aria-label"):
            return " ".join(name.split())[:80]
        for heading in islice(container, 5):
            if heading.tag in {"h1", "h2", "h3"}:
                return " ".join("".join(heading.itertext()).split())[:80]
        if container.tag in {"body", "main"}:
            break
    return ""


def page_groups(html: str, address: str) -> list[PageGroup]:
    tree = etree.HTML(html.encode(), parser=etree.HTMLParser(encoding="utf-8"))
    if tree is None:
        return []
    base = page_base(tree, address)
    # Count only siblings with a link. In unmarked lists the closest repeated
    # wrapper usually carries the date and summary alongside the headline.
    links = [link for link in islice(tree.iter("a"), LINK_LIMIT) if in_list(link)]
    paths = [[link, *islice(link.iterancestors(), 6)] for link in links]
    siblings = Counter(
        (node.getparent(), node.tag) for node in {node for path in paths for node in path}
    )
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
        selector = card_selector(card)
        if not selector or len(selector) > 256:
            continue
        choice = article_link(card, base)
        if choice is None:
            continue
        title, target = choice
        if target == address or target in addresses.setdefault(selector, set()):
            continue
        addresses[selector].add(target)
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

    return [groups[key] for key in sorted(groups, key=rank, reverse=True)[:GROUP_LIMIT]]
