import json
from datetime import UTC, datetime

import pytest

from infonium.document import PDF_MEDIA_TYPE, PagePlace, Paragraph, document_of
from infonium.library import LOCAL_OWNER, Read
from tests.model_standin import Reply
from tests.service import App, as_owner, keep_sources, numbered_blocks_asked


def pdf_revision(app: App, texts: list[str]) -> str:
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Volume", texts)])
    # Titles deliberately have the same layout as their neighbours. Both works start on the
    # same physical page, so the reader and digest must use original block addresses.
    blocks = [
        Paragraph(
            text=text,
            marks=[],
            places=[
                PagePlace(
                    page=0,
                    start=0,
                    end=len(text),
                    left=0,
                    top=0,
                    width=1,
                    height=0.1,
                )
            ],
        )
        for text in texts
    ]
    document = document_of(source.item, "pdf-test", "0" * 64, PDF_MEDIA_TYPE, list(blocks))
    with app.store.library(LOCAL_OWNER) as library:
        library.keep_document(document, datetime.now(UTC))
        item = library.item(source.item)
        assert isinstance(item.reading, Read)
        item.reading.document = document.id
        library.keep_item(item)
    return document.id


@pytest.mark.parametrize(
    "texts",
    [
        [
            "Proceedings",
            "Cooling the roof — A. Young",
            "Seven cool roofs saved energy.",
            "Lighting the lanes — L. Winter",
            "The measured lamps used much less electricity.",
        ],
        [
            "来往书札",
            "一九三六年秋寄友人",
            "今秋收成甚好。",
            "复春山居士",
            "上月来信已收。谨此作答。",
        ],
    ],
)
def test_independent_works_retain_source_ranges_and_separate_digests(
    app: App, texts: list[str]
) -> None:
    document = pdf_revision(app, texts)
    collection = f"/api/documents/{document}/collection"
    digest = f"/api/documents/{document}/works/3/digest"
    proposed = [
        {
            "first": n,
            "last": n + 1,
            "title": texts[n],
            "evidence_block": n,
            "evidence_quote": texts[n],
        }
        for n in (1, 3)
    ]
    app.model.reset(lambda asked: Reply(pieces=[json.dumps({"works": proposed})]))
    assert app.client.get(collection).json() is None
    result = app.client.post(collection)
    assert result.status_code == 200, result.text
    works = result.json()["works"]
    assert [work["first"] for work in works] == [1, 3]
    assert works[1]["last_page"] == works[0]["first_page"] == 0
    assert works[1]["opening"]["document_id"] == document
    assert works[1]["opening"]["block_number"] == 3
    assert app.client.post(collection).json() == result.json()
    assert len(app.model.asked()) == 1

    def draft(asked: object) -> Reply:
        # A wrong model citation to the other work's words cannot escape the work scope.
        citations = [{"block_number": 1, "quote": texts[4]}, {"block_number": 0, "quote": texts[2]}]
        return Reply(
            pieces=[
                json.dumps(
                    {
                        "sections": [
                            {
                                "title": "Summary",
                                "form": "list",
                                "statements": [{"text": texts[4], "citations": citations}],
                            }
                        ]
                    }
                )
            ]
        )

    app.model.reset(draft)
    assert app.client.get(digest).json() is None
    response = app.client.post(digest)
    assert response.status_code == 200, response.text
    assert [text for _, text in numbered_blocks_asked(app.model.asked()[0])] == texts[3:]
    statement = response.json()["sections"][0]["statements"][0]
    assert [(a["block_number"], a["document_id"]) for a in statement["anchors"]] == [(4, document)]
    assert statement["lost_citations"] == 1
    assert app.client.get(digest).json() == response.json()
    assert app.client.get(digest.replace("works/3", "works/1")).json() is None
    with app.store.library(LOCAL_OWNER) as library:
        item_id = library.owned_document(document).item_id
    offline = app.client.get(f"/api/items/{item_id}/offline")
    assert offline.status_code == 200
    assert f'<li><a href="#b3">{texts[3]}</a></li>' in offline.text
    quote = statement["anchors"][0]["quote"]
    assert f'<q><a href="#b4">{quote}</a></q>' in offline.text
    with as_owner("another-reader"):
        assert app.client.get(collection).status_code == 404
        assert app.client.get(digest).status_code == 404


@pytest.mark.parametrize(
    "proposed",
    [
        [],
        [
            {
                "first": 0,
                "last": 1,
                "title": "A",
                "evidence_block": 0,
                "evidence_quote": "A theory of tides",
            }
        ],
    ],
)
def test_chapters_and_ambiguous_boundaries_stay_one_work(
    app: App, proposed: list[dict[str, object]]
) -> None:
    document = pdf_revision(
        app,
        [
            "A theory of tides",
            "Chapter I",
            "We establish the tide model.",
            "Chapter II applies the preceding derivation.",
        ],
    )
    path = f"/api/documents/{document}/collection"
    app.model.reset(lambda asked: Reply(pieces=[json.dumps({"works": proposed})]))
    assert app.client.post(path).json() == {"works": []}
    assert app.client.get(path).json() == {"works": []}


def test_invalid_ranges_can_be_assessed_again(app: App) -> None:
    document = pdf_revision(app, ["Letters", "To the editor", "Dear editor", "Yours"])
    path = f"/api/documents/{document}/collection"
    overlap = [
        {"first": 0, "last": 2, "title": "A", "evidence_block": 0, "evidence_quote": "Letters"},
        {"first": 2, "last": 3, "title": "B", "evidence_block": 2, "evidence_quote": "Dear editor"},
    ]
    app.model.reset(lambda asked: Reply(pieces=[json.dumps({"works": overlap})]))
    assert app.client.post(path).status_code == 502
    assert app.client.get(path).json() is None
    app.model.reset(lambda asked: Reply(pieces=['{"works": []}']))
    assert app.client.post(path).json() == {"works": []}
