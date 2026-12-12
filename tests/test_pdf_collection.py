import json
from datetime import UTC, datetime

import pytest

from infonium import api
from infonium.document import PDF_MEDIA_TYPE, Block, Heading, PagePlace, Paragraph, document_of
from infonium.library import LOCAL_OWNER, Read
from infonium.pdf_collection import assessment_table
from infonium.pdf_outline import OUTLINE_BYTES
from tests.model_standin import GLM_CHAT_PATH, GLM_KEY, STANDIN_MODEL, Asked, Reply
from tests.service import App, as_owner, keep_sources, numbered_blocks_asked

pytestmark = pytest.mark.usefixtures("pdf_flash")


def pdf_revision(app: App, texts: list[str]) -> str:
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
    return saved_pdf(app, list(blocks))


def saved_pdf(app: App, blocks: list[Block]) -> str:
    [source] = keep_sources(app.store, LOCAL_OWNER, [("Volume", [b.text for b in blocks])])
    document = document_of(source.item, "pdf-test", "0" * 64, PDF_MEDIA_TYPE, blocks)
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
    result = app.client.post(collection + f"?model={STANDIN_MODEL}")
    [asked] = app.model.asked()
    assert asked.body["model"] == "glm-5.3-flash"
    assert (asked.path, asked.key) == (GLM_CHAT_PATH, GLM_KEY)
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
    assert app.model.asked()[0].body["model"] == STANDIN_MODEL
    assert [text for _, text in numbered_blocks_asked(app.model.asked()[0])] == texts[3:]
    statement = response.json()["sections"][0]["statements"][0]
    assert [(a["block_number"], a["document_id"]) for a in statement["anchors"]] == [(4, document)]
    assert statement["lost_citations"] == 1
    # An established work may already be cited from a note or carry a digest. Its assessment
    # written by the former classifier remains authoritative, with the same original addresses.
    with app.store.library(LOCAL_OWNER) as library:
        library.connection.execute(
            assessment_table.update()
            .where(assessment_table.c.document == document)
            .values(
                body=json.dumps(
                    {"works": [{k: v for k, v in w.items() if k != "spans"} for w in works]}
                )
            )
        )
    assert app.client.get(collection).json() == result.json()
    assert app.client.post(collection).json() == result.json()
    assert len(app.model.asked()) == 1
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


@pytest.mark.parametrize(
    "endings",
    [
        ("Reprinted from the May bulletin by Mo.", "Signed independently by Jo."),
        ("上章推得下章所需结论。", "本章完成前章的论证。"),
    ],
)
def test_short_sources_preserve_signatures_without_sending_the_body(
    app: App, endings: tuple[str, str]
) -> None:
    texts = ["Observation", *(("水位 readings. " * 150) + end for end in endings)]
    document = pdf_revision(app, texts)
    app.model.reset(lambda _: Reply(pieces=['{"works": []}']))
    assert app.client.post(f"/api/documents/{document}/collection").status_code == 200
    [request] = app.model.asked()
    prompt = next(text for role, text in request.messages() if role == "user")
    samples = [json.loads(row)[4] for row in prompt.splitlines()]
    assert samples[0] == texts[0]
    assert [sample.endswith(end) for sample, end in zip(samples[1:], endings, strict=True)] == [
        True,
        True,
    ]
    assert len(prompt) < 500


def test_long_source_keeps_boundary_evidence_in_a_single_short_request(
    app: App,
) -> None:
    # One unbroken passage outgrows a request even without whitespace or a page break.
    # The identifying lines belong to different original blocks from the titles.
    signatures = ["署名・雨", "تحرير نور"]
    texts = [
        "編者序",
        "雨の日",
        "潮" * 66000 + signatures[0],
        "夜の記録",
        ('水位\n"💧"' * 8000) + signatures[1],
    ]
    document = pdf_revision(app, texts)

    def answer(request: Asked) -> Reply:
        prompt = next(text for role, text in request.messages() if role == "user")
        assert len(prompt.encode()) < 2000 < OUTLINE_BYTES
        rows = [json.loads(row) for row in prompt.splitlines()]
        assert [r[0] for r in rows] == list(range(len(texts)))
        assert rows[2][4].endswith(signatures[0])
        assert rows[4][4].endswith(signatures[1])
        works = [
            dict(first=n, last=n + 1, title=texts[n], evidence_block=n + 1, evidence_quote=sig)
            for n, sig in zip((1, 3), signatures, strict=True)
        ]
        return Reply(pieces=[json.dumps({"works": works})])

    app.model.reset(answer)
    response = app.client.post(f"/api/documents/{document}/collection")
    assert response.status_code == 200, response.text
    assert [work["evidence"]["block_number"] for work in response.json()["works"]] == [2, 4]
    assert len(app.model.asked()) == 1


def test_a_legacy_empty_assessment_can_be_retried_once(app: App) -> None:
    document = pdf_revision(app, ["River levels", "Readings and calibration."])
    path = f"/api/documents/{document}/collection"
    with app.store.library(LOCAL_OWNER) as library:
        library.connection.execute(
            assessment_table.insert().values(document=document, body='{"works":[]}')
        )
    assert app.client.get(path).json() is None
    app.model.reset(lambda _: Reply(refused=True))
    assert app.client.post(path).status_code == 502
    assert app.client.get(path).json() is None
    app.model.reset(lambda _: Reply(pieces=['{"works": []}']))
    assert app.client.post(path).json() == {"works": []}
    assert app.client.get(path).json() == {"works": []}
    assert app.client.post(path).json() == {"works": []}
    assert len(app.model.asked()) == 1


