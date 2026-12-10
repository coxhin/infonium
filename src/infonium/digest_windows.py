"""Write a digest of a PDF in bounded requests while retaining its original block numbers."""

from collections.abc import Callable, Iterable, Iterator
from itertools import chain

from infonium.citing import GivenBlock, GivenDocument, given_block, given_json, numbered_blocks
from infonium.digest import DraftDigest
from infonium.document import PDF_MEDIA_TYPE, Document
from infonium.language_model import StructuredCompletion

# Limit encoded source bytes, including JSON escaping, independent of the source language.
SOURCE_BYTES = 48_000
EXCERPT_CHARACTERS = 320
MAP_INSTRUCTIONS = (
    "\nThis is part of a longer source. Select distinct, important points throughout this part. "
    "Quote the original blocks precisely so their evidence can be used in the overall digest."
)
Ask = Callable[[str, str], StructuredCompletion[DraftDigest]]


def size(text: str) -> int:
    return len(text.encode("utf-8"))


def source_parts(block: GivenBlock, room: int) -> Iterator[GivenBlock]:
    if size(given_json(block)) <= room:
        yield block
        return
    # In JSON even a single control character can take six bytes. Cut a long table or
    # paragraph into contiguous excerpts, all still cited under that one original number.
    width = max(1, (room - size(given_json(block.model_copy(update={"text": ""})))) // 6)
    for start in range(0, len(block.text), width):
        yield block.model_copy(update={"text": block.text[start : start + width]})


def windows(title: str, blocks: Iterable[GivenBlock]) -> Iterator[GivenDocument]:
    doc = GivenDocument(title=title, blocks=[])
    # One byte per comma, and room for the title and both ends of the JSON object.
    room = SOURCE_BYTES - size(given_json(doc)) - 1
    used = 0
    for block in blocks:
        for part in source_parts(block, room):
            cost = size(given_json(part)) + 1
            if doc.blocks and (used + cost > room or (part.heading and used > room * 3 // 4)):
                yield doc
                doc = GivenDocument(title=title, blocks=[])
                used = 0
            doc.blocks.append(part)
            used += cost
    if doc.blocks:
        yield doc


def evidence(part: GivenDocument, draft: DraftDigest) -> list[GivenBlock]:
    # Only exact source substrings travel to the next round. Never present generated
    # commentary as source text. Each input window has an equal maximum evidence budget.
    by_number: dict[int, list[GivenBlock]] = {}
    for block in part.blocks:
        by_number.setdefault(block.block, []).append(block)
    excerpts: list[GivenBlock] = []
    seen: set[tuple[int, str]] = set()
    used = 0
    for section in draft.sections:
        for statement in section.statements:
            for cite in statement.citations:
                quote = cite.quote.strip()
                for block in by_number.get(cite.block_number, []):
                    if not quote or quote not in block.text:
                        continue
                    text = quote[:EXCERPT_CHARACTERS]
                    key = (block.block, text)
                    if key in seen:
                        break
                    snippet = block.model_copy(update={"text": text})
                    cost = size(given_json(snippet)) + 1
                    if used + cost > SOURCE_BYTES // 8:
                        break
                    used += cost
                    excerpts.append(snippet)
                    seen.add(key)
                    break
    if excerpts:
        return excerpts
    # Some model replies lack usable citations. Keep source from across the window so the
    # next round can still represent it, including the final window of a document.
    return [
        part.blocks[n].model_copy(update={"text": part.blocks[n].text[:EXCERPT_CHARACTERS]})
        for n in sorted({0, len(part.blocks) // 2, len(part.blocks) - 1})
    ]


def digest_for_blocks(
    title: str,
    document: Document,
    instructions: str,
    ask: Ask,
    start: int = 0,
    stop: int | None = None,
) -> StructuredCompletion[DraftDigest]:
    if document.media_type != PDF_MEDIA_TYPE and start == 0 and stop is None:
        return ask(instructions, numbered_blocks(title, document))
    # Even a malformed PDF title cannot consume the entire budget. Ordinary titles, and
    # the prompts of short PDFs, are preserved.
    title = title[: min(1000, SOURCE_BYTES // 24)]
    blocks = (
        given_block(n, document.blocks[n], document.blocks[n].text, document.speakers)
        for n in range(start, len(document.blocks) if stop is None else stop)
        if document.blocks[n].text
    )
    batches = windows(title, blocks)
    first = next(batches, GivenDocument(title=title, blocks=[]))
    second = next(batches, None)
    inputs = outputs = 0
    while second is not None:
        excerpts = []
        for part in chain((first, second), batches):
            reply = ask(instructions + MAP_INSTRUCTIONS, given_json(part))
            inputs += reply.input_tokens
            outputs += reply.output_tokens
            excerpts.extend(evidence(part, reply.output))
        batches = windows(title, excerpts)
        first = next(batches)
        second = next(batches, None)
    final = ask(instructions, given_json(first))
    return StructuredCompletion(
        output=final.output,
        input_tokens=inputs + final.input_tokens,
        output_tokens=outputs + final.output_tokens,
    )
