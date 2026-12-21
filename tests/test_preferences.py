import shutil
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from infonium import api
from infonium.library import LIBRARY_FILE
from tests.conversation import asking
from tests.library_before_digest_styles import DATA_FOLDER
from tests.library_before_folders import KEPT_FILE
from tests.model_standin import GLM_KEY, STANDIN_MODEL, TRANSLATION_MODEL
from tests.service import OVERVIEW, App, as_owner, new_owner
from tests.translation_standin import (
    block_path,
    is_survey,
    kept,
    long_paragraphs,
    passage_requests,
    settled,
    translated_whole,
    translating,
    translation_path,
)

# The judgments of the owner's preferences (S1, S2 and S6 of step 1 of the settings round):
# what an owner who chose nothing has, what a change changes and refuses, what follows the
# settings, whose they are, and the models asked where a request names none.
PREFERENCES_PATH = "/api/preferences"
LANGUAGES_PATH = "/api/languages"
MODELS_PATH = "/api/models"
LIBRARY_CONVERSATION = "/api/conversation"
QUESTION = "When did the ferry leave?"
NOT_OFFERED = "no-such-model"
# The reading languages offered, in order, by name and tag.
OFFERED_LANGUAGES = [
    ("简体中文", "zh-Hans"),
    ("繁體中文", "zh-Hant"),
    ("English", "en"),
    ("日本語", "ja"),
    ("한국어", "ko"),
    ("Français", "fr"),
    ("Español", "es"),
    ("Deutsch", "de"),
    ("Italiano", "it"),
    ("Português", "pt"),
    ("Русский", "ru"),
    ("Suomi", "fi"),
]
# Each reading language's name in each interface language, Chinese and English, by which a
# sentence of the interface names it (L1 of the mends of step 1).
INTERFACE_NAMES = {
    "简体中文": {"zh": "简体中文", "en": "Simplified Chinese"},
    "繁體中文": {"zh": "繁体中文", "en": "Traditional Chinese"},
    "English": {"zh": "英文", "en": "English"},
    "日本語": {"zh": "日文", "en": "Japanese"},
    "한국어": {"zh": "韩文", "en": "Korean"},
    "Français": {"zh": "法文", "en": "French"},
    "Español": {"zh": "西班牙文", "en": "Spanish"},
    "Deutsch": {"zh": "德文", "en": "German"},
    "Italiano": {"zh": "意大利文", "en": "Italian"},
    "Português": {"zh": "葡萄牙文", "en": "Portuguese"},
    "Русский": {"zh": "俄文", "en": "Russian"},
    "Suomi": {"zh": "芬兰文", "en": "Finnish"},
}
# What pydantic says before the reason of a value its validator refused; the service says its
# own reasons without it.
PYDANTIC_VALUE_ERROR = "Value error, "
PREFERENCE_NAMES = frozenset(
    {
        "interface_language",
        "reading_language",
        "translation_model",
        "answering_model",
        "chat_efforts",
        "translate_on_opening",
        "auto_flash",
        "auto_pdf_works",
    }
)


def preferences(app: App) -> dict[str, Any]:
    served = app.client.get(PREFERENCES_PATH)
    assert served.status_code == HTTPStatus.OK, f"GET of the preferences failed: {served.text}"
    view: dict[str, Any] = served.json()
    return view


def changed(app: App, change: dict[str, Any]) -> dict[str, Any]:
    # A change that a test needs made; the test fails here when it is refused.
    answered = app.client.patch(PREFERENCES_PATH, json=change)
    assert answered.status_code == HTTPStatus.OK, f"a change of {change} was refused: {answered}"
    view: dict[str, Any] = answered.json()
    return view


def defaults() -> dict[str, Any]:
    return {
        "interface_language": "zh",
        "reading_language": api.settings.language,
        "translation_model": TRANSLATION_MODEL,
        "answering_model": STANDIN_MODEL,
        "chat_efforts": {},
        "translate_on_opening": False,
        "auto_flash": False,
        "auto_pdf_works": True,
    }


def language_view(name: str) -> dict[str, Any]:
    # A reading language as the service answers it, by its name.
    return {
        "name": name,
        "tag": dict(OFFERED_LANGUAGES)[name],
        "interface_names": INTERFACE_NAMES[name],
    }


def glm_model() -> str:
    return api.settings.glm_models[0]


def with_glm_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api.settings, "glm_api_key", SecretStr(GLM_KEY))


# S1 and S2: what is kept, and its interface.


def test_an_owner_who_chose_nothing_has_every_preference_at_its_default(app: App) -> None:
    view = preferences(app)
    assert set(view) == PREFERENCE_NAMES, f"the preferences answered are not every one: {view}"
    assert view == defaults(), (
        f"an owner who chose nothing does not have the defaults the settings give: {view}"
    )


