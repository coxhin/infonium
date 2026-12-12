"""Structural clues for identifying contributions without submitting a whole PDF."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from infonium.document import Block, Document, Heading, PagePlace
from infonium.language_model import UnstructuredCompletion

OUTLINE_BYTES = 48_000
CONTENTS = re.compile(
    r"^(?:(?:table of )?contents|sommaire|inhalt(?:sverzeichnis)?|índice|"
    r"目录|目錄|目次|本期目[录錄])$",
    re.IGNORECASE,
)
# A PDF extractor may join several successive entries into a single paragraph.
PAGE_BEFORE = re.compile(r"(?<!\S)([0-9]{1,5})(?=\s+\D)")
PAGE_AFTER = re.compile(r"^(.+?)[.·…\s]{2,}([0-9]{1,5})$")
END_MARKS = ("■", "◆", "▪", "◼", "∎", "□")


ATTRIBUTION = re.compile(
    r"^(?:by\s+|author[s]?\s*[:\uff1a]|[文图圖]\s*[/\uff0f|\uff5c]|作者\s*[:\uff1a]|致\S|Dear\s+)|"
    r"(?:\s[—\u2013]\s|\bfirst published\b|原载|原載|署名|^摘要\s*[:\uff1a]|^abstract\b|^doi\s*:)",
    re.IGNORECASE,
)


def page_of(block: Block) -> int | None:
    return next((place.page for place in block.places if isinstance(place, PagePlace)), None)


def numbered_titles(text: str, pages: int) -> list[tuple[int, str]]:
    trailing = PAGE_AFTER.fullmatch(text)
    if trailing and 0 < int(trailing[2]) <= pages:
        return [(int(trailing[2]) - 1, trailing[1])]
    if not PAGE_BEFORE.match(text):
        return []
    starts: list[re.Match[str]] = []
    for match in PAGE_BEFORE.finditer(text):
        # A quantity inside a title can look like the next page number.
        if 0 < int(match[1]) <= pages and (not starts or int(match[1]) >= int(starts[-1][1])):
            starts.append(match)
    return [
        (
            int(m[1]) - 1,
            text[m.end() : starts[i + 1].start() if i + 1 < len(starts) else None].strip(),
        )
        for i, m in enumerate(starts)
    ]


def line_height(block: Block) -> float:
    return max((p.height for p in block.places if isinstance(p, PagePlace)), default=0.0)


@dataclass
class Index:
    entries: dict[int, list[str]]
    headings: dict[int, list[int]]
    likely: list[int]
    periodical: bool

    def inserts(self, document: Document) -> set[int]:
        # A large display headline on a short unlisted page is typical of a full-page ad.
        height = median(line_height(document.blocks[n]) for n in self.likely)
        sizes: dict[int, int] = defaultdict(int)
        for b in document.blocks:
            p = page_of(b)
            if p is not None:
                sizes[p] += len(b.text)
        return {
            p
            for p, ids in self.headings.items()
            if p not in self.entries
            and sizes[p] < 1400
            and any(line_height(document.blocks[n]) > height * 1.5 for n in ids)
        }

    def prompt(self, document: Document) -> str:
        # Include heading candidates on unlisted pages too: a continuation may have
        # its own title and an intervening full-page advert is not part of either work.
        lines = []
        likely = set(self.likely)
        for page, headings in self.headings.items():
            options = [[n, n in likely, document.blocks[n].text.strip()[:160]] for n in headings]
            lines.append(row([page + 1, self.entries.get(page, []), options]))
        return bounded(lines)


def index_of(document: Document) -> Index | None:
    blocks = document.blocks
    pages = [page_of(b) for b in blocks]
    contents = {
        p
        for b, p in zip(blocks, pages, strict=True)
        if p is not None and CONTENTS.fullmatch(b.text.strip())
    }
    if not contents:
        return None
    entries: dict[int, list[str]] = defaultdict(list)
    headings: dict[int, list[int]] = defaultdict(list)
    count = max(p for p in pages if p is not None) + 1
    for i, (b, p) in enumerate(zip(blocks, pages, strict=True)):
        if p is None:
            continue
        if p in contents:
            for number, label in numbered_titles(b.text.strip(), count):
                if label and number not in contents:
                    entries[number].append(label[:140])
        elif isinstance(b, Heading) and b.text.strip():
            headings[p].append(i)
    # Page numbers on paper can differ from those in the file. Do not force an
    # alignment when its contents cannot be corroborated by actual headings.
    if len(entries) < 2 or len(entries.keys() & headings.keys()) < len(entries) * 0.9:
        return None
    likely = []
    for p, ids in headings.items():
        if p not in entries:
            continue

        def rank(n: int) -> tuple[int, float, int]:
            b = blocks[n]
            assert isinstance(b, Heading)
            # An article's short eyebrow can have the same level as its larger title.
            follows_end = any(
                b.text.rstrip().endswith(END_MARKS) for b in blocks[max(0, n - 2) : n]
            )
            return (
                -b.level,
                round(line_height(b), 2),
                int(follows_end) + int(n > 0 and isinstance(blocks[n - 1], Heading)),
            )

        likely.extend(sorted(sorted(ids, key=rank, reverse=True)[: len(entries[p])]))
    # Automatic recovery needs evidence beyond a numbered table of contents:
    # repeated end marks and separate contributions starting on the same page.
    periodical = (
        any(len(labels) > 1 for labels in entries.values())
        and sum(b.text.rstrip().endswith(END_MARKS) for b in blocks) >= 3
        and len(likely) == sum(map(len, entries.values()))
    )
    return Index(dict(entries), dict(headings), likely, periodical)


def row(values: list[object]) -> str:
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def bounded(lines: list[str]) -> str:
    text = "\n".join(lines)
    if len(text.encode()) > OUTLINE_BYTES:
        raise UnstructuredCompletion("the PDF outline exceeds the identification budget")
    return text


def excerpt(text: str, size: int) -> str:
    if len(text) <= size:
        return text
    return text[: size // 2] + " … " + text[-(size // 2) :]


def sparse_outline(document: Document) -> str:
    # In an unindexed source the opener and sign-off may be the only evidence.
    # Prefer titles and bylines, then short boundaries over ordinary middles.
    blocks = document.blocks
    chosen: dict[int, str] = {}
    budget = OUTLINE_BYTES
    for priority in range(3):
        for n, b in enumerate(blocks):
            text = b.text.strip()
            if not text:
                continue
            level = b.level if isinstance(b, Heading) else None
            order = (
                0
                if level or ATTRIBUTION.search(text[:120])
                else 1
                if len(text) <= 120 or n in (0, len(blocks) - 1)
                else 2
            )
            if order != priority:
                continue
            if order == 2 and len(blocks) > 40:
                continue
            line = row([n, b.kind, level, page_of(b), excerpt(text, 160 if order == 0 else 96)])
            size = len(line.encode()) + 1
            if size > budget:
                if order == 0:
                    raise UnstructuredCompletion(
                        "the PDF headings exceed the identification budget"
                    )
                continue
            budget -= size
            chosen[n] = line
    return bounded([chosen[i] for i in sorted(chosen)])
