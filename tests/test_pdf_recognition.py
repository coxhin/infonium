import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from infonium.document import HTML_MEDIA_TYPE, PDF_MEDIA_TYPE, Paragraph, document_of
from infonium.library import LOCAL_OWNER
from infonium.pdf_recognition import possible_collection
from tests.model_standin import GLM_KEY, TRANSLATION_MODEL, Reply
from tests.pdf_engine_standin import PDF_DATA
from tests.service import App, as_owner
from tests.subscribing import waited_for
from tests.test_preferences import changed, with_glm_key


def read_sample(app: App, engine: Callable[..., Path], sample: str) -> str:
    engine("trap").write_text(engine(sample).read_text())
    content = (PDF_DATA / "samples" / f"{sample}.pdf").read_bytes()
    entry = app.settled(app.upload(f"{sample}.pdf", content).json()["id"])
    assert entry["reading"]["attempt"]["kind"] == "settled"
    return f"/api/documents/{entry['reading']['document']}/collection"


def two_works() -> str:
    return json.dumps(
        {
            "works": [
                dict(
                    first=first, last=last, title=title, evidence_block=first, evidence_quote=title
                )
                for first, last, title in [
                    (0, 11, "The Night Train Comes Back"),
                    (12, 19, "A Winter in the Archive"),
                ]
            ]
        }
    )


def test_a_potential_collection_is_hint_only_and_pdf_only() -> None:
    for texts in [
        ["来往书札", "秋日寄友人", "收成甚好。", "回信", "来信已收到。"],
        ["The first piece", "By Ada", "One.", "The next", "By Ada", "Two."],
        ["甲", "文\uff0f李", "正文", "乙", "作者\uff1a杜", "内容"],
    ]:
        blocks = [Paragraph(text=text, marks=[]) for text in texts]
        for media in [HTML_MEDIA_TYPE, PDF_MEDIA_TYPE]:
            doc = document_of("a", "sample", "0" * 64, media, list(blocks))
            assert possible_collection(doc) == (media == PDF_MEDIA_TYPE)


@pytest.mark.usefixtures("pdf_flash")
def test_a_pdf_is_readable_while_its_works_are_identified_once(
    app: App, standin_pdf_engine: Callable[..., Path]
) -> None:
    changed(app, {"auto_pdf_works": True, "answering_model": TRANSLATION_MODEL})
    gate = Event()
    app.model.reset(lambda _: Reply(pieces=[two_works()], gate=gate))
    with ThreadPoolExecutor() as pool:
        try:
            path = read_sample(app, standin_pdf_engine, "magazine")
            waited_for(app.model.asked, bool, "background recognition")
            assert app.model.asked()[0].body["model"] == "glm-5.3-flash"
            assert app.client.get(path).status_code == 202
            with as_owner("another-reader"):
                assert app.client.get(path).status_code == 404
                assert app.client.post(path).status_code == 404
            manual = pool.submit(app.client.post, path)
        finally:
            gate.set()
        assert len(manual.result().json()["works"]) == 2
    result = app.client.get(path)
    assert result.status_code == 200
    assert app.client.post(path + "?retry_single=true").json() == result.json()
    assert len(app.model.asked()) == 1


@pytest.mark.parametrize(("enabled", "sample"), [(False, "magazine"), (True, "article_I")])
@pytest.mark.usefixtures("pdf_flash")
def test_single_pdfs_and_the_owners_switch_leave_the_model_idle(
    app: App, standin_pdf_engine: Callable[..., Path], enabled: bool, sample: str
) -> None:
    changed(app, {"auto_pdf_works": enabled})
    app.model.reset(lambda _: Reply(pieces=['{"works": []}']))
    path = read_sample(app, standin_pdf_engine, sample)
    result = app.client.get(path)
    assert result.status_code == 200 and result.json() is None
    assert not app.model.asked()
    assert app.client.post(path).json() == {"works": []}
    assert len(app.model.asked()) == 1


@pytest.mark.usefixtures("pdf_flash")
def test_background_failure_leaves_whole_pdf_and_manual_retry(
    app: App, standin_pdf_engine: Callable[..., Path]
) -> None:
    changed(app, {"auto_pdf_works": True})
    app.model.reset(lambda _: Reply(refused=True))
    path = read_sample(app, standin_pdf_engine, "magazine")
    result = waited_for(lambda: app.client.get(path), lambda r: r.status_code == 200, "failure")
    assert result.json() is None and len(app.model.asked()) == 1
    app.model.reset(lambda _: Reply(pieces=['{"works": []}']))
    assert app.client.post(path).json() == {"works": []}
    app.model.reset(lambda _: Reply(pieces=[two_works()]))
    assert app.client.post(path).json() == {"works": []}
    assert not app.model.asked()
    assert len(app.client.post(path + "?retry_single=true").json()["works"]) == 2


def test_interrupted_recognition_resumes_once(
    start_app: Callable[..., App],
    standin_pdf_engine: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = start_app()
    with_glm_key(monkeypatch)
    changed(app, {"auto_pdf_works": True})
    gate = Event()
    app.model.reset(lambda _: Reply(pieces=[two_works()], gate=gate))
    try:
        path = read_sample(app, standin_pdf_engine, "magazine")
        waited_for(app.model.asked, bool, "recognition started")
        app.stop()
    finally:
        gate.set()
    app.model.reset(lambda _: Reply(pieces=[two_works()]))
    again = start_app(glm_key=GLM_KEY)
    result = waited_for(lambda: again.client.get(path), lambda r: r.status_code == 200, "resume")
    assert len(result.json()["works"]) == 2
    assert len(again.model.asked()) == 1


@pytest.mark.usefixtures("pdf_flash")
def test_reimport_of_the_same_bytes_never_inherits_a_deleted_job(
    app: App, standin_pdf_engine: Callable[..., Path]
) -> None:
    gate = Event()
    app.model.reset(lambda _: Reply(pieces=[two_works()], gate=gate))
    try:
        path = read_sample(app, standin_pdf_engine, "magazine")
        waited_for(app.model.asked, bool, "recognition started")
        with app.store.library(LOCAL_OWNER) as library:
            item = library.owned_document(path.split("/")[-2]).item_id
        assert app.client.put(f"/api/items/{item}/trash").status_code == 200
        assert app.client.delete(f"/api/items/{item}").status_code == 204
        assert app.client.get(path).status_code == 404
        app.model.reset(lambda _: Reply(pieces=['{"works": []}']))
        assert read_sample(app, standin_pdf_engine, "magazine") == path
    finally:
        gate.set()
    result = waited_for(lambda: app.client.get(path), lambda r: r.status_code == 200, "new result")
    assert result.json() == {"works": []}
    assert len(app.model.asked()) == 1


def test_no_glm_key_never_routes_pdf_text_to_the_digest_provider(
    app: App, standin_pdf_engine: Callable[..., Path]
) -> None:
    path = read_sample(app, standin_pdf_engine, "magazine")
    result = waited_for(
        lambda: app.client.get(path), lambda r: r.status_code == 200, "no Flash key"
    )
    assert result.json() is None
    assert app.client.post(path).status_code == 503
    assert not app.model.asked()
