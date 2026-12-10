from pathlib import Path

import pytest

from infonium import digest_windows, pdf
from infonium.anchor import Citation
from infonium.citing import DraftStatement, GivenDocument, numbered_blocks
from infonium.digest import DraftDigest, DraftSection, SectionForm, grounded_sections
from infonium.digest_windows import digest_for_blocks
from infonium.document import Block, Document, Figure, PagePlace, Paragraph
from infonium.language_model import StructuredCompletion
from infonium.mineru import (
    FileToParse,
    LayerPages,
    ParsedPage,
    ParsedPages,
    PicturePages,
    RegionType,
)
from infonium.pdfium import stored_file
from tests.test_pdf import (
    BLUE,
    LETTER,
    RED,
    body,
    drawn_pdf,
    filled,
    group,
    holds,
    picture_of,
    text_region,
    written,
)


def test_windowed_pdf_keeps_original_pages_text_and_figures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text_box = (30.0, 20.0, 210.0, 50.0)
    box = (40.0, 100.0, 180.0, 250.0)
    file = drawn_pdf(
        tmp_path / "book.pdf",
        [
            (LETTER, 0, written(f"Page {n}", text_box) + " " + filled(RED if n % 2 else BLUE, box))
            for n in range(5)
        ],
    )
    monkeypatch.setattr(pdf, "PAGES_PER_WINDOW", 2)
    handed: list[Path] = []

    def parsed(request: FileToParse, count: int) -> ParsedPages:
        assert count == (1 if len(handed) == 2 else 2)
        assert all(not chunk.exists() for chunk in handed)
        handed.append(request.file)
        stored = stored_file(request.file)
        pages = [
            ParsedPage.model_validate(
                {
                    "page_idx": n,
                    "page_size": list(LETTER),
                    "preproc_blocks": [
                        text_region(0, text_box, p.text.strip()),
                        group(RegionType.IMAGE, [body(RegionType.IMAGE_BODY, box)]),
                    ],
                    "para_blocks": [],
                    "discarded_blocks": [],
                }
            )
            for n, p in enumerate(stored.pages)
        ]
        if len(handed) == 2:
            return PicturePages(pages=pages, line_boxes={n: [text_box] for n in range(count)})
        return LayerPages(pages=pages)

    monkeypatch.setattr(pdf, "parsed_pages", parsed)
    result = pdf.extract_pdf(file, "book.pdf", tmp_path / "engine", tmp_path)
    assert len(handed) == 3 and all(not path.exists() for path in handed)
    for n in range(5):
        words, figure = result.blocks[2 * n : 2 * n + 2]
        assert words.text == f"Page {n}"
        assert {place.page for place in words.places if isinstance(place, PagePlace)} == {n}
        assert isinstance(figure, Figure)
        assert holds(picture_of(result, 2 * n + 1), "red" if n % 2 else "blue")


def document_with(texts: list[str]) -> Document:
    blocks: list[Block] = [Paragraph(text=text, marks=[]) for text in texts]
    return Document(
        id="doc",
        item_id="item",
        extractor="pdf/1",
        snapshot="hash",
        media_type="application/pdf",
        blocks=blocks,
    )


def test_long_pdf_digests_bound_every_prompt_and_keep_its_original_citations() -> None:
    texts = [f"Evidence {n}: " + '海岸"\n' * 500 for n in range(36)]
    texts[17] += "岩" * 18000
    doc = document_with(texts)
    calls: list[GivenDocument] = []

    def ask(instructions: str, prompt: str) -> StructuredCompletion[DraftDigest]:
        assert len(prompt.encode()) <= digest_windows.SOURCE_BYTES
        source = GivenDocument.model_validate_json(prompt)
        calls.append(source)
        cites = []
        for block in source.blocks:
            quote = block.text[:18]
            assert quote in doc.blocks[block.block].text
            cites.append(Citation(block_number=block.block, quote=quote))
        section = DraftSection(
            title="Section",
            form=SectionForm.LIST,
            statements=[DraftStatement(text="Statement", citations=cites)],
        )
        return StructuredCompletion(
            output=DraftDigest(sections=[section]), input_tokens=42, output_tokens=12
        )

    result = digest_for_blocks("Book", doc, "Summarise", ask)
    assert len(calls) > 2
    assert set(range(len(texts))) == {b.block for call in calls[:-1] for b in call.blocks}
    assert any(b.block == 35 for b in calls[-1].blocks)
    assert result.input_tokens == 42 * len(calls)
    assert result.output_tokens == 12 * len(calls)
    statement = grounded_sections(doc, result.output)[0].statements[0]
    assert statement.lost_citations == 0 and statement.anchors


def test_short_pdf_keeps_its_single_prompt() -> None:
    doc = document_with(["one", "two"])
    prompts = []

    def ask(instructions: str, prompt: str) -> StructuredCompletion[DraftDigest]:
        prompts.append((instructions, prompt))
        return StructuredCompletion(
            output=DraftDigest(sections=[]), input_tokens=1, output_tokens=1
        )

    digest_for_blocks("Short", doc, "Summarise", ask)
    assert prompts == [("Summarise", numbered_blocks("Short", doc))]
