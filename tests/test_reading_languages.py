import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http import HTTPStatus
from typing import Any

import pytest

from infonium.document import CHINESE_MARKS
from infonium.languages import (
    JAPANESE_GLOSS,
    JAPANESE_MARKS,
    SIMPLIFIED_CHINESE_GLOSS,
    TRADITIONAL_CHINESE_GLOSS,
)
from infonium.library import LOCAL_OWNER
from infonium.rendition import FIRST_USE, FIRST_USES, GLOSS_RULE, INSTRUCTIONS
from infonium.settings import Settings
from infonium.shelf import Running, TranslationRecord, TranslationShelf, Unsurveyed
from infonium.survey import SURVEY_INSTRUCTIONS
from tests.instructions_before_reading_languages import (
    FIXTURE,
    KEPT_TERM,
    SIMPLIFIED_CHINESE,
    Told,
    told_in_simplified_chinese,
)
from tests.model_standin import TRANSLATION_MODEL, Asked
from tests.service import LEDGER, OVERVIEW, SITE, App, digest_reply
from tests.test_preferences import OFFERED_LANGUAGES, changed, language_view
from tests.test_translation_run import SEVERAL_REQUESTS_PARAGRAPHS, again_or_first
from tests.translation_standin import (
    TITLE,
    asked_for,
    asks_passages,
    block_path,
    by_translating_model,
    holding,
    kept,
    long_paragraphs,
    passage_requests,
    passages_sent,
    quiet,
    settled,
    surveys,
    translated_whole,
    translating,
    translation,
    translation_path,
    wait_for,
)

# The judgments of the reading languages (S3, S4, S5 and S7 of step 1 of the settings round):
# the setting that names the default, what the models are told in each language, and the
# translations and digests made in the owner's.
LANGUAGE_VARIABLE = "INFONIUM_LANGUAGE"
# How long the service is given to refuse to start.
START_SECONDS = 60
# Where a request of a translation names the language it asks for: the survey's instructions
# and those of the passages, each up to the language and the words after it.
TRANSLATION_SAYINGS = [
    instructions.split("{language}")[0] + "{language}" + instructions.split("{language}")[1][:12]
    for instructions in (SURVEY_INSTRUCTIONS, INSTRUCTIONS)
]


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    # Where the stand-in holds the replies a judgment holds; opened when the judgment ends.
    opened = threading.Event()
    yield opened
    opened.set()


def first_difference(told: object, kept: object) -> str:
    # Where two requests, or two sets of them, part, for a reader of the failure.
    if isinstance(told, dict) and isinstance(kept, dict):
        for key in told.keys() & kept.keys():
            if told[key] != kept[key]:
                return f"{key}: {first_difference(told[key], kept[key])}"
        return f"{sorted(told)} where there were {sorted(kept)}"
    if isinstance(told, list) and isinstance(kept, list):
        for number, (said, before) in enumerate(zip(told, kept, strict=False)):
            if said != before:
                return f"message {number}: {first_difference(said, before)}"
        return f"{len(told)} messages where there were {len(kept)}"
    if isinstance(told, tuple) and isinstance(kept, tuple):
        return first_difference(list(told), list(kept))
    if isinstance(told, str) and isinstance(kept, str):
        lines = zip(told.splitlines(), kept.splitlines(), strict=False)
        for said, before in lines:
            if said != before:
                return f"{said!r} where it was {before!r}"
        return f"{len(told)} characters where there were {len(kept)}"
    return f"{told!r} where it was {kept!r}"


def test_simplified_chinese_is_told_every_instruction_as_before_reading_languages(
    start_app: Callable[..., App],
) -> None:
    kept = Told.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    told = told_in_simplified_chinese(start_app(language=SIMPLIFIED_CHINESE))
    for part in Told.model_fields:
        said, before = getattr(told, part), getattr(kept, part)
        assert said == before, (
            f"what the models are told in 简体中文 for {part} is not what they were told before "
            f"reading languages: {first_difference(said, before)}"
        )


# S7: the instructions in the other languages.


def told_into(app: App, language: str) -> Told:
    # What the models are told for the made-up document of the pin, the owner reading in the
    # language given.
    changed(app, {"reading_language": language})
    return told_in_simplified_chinese(app)


def every_text(told: Told) -> str:
    requests = [told.survey, *told.passages, told.again_at_the_first_use, told.again_later]
    return "\n".join(text for request in requests for _, text in request)


def test_simplified_chinese_chosen_by_the_owner_is_told_as_when_it_is_the_setting(
    start_app: Callable[..., App],
) -> None:
    kept = Told.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    told = told_into(start_app(language="English"), SIMPLIFIED_CHINESE)
    for part in Told.model_fields:
        said, before = getattr(told, part), getattr(kept, part)
        assert said == before, (
            f"what the models are told for {part} in 简体中文 chosen by the owner is not what "
            f"they were told before reading languages: {first_difference(said, before)}"
        )


