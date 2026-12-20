from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from infonium import browser as renderer
from infonium.document import UnreadableSource
from infonium.subscriptions.discovery import PAGE_LIMIT_BYTES
from infonium.subscriptions.feed import UnreadableFeed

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
    with TemporaryDirectory() as work:
        try:
            page = renderer.rendered_page(address, Path(work), browser)
        except UnreadableSource as failure:
            raise UnreadableFeed(str(failure), failure.shared) from failure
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


def page_groups(html: str, address: str) -> list[PageGroup]:
    return []