def test_a_change_changes_what_it_names_the_others_stay_and_the_answer_is_as_gets(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_glm_key(monkeypatch)
    expected = defaults()
    for change in (
        {"interface_language": "en"},
        {"reading_language": "日本語", "translate_on_opening": True},
        {"translation_model": STANDIN_MODEL},
        {"answering_model": glm_model()},
        {"interface_language": "zh", "translate_on_opening": False},
        {"auto_flash": True},
        {"auto_pdf_works": False},
        {"auto_flash": False, "reading_language": "Deutsch"},
    ):
        expected = {**expected, **change}
        answered = changed(app, change)
        assert answered == expected == preferences(app), (
            f"after the change {change} the preferences are {answered} as answered and "
            f"{preferences(app)} as read, where {expected} was due"
        )


# Changes that name a value not offered, each beside a value that is: a change is refused
# whole.
REFUSED_CHANGES: dict[str, dict[str, object]] = {
    "an interface language not offered": {"interface_language": "fr", "translate_on_opening": True},
    "a reading language not offered": {"reading_language": "Klingon", "translate_on_opening": True},
    "a reading language by its tag": {"reading_language": "en", "translate_on_opening": True},
    "a model not offered": {"translation_model": NOT_OFFERED, "translate_on_opening": True},
    "a model that cannot be reached": {"answering_model": "glm-5.3", "translate_on_opening": True},
    "a switch that is neither on nor off": {
        "translate_on_opening": "sometimes",
        "reading_language": "English",
    },
    "a switch given as a word for yes": {
        "translate_on_opening": "yes",
        "reading_language": "English",
    },
    "a switch given as a number": {"translate_on_opening": 1, "reading_language": "English"},
    "PDF works given as a word": {"auto_pdf_works": "off"},
    "auto flash given as a word": {"auto_flash": "on", "reading_language": "English"},
    "a preference not known": {"reading_languag": "English", "translate_on_opening": True},
}


@pytest.mark.parametrize("refused", REFUSED_CHANGES)
def test_a_value_that_is_not_offered_is_refused_and_changes_nothing(app: App, refused: str) -> None:
    changed(app, {"interface_language": "en"})
    before = preferences(app)
    answered = app.client.patch(PREFERENCES_PATH, json=REFUSED_CHANGES[refused])
    assert answered.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, (
        f"a change to {refused} answered {answered.status_code}: {answered.text}"
    )
    assert preferences(app) == before, f"a change to {refused} that was refused changed something"


def test_a_reading_language_refused_is_answered_with_the_languages_offered(app: App) -> None:
    answered = app.client.patch(PREFERENCES_PATH, json={"reading_language": "Klingon"})
    assert all(name in answered.text for name, _ in OFFERED_LANGUAGES), (
        f"the refusal of a reading language not offered does not name those offered: "
        f"{answered.text}"
    )


def test_a_model_that_cannot_be_reached_is_refused_with_what_is_missing(app: App) -> None:
    answered = app.client.patch(PREFERENCES_PATH, json={"translation_model": glm_model()})
    assert "INFONIUM_GLM_API_KEY" in answered.text, (
        f"the refusal of GLM without its key does not say what is missing: {answered.text}"
    )


# Values the service refuses with a reason of its own, each named in the reason.
REFUSED_BY_THE_SERVICE: dict[str, dict[str, object]] = {
    "a reading language not offered": {"reading_language": "Klingon"},
    "a model not offered": {"translation_model": NOT_OFFERED},
    "a model that cannot be reached": {"answering_model": "glm-5.3"},
}


@pytest.mark.parametrize("refused", REFUSED_BY_THE_SERVICE)
def test_a_value_refused_is_answered_with_the_services_own_reason(app: App, refused: str) -> None:
    change = REFUSED_BY_THE_SERVICE[refused]
    answered = app.client.patch(PREFERENCES_PATH, json=change)
    reasons = [problem["msg"] for problem in answered.json()["detail"]]
    (value,) = change.values()
    assert len(reasons) == 1 and str(value) in reasons[0], (
        f"the refusal of {refused} does not give one reason that names it: {reasons}"
    )
    assert not reasons[0].startswith(PYDANTIC_VALUE_ERROR), (
        f"the reason {refused} is refused for is not the service's own sentence: {reasons[0]}"
    )


def test_a_preference_given_as_null_follows_its_default_again(app: App) -> None:
    changed(
        app,
        {
            "interface_language": "en",
            "reading_language": "Deutsch",
            "translation_model": STANDIN_MODEL,
            "answering_model": TRANSLATION_MODEL,
            "translate_on_opening": True,
            "auto_flash": True,
        },
    )
    answered = changed(app, dict.fromkeys(PREFERENCE_NAMES))
    assert answered == defaults(), f"preferences given as null are not their defaults: {answered}"


def test_an_unchosen_preference_follows_its_setting_and_a_chosen_one_keeps_to_the_choice(
    start_app: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    first = start_app(language="Français")
    assert preferences(first)["reading_language"] == "Français", (
        "the reading language of an owner who chose none is not INFONIUM_LANGUAGE"
    )
    first.stop()
    second = start_app(language="Español")
    assert preferences(second)["reading_language"] == "Español", (
        "a change of INFONIUM_LANGUAGE does not reach an owner who never chose a reading language"
    )
    changed(second, {"reading_language": "Italiano"})
    second.stop()
    third = start_app(language="Suomi")
    monkeypatch.setattr(api.settings, "translation_model", STANDIN_MODEL)
    view = preferences(third)
    assert (view["reading_language"], view["translation_model"]) == ("Italiano", STANDIN_MODEL), (
        f"a chosen reading language does not stay, or an unchosen model does not follow its "
        f"setting: {view}"
    )


def test_a_chosen_model_no_longer_offered_or_reached_gives_way_to_its_default(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_glm_key(monkeypatch)
    changed(app, {"translation_model": glm_model(), "answering_model": glm_model()})
    monkeypatch.setattr(api.settings, "glm_api_key", None)
    unreached = preferences(app)
    assert (unreached["translation_model"], unreached["answering_model"]) == (
        TRANSLATION_MODEL,
        STANDIN_MODEL,
    ), f"a chosen model that cannot be reached does not give way to its default: {unreached}"
    app.model.reset(translating())
    document = kept(app, long_paragraphs(2))
    translated_whole(app, document.item_id)
    asked = {request.body["model"] for request in app.model.asked()}
    assert asked == {TRANSLATION_MODEL}, (
        f"a translation asked for without a model, its chosen model out of reach, asked {asked}"
    )
    with_glm_key(monkeypatch)
    assert preferences(app)["translation_model"] == glm_model(), (
        "a chosen model that can be reached again is not the owner's again"
    )
    monkeypatch.setattr(api.settings, "glm_models", [])
    view = preferences(app)
    assert (view["translation_model"], view["answering_model"]) == (
        TRANSLATION_MODEL,
        STANDIN_MODEL,
    ), f"a chosen model no longer offered does not give way to its default: {view}"


def test_the_preferences_are_the_owners_own(app: App) -> None:
    changed(app, {"reading_language": "English", "translate_on_opening": True})
    with as_owner(new_owner()):
        theirs = preferences(app)
        changed(app, {"interface_language": "en"})
    assert theirs == defaults(), f"another owner has the preferences of the first: {theirs}"
    mine = preferences(app)
    assert (mine["interface_language"], mine["reading_language"]) == ("zh", "English"), (
        f"another owner's change reached the first owner's preferences: {mine}"
    )


def test_chat_effort_is_kept_per_model_and_owner(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    with_glm_key(monkeypatch)
    first, second = api.settings.glm_models
    changed(app, {"chat_efforts": {first: "max"}})
    changed(app, {"answering_model": second, "chat_efforts": {second: "low"}})
    assert preferences(app)["chat_efforts"] == {first: "max", second: "low"}
    with as_owner(new_owner()):
        assert preferences(app)["chat_efforts"] == {}
        changed(app, {"chat_efforts": {first: "low"}})
    monkeypatch.setattr(api.settings, "chat_reasoning_efforts", {first: ["low"]})
    assert preferences(app)["chat_efforts"] == {second: "low"}
    monkeypatch.setattr(api.settings, "chat_reasoning_efforts", {})
    reset = changed(app, {"chat_efforts": {second: None}})
    assert reset["chat_efforts"] == {first: "max"}
    assert changed(app, {"chat_efforts": None})["chat_efforts"] == {}


@pytest.mark.parametrize(
    "name, level",
    [
        ("glm-5.3", "medium"),
        ("glm-5.3-flash", "none"),
        ("glm-5.3", "other"),
        (STANDIN_MODEL, "high"),
        (NOT_OFFERED, "low"),
    ],
)
def test_an_effort_not_offered_refuses_the_whole_change(
    app: App, monkeypatch: pytest.MonkeyPatch, name: str, level: str
) -> None:
    with_glm_key(monkeypatch)
    refused = app.client.patch(
        PREFERENCES_PATH, json={"chat_efforts": {name: level}, "interface_language": "en"}
    )
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert preferences(app) == defaults()


def test_a_library_kept_before_preferences_opens_with_the_defaults_and_takes_a_change(
    start_app: Callable[..., App], tmp_path: Path
) -> None:
    data = tmp_path / DATA_FOLDER
    data.mkdir()
    shutil.copyfile(KEPT_FILE, data / LIBRARY_FILE)
    app = start_app()
    listed = app.client.get("/api/items")
    assert listed.status_code == HTTPStatus.OK and listed.json(), (
        f"a library kept before preferences does not list its items: {listed.text}"
    )
    assert preferences(app) == defaults(), (
        "the owner of a library kept before preferences does not have the defaults"
    )
    changed(app, {"reading_language": "English"})
    app.stop()
    again = start_app()
    assert preferences(again)["reading_language"] == "English", (
        "a change in a library kept before preferences is not kept when it opens again"
    )


def test_the_reading_languages_are_offered_in_order_with_their_tags_and_the_default(
    start_app: Callable[..., App],
) -> None:
    app = start_app(language="繁體中文")
    served = app.client.get(LANGUAGES_PATH)
    assert served.status_code == HTTPStatus.OK, f"GET of the languages failed: {served.text}"
    assert served.json() == {
        "languages": [language_view(name) for name, _ in OFFERED_LANGUAGES],
        "default": "繁體中文",
    }, (
        f"the reading languages offered are not those of S3, each with its names in the "
        f"interface's languages, with the default: {served.json()}"
    )


# S6: the models asked where a request names none.


OPERATIONS: dict[str, Callable[[App, str, dict[str, str]], Any]] = {
    "translation PUT": lambda app, item, query: app.client.put(
        translation_path(item), params=query
    ),
    "translation POST": lambda app, item, query: app.client.post(
        translation_path(item), params=query
    ),
    "digest POST": lambda app, item, query: app.client.post(
        f"/api/items/{item}/digest", params=query, json=OVERVIEW
    ),
    "block again": lambda app, item, query: app.client.post(block_path(item, 0), params=query),
    "item question": lambda app, item, query: asking(
        app.client, f"/api/items/{item}/conversation?{httpx2.QueryParams(query)}", QUESTION
    ),
    "library question": lambda app, item, query: asking(
        app.client, f"{LIBRARY_CONVERSATION}?{httpx2.QueryParams(query)}", QUESTION
    ),
}
# Which preference each operation follows, and so which default it had.
FOLLOWS = {
    "translation PUT": "translation_model",
    "translation POST": "translation_model",
    "digest POST": "answering_model",
    "block again": "answering_model",
    "item question": "answering_model",
    "library question": "answering_model",
}


def models_asked(app: App, sent: int) -> set[str]:
    # The models asked since so many requests were sent, the translation's included: a test
    # waits for a translation to end.
    return {asked.body["model"] for asked in app.model.asked()[sent:]}


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_request_that_names_no_model_asks_the_owners_preference_and_one_that_names_one_asks_it(
    app: App, operation: str
) -> None:
    app.model.reset(translating())
    preferred = TRANSLATION_MODEL if FOLLOWS[operation] == "answering_model" else STANDIN_MODEL
    other = STANDIN_MODEL if preferred == TRANSLATION_MODEL else TRANSLATION_MODEL
    changed(app, {FOLLOWS[operation]: preferred})
    for query, expected in (({}, preferred), ({"model": other}, other)):
        document = kept(app, long_paragraphs(3))
        if operation == "block again":
            translated_whole(app, document.item_id)
        sent = len(app.model.asked())
        OPERATIONS[operation](app, document.item_id, query)
        if operation.startswith("translation"):
            settled(app, document.item_id)
        asked = models_asked(app, sent)
        assert asked == {expected}, (
            f"{operation} with {query or 'no model'} asked {asked}, where the owner prefers "
            f"{preferred}"
        )


def test_the_models_offered_and_their_defaults_are_answered_as_before_whatever_is_preferred(
    app: App,
) -> None:
    before = app.client.get(MODELS_PATH).json()
    changed(app, {"translation_model": STANDIN_MODEL, "answering_model": TRANSLATION_MODEL})
    after = app.client.get(MODELS_PATH).json()
    assert after == before and (after["translation"], after["answering"]) == (
        TRANSLATION_MODEL,
        STANDIN_MODEL,
    ), f"GET /api/models changed with the owner's preferences: {after}"


def test_a_translation_asked_for_without_a_model_surveys_with_the_preferred_model(
    app: App,
) -> None:
    app.model.reset(translating())
    changed(app, {"translation_model": STANDIN_MODEL})
    document = kept(app, long_paragraphs(2))
    translated_whole(app, document.item_id)
    surveyed = {asked.body["model"] for asked in app.model.asked() if is_survey(asked)}
    passages = {asked.body["model"] for asked in passage_requests(app)}
    assert surveyed == passages == {STANDIN_MODEL}, (
        f"a translation of the preferred {STANDIN_MODEL} surveyed with {surveyed} and "
        f"translated with {passages}"
    )