def test_english_takes_no_gloss_no_first_use_and_no_marks_of_chinese(app: App) -> None:
    told = told_into(app, "English")
    text = every_text(told)
    assert GLOSS_RULE.split("{language}")[0] not in text, (
        "a translation into English is told to gloss a term kept in English"
    )
    assert FIRST_USES not in text, "a request of a translation into English names a first use"
    assert all("English" in request[0][1] for request in [told.survey, *told.passages]), (
        "a request of a translation into English does not name English"
    )
    for style, request in told.digests.items():
        assert "Write the digest in English, punctuated as English is written." in request[0][1], (
            f"a {style} digest of an owner who reads in English is not asked for in English, "
            "punctuated as English is written and nothing more"
        )
    assert CHINESE_MARKS not in text + "".join(
        request[0][1] for request in told.digests.values()
    ), "a translation or a digest in English is shown the marks of Chinese"


def test_traditional_chinese_is_glossed_in_its_own_characters_with_first_uses_named(
    app: App,
) -> None:
    text = every_text(told_into(app, "繁體中文"))
    assert TRADITIONAL_CHINESE_GLOSS.example in text, (
        "a translation into 繁體中文 is not shown the gloss in its own characters"
    )
    assert SIMPLIFIED_CHINESE_GLOSS.example not in text, (
        "a translation into 繁體中文 is shown the gloss in simplified characters"
    )
    assert FIRST_USE.format(source=KEPT_TERM, number=2) in text, (
        "a translation into 繁體中文 does not name the first use of a term kept in English"
    )


def test_japanese_is_shown_a_gloss_and_marks_of_its_own(app: App) -> None:
    told = told_into(app, "日本語")
    text = every_text(told)
    assert JAPANESE_GLOSS.example in text, "a translation into 日本語 is not shown its own gloss"
    assert SIMPLIFIED_CHINESE_GLOSS.example not in text, (
        "a translation into 日本語 is shown the gloss in Chinese"
    )
    assert FIRST_USE.format(source=KEPT_TERM, number=2) in text, (
        "a translation into 日本語 does not name the first use of a term kept in English"
    )
    japanese_marks = f"in Japanese, with the marks {JAPANESE_MARKS} "
    requests = [*told.passages, *told.digests.values()]
    assert all(japanese_marks in request[0][1] for request in requests), (
        "a translation or a digest in 日本語 is not shown the marks of Japanese"
    )
    assert CHINESE_MARKS not in "\n".join(request[0][1] for request in requests), (
        "a translation or a digest in 日本語 is shown the marks of Chinese"
    )


# L6 of the mends of step 1: each language that takes a gloss and is written with the marks of
# Latin script, its example of a gloss and the language the instructions name that example in.
OWN_GLOSSES = {
    "한국어": ("Fresnel lens(프레넬 렌즈)", "Korean"),
    "Français": ("Fresnel lens (lentille de Fresnel)", "French"),
    "Español": ("Fresnel lens (lente de Fresnel)", "Spanish"),
    "Deutsch": ("Fresnel lens (Fresnel-Linse)", "German"),
    "Italiano": ("Fresnel lens (lente di Fresnel)", "Italian"),
    "Português": ("Fresnel lens (lente de Fresnel)", "Portuguese"),
    "Русский": ("Fresnel lens (линза Френеля)", "Russian"),
    "Suomi": ("Fresnel lens (Fresnel-linssi)", "Finnish"),
}
# The word of the Chinese example of a gloss.
CHINESE_GLOSS_WORD = "菲涅尔透镜"


@pytest.mark.parametrize("language", OWN_GLOSSES)
def test_a_language_written_in_latin_marks_is_shown_a_gloss_in_its_own_words(
    app: App, language: str
) -> None:
    example, example_language = OWN_GLOSSES[language]
    text = every_text(told_into(app, language))
    assert f'"{example}" in {example_language}' in text, (
        f"a translation into {language} is not shown its own gloss, {example}, in "
        f"{example_language}"
    )
    assert CHINESE_GLOSS_WORD not in text, (
        f"a translation into {language} is shown the Chinese gloss"
    )
    assert FIRST_USE.format(source=KEPT_TERM, number=2) in text, (
        f"a translation into {language} does not name where a term kept in English is first "
        "used, to be glossed there"
    )


@pytest.mark.parametrize("language", OWN_GLOSSES)
def test_a_language_written_in_latin_marks_is_shown_no_marks(app: App, language: str) -> None:
    told = told_into(app, language)
    requests = [*told.passages, *told.digests.values()]
    assert all(f"as {language} is written.\n" in request[0][1] for request in requests), (
        f"a translation or a digest in {language} is shown marks to punctuate it with"
    )


# S3: the reading languages.


