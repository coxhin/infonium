from base64 import b64encode

import pytest
from bs4 import BeautifulSoup

from tests.notebook import document_of, mark, phrase_passage
from tests.service import OVERVIEW, SITE, App, as_owner, new_owner
from tests.test_notes import note_draft, written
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


def test_offline_note_renders_editor_markdown_without_loading_resources(app: App) -> None:
    item = app.read("/reader")
    text = document_of(app, item)["blocks"][0]["text"]
    passage = phrase_passage(app, item, [(text, text)])
    markdown = r"""## Field notes

> [Survey \[appendix\] &amp; map](passage:a)

- **Counted** [twice](<passage:a>) and [again][source].
- [Visit the site](https://example.org/map "Survey map").

[source]: passage:a

`[example](passage:a)`

```md
[listing](passage:a)
```

![A **map**](https://example.org/thumbnail)
<img src="https://example.org/raw">

[missing](passage:b) [local](file:///etc/hosts) [machine](http://127.1)
"""
    note = written(app, note_draft("Reader note", markdown, [("a", passage)]))
    page = BeautifulSoup(app.client.get(f"/api/items/{item}/offline").text, "html.parser")
    body = page.select_one("article")
    assert body is not None
    target = f"#n{note['id']}-a"
    assert page.select_one(target)
    assert [(a.get_text(), a["href"]) for a in body.select("a[href]")] == [
        ("Survey [appendix] & map", target),
        ("twice", target),
        ("again", target),
        ("Visit the site", "https://example.org/map"),
    ]
    assert body.select("h2")[0].get_text() == "Field notes"
    assert body.select("blockquote a")[0].get_text() == "Survey [appendix] & map"
    assert body.select("li strong")[0].get_text() == "Counted"
    assert body.select("p code")[0].get_text() == "[example](passage:a)"
    assert body.select("pre code")[0].get_text() == "[listing](passage:a)\n"
    assert body.select("[src]") == []
    assert "A map" in body.get_text()
    assert '<img src="https://example.org/raw">' in body.get_text()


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