def issue() -> list[Block]:
    def placed(
        text: str, page: int, left: float, top: float, height: float, *, heading: bool = False
    ) -> Block:
        place = PagePlace(
            page=page,
            start=0,
            end=len(text),
            left=left,
            top=top,
            width=0.27,
            height=height,
        )
        if heading:
            return Heading(text=text, level=1, marks=[], places=[place])
        return Paragraph(text=text, marks=[], places=[place])

    # Article A starts on the left and continues below B in the two remaining columns.
    # Extracting in column order produces A B A B A.
    return [
        placed("Contents", 0, 0.05, 0.05, 0.05, heading=True),
        placed("2 Cold houses 2 Pottery 3 Tides of 2 seas", 0, 0.05, 0.12, 0.05),
        placed("Winter homes", 1, 0.05, 0.10, 0.04, heading=True),
        placed("In December the ground outside the house", 1, 0.05, 0.15, 0.75),
        placed("Glazing clay", 1, 0.35, 0.10, 0.04, heading=True),
        placed("The potter worked", 1, 0.35, 0.15, 0.45),
        placed("froze hard.", 1, 0.35, 0.65, 0.25),
        placed("until midnight. ■", 1, 0.65, 0.15, 0.45),
        placed("The roof stayed warm. ■", 1, 0.65, 0.65, 0.25),
        placed("A pair of seas", 2, 0.05, 0.10, 0.04, heading=True),
        placed("The tide was out. ■", 2, 0.05, 0.15, 0.40),
        placed("Subscribe today", 3, 0.05, 0.08, 0.13, heading=True),
    ]


@pytest.mark.parametrize("provider", ["selection", "refusal", "missing-key", "missing-row"])
def test_numbered_contents_recover_interleaved_columns_and_cite_the_original(
    app: App, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    if provider == "missing-key":
        monkeypatch.setattr(api.settings, "glm_api_key", None)
    document = saved_pdf(app, issue())
    path = f"/api/documents/{document}"
    titles = [2, 9] if provider == "missing-row" else [2, 4, 9]
    selection = json.dumps({"titles": titles, "omit_pages": [4]})
    app.model.reset(
        lambda _: Reply(refused=True) if provider == "refusal" else Reply(pieces=[selection])
    )
    result = app.client.post(path + "/collection")
    assert result.status_code == 200, result.text
    if provider == "missing-key":
        assert not app.model.asked()
    else:
        [request] = app.model.asked()
        assert request.body["model"] == "glm-5.3-flash"
        prompt = next(t for role, t in request.messages() if role == "user")
        assert "The potter" not in prompt and "The roof" not in prompt
        assert json.loads(prompt.splitlines()[1])[1] == ["Tides of 2 seas"]
    works = result.json()["works"]
    assert [w["opening"]["block_number"] for w in works] == [2, 4, 9]
    assert works[0]["spans"] == [
        {"first": 2, "last": 3},
        {"first": 6, "last": 6},
        {"first": 8, "last": 8},
    ]
    assert works[1]["spans"] == [{"first": 4, "last": 5}, {"first": 7, "last": 7}]
    assert works[2]["last"] == 10
    assert app.client.get(path + "/collection").json() == result.json()

    def draft(_: Asked) -> Reply:
        statements = [
            {
                "text": "Insulation",
                "citations": [
                    {"block_number": 3, "quote": "The roof stayed warm."},
                    {"block_number": 1, "quote": "The potter worked"},
                ],
            }
        ]
        return Reply(
            pieces=[
                json.dumps(
                    {"sections": [{"title": "Winter", "form": "list", "statements": statements}]}
                )
            ]
        )

    app.model.reset(draft)
    response = app.client.post(path + "/works/2/digest")
    [request] = app.model.asked()
    assert request.body["model"] == STANDIN_MODEL
    assert [t for _, t in numbered_blocks_asked(request)] == [issue()[i].text for i in (2, 3, 6, 8)]
    statement = response.json()["sections"][0]["statements"][0]
    assert [anchor["block_number"] for anchor in statement["anchors"]] == [8]
    assert statement["lost_citations"] == 1


def test_an_index_alone_does_not_split_a_book_or_invent_a_heading(app: App) -> None:
    blocks = issue()
    for block in blocks:
        if not isinstance(block, Heading):
            block.text = block.text.replace("■", ".")
    document = saved_pdf(app, blocks)
    path = f"/api/documents/{document}/collection"
    for reply in [Reply(refused=True), Reply(pieces=['{"titles":[2,6],"omit_pages":[]}'])]:

        def answer(_: Asked, current: Reply = reply) -> Reply:
            return current

        app.model.reset(answer)
        assert app.client.post(path).status_code == 502
        assert app.client.get(path).json() is None
    app.model.reset(lambda _: Reply(pieces=['{"titles":[],"omit_pages":[]}']))
    assert app.client.post(path).json() == {"works": []}


def test_layout_also_recovers_columns_without_numbered_contents(app: App) -> None:
    blocks = issue()
    blocks[0].text = "Foreword"
    document = saved_pdf(app, blocks)
    proposed = [
        dict(
            first=n, last=end, title=blocks[n].text, evidence_block=n, evidence_quote=blocks[n].text
        )
        for n, end in [(2, 3), (4, 8), (9, 10)]
    ]
    app.model.reset(lambda _: Reply(pieces=[json.dumps({"works": proposed})]))
    result = app.client.post(f"/api/documents/{document}/collection")
    assert result.status_code == 200
    first, second, third = result.json()["works"]
    assert first["last"] == 8 and second["last"] == 7
    assert first["spans"][-1] == {"first": 8, "last": 8}
    assert second["spans"][-1] == {"first": 7, "last": 7}
    assert third["spans"] is None
