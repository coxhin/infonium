from pathlib import Path

import pikepdf
import pytest
from pikepdf import Dictionary, Name

from infonium import digest_windows, pdf
from infonium.anchor import Citation, anchors_of
from infonium.citing import DraftStatement, GivenDocument, numbered_blocks
from infonium.digest import DraftDigest, DraftSection, SectionForm, grounded_sections
from infonium.digest_windows import digest_for_blocks
from infonium.document import Block, Document, Figure, ListItem, PagePlace, Paragraph
from infonium.language_model import StructuredCompletion
from infonium.mineru import (
    FileToParse,
    LayerPages,
    ParsedPage,
    ParsedPages,
    PicturePages,
    RegionType,
    ReportWindow,
    UnparsedFile,
)
from infonium.pdfium import open_page, stored_file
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


@pytest.mark.parametrize("missing_middle_page", [False, True], ids=["first-read", "retry"])
def test_windowed_pdf_keeps_original_pages_text_and_figures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_middle_page: bool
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

    def parsed(request: FileToParse, count: int, report_window: ReportWindow | None) -> ParsedPages:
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
        if len(handed) == 2 and missing_middle_page:
            (request.folder / "partial-engine-output").write_bytes(b"incomplete")
            return LayerPages(pages=pages[:-1])
        if len(handed) == 2:
            return PicturePages(pages=pages, line_boxes={n: [text_box] for n in range(count)})
        return LayerPages(pages=pages)

    monkeypatch.setattr(pdf, "parsed_pages", parsed)
    if missing_middle_page:
        with pytest.raises(UnparsedFile, match="missing or out-of-order"):
            pdf.extract_pdf(file, "book.pdf", tmp_path / "engine", tmp_path)
        assert len(handed) == 2
        assert all(not path.parent.exists() for path in handed)
        assert list(tmp_path.iterdir()) == [file]
        handed.clear()
        missing_middle_page = False
    result = pdf.extract_pdf(file, "book.pdf", tmp_path / "engine", tmp_path)
    assert len(handed) == 3 and all(not path.exists() for path in handed)
    for n in range(5):
        words, figure = result.blocks[2 * n : 2 * n + 2]
        assert words.text == f"Page {n}"
        assert {place.page for place in words.places if isinstance(place, PagePlace)} == {n}
        assert isinstance(figure, Figure)
        assert holds(picture_of(result, 2 * n + 1), "red" if n % 2 else "blue")
    # A citation in the last window still lands on the original fifth page after a retry.
    doc = Document(
        id="book",
        item_id="item",
        extractor="pdf/1",
        snapshot="hash",
        media_type="application/pdf",
        blocks=result.blocks,
    )
    [anchor] = anchors_of(doc, [Citation(block_number=8, quote="Page 4")])
    assert anchor.block_number == 8
    assert {p.page for p in doc.blocks[anchor.block_number].places if isinstance(p, PagePlace)} == {
        4
    }


@pytest.mark.parametrize("count", [64, 65])
def test_layered_pdf_hands_only_visible_words_and_drawing_to_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    file = tmp_path / "revision.pdf"
    with pikepdf.new() as original:
        font = original.make_indirect(
            Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica)
        )
        hidden = original.make_indirect(Dictionary(Type=Name.OCG, Name="Earlier revision"))
        original.Root.OCProperties = Dictionary(
            OCGs=[hidden], D=Dictionary(BaseState=Name.ON, OFF=[hidden], Order=[hidden])
        )
        form = original.make_stream(
            b"1 0 0 rg 5 5 30 30 re f BT /F1 10 Tf 5 40 Td (Withdrawn) Tj ET"
        )
        form.Type, form.Subtype, form.BBox = Name.XObject, Name.Form, [0, 0, 100, 100]
        form.Resources = Dictionary(Font=Dictionary(F1=font))
        form.OC = hidden
        for _ in range(count):
            page = original.add_blank_page(page_size=(100, 100))
            page.Resources = Dictionary(Font=Dictionary(F1=font), XObject=Dictionary(Edit=form))
            page.Contents = original.make_stream(
                b"0 0 1 rg 5 5 30 30 re f BT /F1 10 Tf 8 65 Td (- Published) Tj ET /Edit Do"
            )
        original.save(file)

    def parsed(request: FileToParse, size: int, report_window: ReportWindow | None) -> ParsedPages:
        pages = []
        for number, saved in enumerate(stored_file(request.file).pages):
            assert saved.text.strip() == "- Published"
            with open_page(request.file, number) as shown:
                assert shown.drawn((0, 0, 1, 1), 1).getpixel((20, 80)) == (0, 0, 255)
            pages.append(
                ParsedPage.model_validate(
                    {
                        "page_idx": number,
                        "page_size": [100, 100],
                        "preproc_blocks": [text_region(0, (8, 25, 75, 35), saved.text.strip())],
                        "para_blocks": [],
                        "discarded_blocks": [],
                    }
                )
            )
        assert len(pages) == size
        return LayerPages(pages=pages)

    monkeypatch.setattr(pdf, "parsed_pages", parsed)
    original_bytes = file.read_bytes()
    result = pdf.extract_pdf(file, file.name, tmp_path / "engine", tmp_path)
    assert file.read_bytes() == original_bytes
    assert len(result.blocks) == count
    for number, block in enumerate(result.blocks):
        assert isinstance(block, ListItem) and block.text == "Published"
        assert not block.ordered and block.position == number + 1
        [place] = block.places
        assert isinstance(place, PagePlace) and place.page == number
        assert (place.left, place.top) == (0.08, 0.25)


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


def test_one_long_block_contracts_through_multiple_digest_rounds() -> None:
    # Every character of the table body occupies six bytes in JSON. All excerpts must keep
    # block zero, even the evidence at its very end after multiple rounds of reduction.
    ending = "Final audited total"
    text = "\x01" * 800_000 + ending
    doc = document_with([text])
    first_round = later_rounds = finals = 0

    def ask(instructions: str, prompt: str) -> StructuredCompletion[DraftDigest]:
        nonlocal first_round, later_rounds, finals
        assert len(prompt.encode()) <= digest_windows.SOURCE_BYTES
        part = GivenDocument.model_validate_json(prompt)
        assert all(b.block == 0 for b in part.blocks)
        if instructions.endswith(digest_windows.MAP_INSTRUCTIONS):
            if any(len(block.text) > digest_windows.EXCERPT_CHARACTERS for block in part.blocks):
                first_round += 1
            else:
                later_rounds += 1
            assert first_round + later_rounds < 200, "evidence reduction did not converge"
        else:
            finals += 1
            assert any(ending in block.text for block in part.blocks)
        statements = [
            DraftStatement(
                text="Total",
                citations=[
                    Citation(block_number=0, quote=ending if ending in b.text else b.text[-320:])
                ],
            )
            for b in part.blocks
        ]
        return StructuredCompletion(
            output=DraftDigest(
                sections=[DraftSection(title="Table", form=SectionForm.LIST, statements=statements)]
            ),
            input_tokens=1,
            output_tokens=1,
        )

    result = digest_for_blocks("Table", doc, "Summarise", ask)
    assert first_round > later_rounds > 1
    assert finals == 1
    assert result.input_tokens == first_round + later_rounds + finals