@pytest.mark.parametrize(("name", "tag"), OFFERED_LANGUAGES)
def test_the_language_setting_names_a_reading_language_by_its_name_or_its_tag(
    name: str, tag: str
) -> None:
    for given in (name, tag, tag.upper(), tag.lower()):
        assert Settings(language=given).language == name, (
            f"INFONIUM_LANGUAGE={given} is not taken for {name}"
        )


def test_the_service_refuses_to_start_with_a_language_it_does_not_offer() -> None:
    started = subprocess.run(
        [sys.executable, "-c", "import infonium.api"],
        env={**os.environ, LANGUAGE_VARIABLE: "Klingon"},
        capture_output=True,
        text=True,
        check=False,
        timeout=START_SECONDS,
    )
    assert started.returncode != 0, "the service started with a language it does not offer"
    missing = [name for name, _ in OFFERED_LANGUAGES if name not in started.stderr]
    assert not missing, (
        f"the service that refuses a language does not name {missing} among those offered: "
        f"{started.stderr[-500:]}"
    )


# S4: translations in the reading language.


def language_asked(asked: Asked) -> str:
    # The reading language a request of a translation names; none for another request.
    text = asked.text()
    for name, _ in OFFERED_LANGUAGES:
        if any(said.format(language=name) in text for said in TRANSLATION_SAYINGS):
            return name
    return ""


def languages_asked(app: App, sent: int = 0) -> set[str]:
    return {language_asked(asked) for asked in app.model.asked()[sent:]}


def reading_in(app: App, language: str) -> None:
    changed(app, {"reading_language": language})


def in_language(app: App, item_id: str, language: str) -> dict[str, Any]:
    reading_in(app, language)
    return translation(app, item_id)


def settled_in(app: App, item_id: str, language: str) -> dict[str, Any]:
    reading_in(app, language)
    return settled(app, item_id)


def test_get_answers_the_translation_into_the_owners_reading_language_and_starts_nothing(
    app: App,
) -> None:
    app.model.reset(translating())
    document = kept(app, long_paragraphs(3))
    done = translated_whole(app, document.item_id)
    sent = len(app.model.asked())
    other = in_language(app, document.item_id, "English")
    assert (other["language"], other["progress"], other["blocks"]) == (
        language_view("English"),
        {"kind": "unasked"},
        [],
    ), f"GET for an owner who reads in English answers {other}"
    quiet(app)
    assert app.model.asked()[sent:] == [], "GET of a translation into English asked a model"
    assert in_language(app, document.item_id, SIMPLIFIED_CHINESE) == done, (
        "the translation into 简体中文 is not answered as it was once the owner reads in it again"
    )


def test_put_post_and_a_block_again_work_on_the_owners_reading_language_alone(app: App) -> None:
    app.model.reset(again_or_first)
    document = kept(app, long_paragraphs(3))
    chinese = translated_whole(app, document.item_id)
    reading_in(app, "English")
    sent = len(app.model.asked())
    english = translated_whole(app, document.item_id)
    assert english["language"]["name"] == "English" and languages_asked(app, sent) == {"English"}, (
        f"PUT for an owner who reads in English asked {languages_asked(app, sent)}"
    )
    sent = len(app.model.asked())
    again = app.client.post(block_path(document.item_id, 1))
    assert again.status_code == HTTPStatus.OK, f"a block was not translated again: {again.text}"
    assert languages_asked(app, sent) == {"English"}, "a block again did not ask for English"
    anew = app.client.post(translation_path(document.item_id))
    assert anew.status_code == HTTPStatus.OK, f"POST of a translation failed: {anew.text}"
    assert settled(app, document.item_id)["progress"] == {"kind": "translated"}, (
        "POST for an owner who reads in English did not translate into English"
    )
    assert in_language(app, document.item_id, SIMPLIFIED_CHINESE) == chinese, (
        "the translation into 简体中文 changed by PUT, POST or a block again into English"
    )


def test_a_run_keeps_its_language_to_its_end_whatever_the_owner_reads_in_meanwhile(
    app: App, gate: threading.Event
) -> None:
    app.model.reset(holding(translating(), gate, asks_passages))
    document = kept(app, long_paragraphs(3))
    asked_for(app, document.item_id)
    wait_for(lambda: bool(passage_requests(app)), "the run's first request for passages")
    reading_in(app, "English")
    gate.set()
    view = settled_in(app, document.item_id, SIMPLIFIED_CHINESE)
    assert view["progress"] == {"kind": "translated"}, (
        f"a run into 简体中文 did not end translated once the owner read in English: {view}"
    )
    assert languages_asked(app) == {SIMPLIFIED_CHINESE}, (
        f"a run into 简体中文 asked for {languages_asked(app)}"
    )
    english = in_language(app, document.item_id, "English")
    assert (english["progress"], english["blocks"]) == ({"kind": "unasked"}, []), (
        f"the run into 简体中文 left something of a translation into English: {english}"
    )


