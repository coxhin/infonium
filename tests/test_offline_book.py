from base64 import b64encode

import pytest
from bs4 import BeautifulSoup

from tests.notebook import mark, phrase_passage
from tests.service import OVERVIEW, SITE, App, as_owner, new_owner
from tests.test_pictures import RED, WORDS, StandinPdf, read_pdf
from tests.translation_standin import translated_whole, translating


def test_offline_copy_keeps_text_and_local_citations(app: App) -> None:
    item = app.link(f"{SITE}/reader").json()["id"]
    app.settled(item)
    path = f"/api/items/{item}"
    blocks = app.client.get(f"{path}/document").json()["blocks"]
    digest = app.client.post(f"{path}/digest", json=OVERVIEW).json()
    text = blocks[0]["text"]
    linked = phrase_passage(app, item, [(text, text[:4])])
    assert mark(app, item, linked, "A reader comment").status_code == 200
    note = app.client.post(
        "/api/notes",
        json={
            "edition": 1,
            "title": "Local note",
            "markdown": "See [excerpt](passage:a). <script>",
            "passages": [{"id": "a", "passage": linked}],
        },
    )
    assert note.status_code == 200
    response = app.client.get(f"{path}/offline")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    page = BeautifulSoup(response.text, "html.parser")
    assert page.select_one("script") is None
    for number, block in enumerate(blocks):
        assert block["text"] in page.select(f"#b{number}")[0].get_text()
    statement = digest["sections"][0]["statements"][0]
    assert statement["text"] in page.get_text()
    assert page.select_one(f'a[href="#b{statement["anchors"][0]["block_number"]}"]')
    assert page.select("mark")[0].get_text() == text[:4]
    assert "A reader comment" in page.get_text()
    assert "<script>" in page.get_text()
    assert page.select_one(f'a[href="#n{note.json()["id"]}-a"]')


def test_offline_copy_embeds_figures_and_saved_translation(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = read_pdf(app, monkeypatch, StandinPdf([(WORDS, [RED])]))
    app.model.reset(translating())
    translated = translated_whole(app, item)
    path = f"/api/items/{item}/offline"
    page = BeautifulSoup(app.client.get(path).text, "html.parser")
    assert page.select("img")[0]["src"] == "data:image/webp;base64," + b64encode(RED).decode()
    for block in translated["blocks"]:
        rendered = page.select(f"#b{block['block_number']} blockquote")[0].get_text()
        for segment in block["segments"]:
            assert segment["text"] in rendered
    with as_owner(new_owner()):
        assert app.client.get(path).status_code == 404
