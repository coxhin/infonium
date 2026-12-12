"""Recover article order from page positions without moving any source blocks."""

from itertools import pairwise

from infonium.document import Document, Heading, PagePlace
from infonium.pdf_outline import END_MARKS, page_of


def article_start(document: Document, title: int) -> int:
    blocks = document.blocks
    page = page_of(blocks[title])
    if page is None:
        return title
    # A kicker can be a separate heading, or a short line immediately
    # above the title. Do not include a caption separated by a figure.
    start = title
    if title:
        prior = blocks[title - 1]
        prior_box = next((p for p in prior.places if isinstance(p, PagePlace)), None)
        title_box = next(p for p in blocks[title].places if isinstance(p, PagePlace))
        if (
            prior_box is not None
            and prior_box.page == page
            and prior_box.top <= title_box.top
            and 0 < len(prior.text.strip()) <= 90
            and not prior.text.rstrip().endswith((*END_MARKS, ".", "!", "?", "。"))
        ):
            start = title - 1
    # A section label can be separated from the headline by a lead illustration.
    # Keep it on this page instead of extending the preceding article onto a new page.
    if start >= 2 and not blocks[start - 1].text.strip():
        label = blocks[start - 2]
        if (
            page_of(label) == page
            and len(label.text) <= 60
            and (start == 2 or page_of(blocks[start - 3]) != page)
        ):
            start -= 2
    # Columns can put the first paragraphs ahead of their display title.
    # Only reclaim them when there is an explicit end to the preceding work.
    paragraphs = 0
    for i in range(title - 1, max(-1, title - 9), -1):
        b = blocks[i]
        if not b.text.strip():
            continue
        if b.text.rstrip().endswith(END_MARKS):
            if paragraphs >= 2:
                return next(k for k in range(i + 1, title + 1) if blocks[k].text.strip())
            break
        if page_of(b) != page or isinstance(b, Heading):
            break
        if len(b.text) > 90:
            paragraphs += 1
    return start


def continued_below(document: Document, left: list[int], right: list[int]) -> set[int]:
    # A second article may occupy a panel across the upper right columns while
    # the first continues underneath it. Look for a shared gutter on both sides
    # of that panel and a column of unfinished text reaching past it on the left.
    blocks = document.blocks
    if not left or not right:
        return set()
    page = page_of(blocks[right[0]])
    if page is None or page_of(blocks[left[-1]]) != page:
        return set()
    last = blocks[left[-1]]
    if last.text.rstrip().endswith((*END_MARKS, ".", "!", "?", "。", "\uff01", "\uff1f")):
        return set()
    places = [p for p in last.places if isinstance(p, PagePlace) and p.page == page]
    if not places:
        return set()
    edge = max(p.left + p.width for p in places)
    bottom = max(p.top + p.height for p in places)
    # Group comparable lines by column, excluding headings spanning two columns.
    columns: dict[float, list[tuple[int, float, float]]] = {}
    for n in right:
        block = blocks[n]
        if not block.text.strip():
            continue
        boxes = [p for p in block.places if isinstance(p, PagePlace) and p.page == page]
        if not boxes:
            break
        x = min(p.left for p in boxes)
        if x < edge - 0.01:
            return set()
        if isinstance(block, Heading):
            continue
        column_left = next((c for c in columns if abs(c - x) < 0.055), x)
        columns.setdefault(column_left, []).append(
            (n, min(p.top for p in boxes), max(p.top + p.height for p in boxes))
        )
    if len(columns) < 2:
        return set()
    gaps = []
    for column in columns.values():
        # The last run in each column should reach the foot of the first article.
        if abs(column[-1][2] - bottom) > 0.045:
            return set()
        gaps.append(
            [
                (top, n)
                for (_, _, end), (n, top, _) in pairwise(column)
                if top - end > 0.014 and top < bottom - 0.05
            ]
        )
    for y, _ in reversed(gaps[0]):
        if all(any(abs(top - y) < 0.012 for top, _ in group) for group in gaps[1:]):
            return {n for col in columns.values() for n, top, _ in col if top >= y - 0.012}
    return set()


def memberships(document: Document, titles: list[int], omit: set[int]) -> list[list[int]]:
    blocks = document.blocks
    starts = []
    for i, title in enumerate(titles):
        start = article_start(document, title)
        starts.append(start if not i or start > titles[i - 1] else title)
    parts = []
    for start, end in pairwise([*starts, len(blocks)]):
        parts.append(
            [
                n
                for n in range(start, end)
                if page_of(blocks[n]) not in omit and blocks[n].text.strip()
            ]
        )
    return parts


def rejoin_columns(document: Document, parts: list[list[int]]) -> None:
    for left, right in pairwise(parts):
        moved = continued_below(document, left, right)
        if moved and right[0] not in moved:
            left.extend(n for n in right if n in moved)
            right[:] = [n for n in right if n not in moved]