def test_a_run_into_one_language_goes_on_while_one_into_another_starts_and_ends(
    app: App, gate: threading.Event
) -> None:
    def chinese_passages(asked: Asked) -> bool:
        return asks_passages(asked) and language_asked(asked) == SIMPLIFIED_CHINESE

    app.model.reset(holding(translating(), gate, chinese_passages))
    document = kept(app, long_paragraphs(SEVERAL_REQUESTS_PARAGRAPHS))
    asked_for(app, document.item_id)
    wait_for(lambda: any(map(chinese_passages, app.model.asked())), "a held request")
    reading_in(app, "English")
    english = translated_whole(app, document.item_id)
    chinese = in_language(app, document.item_id, SIMPLIFIED_CHINESE)
    assert chinese["progress"]["kind"] == "translating", (
        f"the run into 简体中文 is not under way after one into English ended: {chinese}"
    )
    gate.set()
    view = settled(app, document.item_id)
    assert view["progress"] == {"kind": "translated"}, (
        f"the run into 简体中文 did not go on to its end beside one into English: "
        f"{view['progress']}"
    )
    assert len(view["blocks"]) == len(english["blocks"]) == SEVERAL_REQUESTS_PARAGRAPHS, (
        "the translations into two languages do not each hold every block"
    )


def test_a_run_into_each_language_goes_on_after_a_restart(
    start_app: Callable[..., App],
) -> None:
    first = start_app()
    document = kept(first, long_paragraphs(3))
    first.stop()
    with first.store.transaction(LOCAL_OWNER) as transaction:
        for language in (SIMPLIFIED_CHINESE, "English"):
            TranslationShelf(transaction).keep_record(
                TranslationRecord(
                    document_id=document.document_id,
                    item_id=document.item_id,
                    language=language,
                    title=TITLE,
                    survey=Unsurveyed(),
                    run=1,
                    model=TRANSLATION_MODEL,
                    course=Running(),
                    input_tokens=0,
                    output_tokens=0,
                )
            )
    first.model.reset(translating())
    again = start_app()
    for language in (SIMPLIFIED_CHINESE, "English"):
        view = settled_in(again, document.item_id, language)
        assert view["progress"] == {"kind": "translated"}, (
            f"a run into {language} under way when the service stopped did not go on: {view}"
        )
    assert languages_asked(again) == {SIMPLIFIED_CHINESE, "English"}, (
        f"the runs that went on after a restart asked for {languages_asked(again)}"
    )


def test_a_run_into_each_language_stops_when_its_item_is_read_again(
    start_app: Callable[..., App], gate: threading.Event
) -> None:
    app = start_app()
    app.model.reset(holding(translating(), gate, by_translating_model))
    item_id = app.read("/revised")
    asked_for(app, item_id)
    reading_in(app, "English")
    asked_for(app, item_id)
    try:
        wait_for(lambda: len(surveys(app)) == 2, "the surveys of both languages")
        app.link(f"{SITE}/revised")
        reread = app.settled(item_id)
    finally:
        gate.set()
    quiet(app)
    for language in (SIMPLIFIED_CHINESE, "English"):
        view = in_language(app, item_id, language)
        assert (view["document"], view["progress"], view["blocks"]) == (
            reread["reading"]["document"],
            {"kind": "unasked"},
            [],
        ), f"the document read again has a translation into {language}: {view}"
    assert not set(LEDGER) & set(passages_sent(app)), (
        "a translation of the document read over went on after the reading"
    )
    app.stop()
    sent = len(app.model.asked())
    again = start_app()
    quiet(again)
    assert len(again.model.asked()) == sent, (
        "a translation of a document read over was taken up when the service started"
    )


# S5: digests in the reading language.


def test_a_digest_is_written_in_the_owners_reading_language_and_kept_as_written(
    app: App,
) -> None:
    app.model.reset(digest_reply)
    document = kept(app, long_paragraphs(3))
    reading_in(app, "English")
    written = app.client.post(f"/api/items/{document.item_id}/digest", json=OVERVIEW)
    assert written.status_code == HTTPStatus.OK, f"a digest was not written: {written.text}"
    assert "Write the digest in English" in app.model.asked()[-1].text(), (
        "a digest of an owner who reads in English is not asked for in English"
    )
    reading_in(app, "日本語")
    assert app.client.get(f"/api/items/{document.item_id}/digests").json() == [written.json()], (
        "a digest kept changed when the owner came to read in another language"
    )
    app.client.post(f"/api/items/{document.item_id}/digest", json={"style": "guide"})
    assert "Write the digest in 日本語" in app.model.asked()[-1].text(), (
        "a digest written after the owner came to read in 日本語 is not asked for in 日本語"
    )
