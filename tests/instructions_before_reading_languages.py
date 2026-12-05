import json
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path

from pydantic import BaseModel

from infonium.document import Block, Heading, Paragraph
from infonium.recipe import DigestStyle
from tests.model_standin import Asked
from tests.service import App
from tests.translation_standin import (
    asks_passages,
    block_path,
    is_survey,
    kept,
    survey_reply,
    translated_whole,
    translating,
)

# What the service of commit c8f9dd0, the last before reading languages, told the models in
# 简体中文, for the test in tests/test_reading_languages.py that holds every later service to
# it: the survey and the passages of a translation whose survey keeps a term in English and
# translates a name, a block asked again where the document first uses the kept term and one
# where it does not, and a digest of every style. The file was made by running this file
# alone, `uv run pytest tests/instructions_before_reading_languages.py`, at that commit: it is
# not collected otherwise, for its name is not that of a test module, and the file is made
# only where none is.
FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "instructions_before_reading_languages.json"
)
SIMPLIFIED_CHINESE = "简体中文"
KEPT_TERM = "lumenhash"
NAME = "Quillmoor"
NAME_TRANSLATION = "奎尔穆尔港"
BLOCKS: list[Block] = [
    Heading(level=1, text="How Quillmoor keeps its ferry book", marks=[]),
    Paragraph(
        text="The keepers of Quillmoor seal every crossing with a lumenhash before they write "
        "it down in the ferry book.",
        marks=[],
    ),
    Paragraph(
        text="A ferry that runs late is written in red ink, and the council counts the red "
        "lines at the end of each winter.",
        marks=[],
    ),
    Paragraph(
        text="Each lumenhash is checked against the one before it, so that a page torn out "
        "of the book is noticed at once.",
        marks=[],
    ),
    Paragraph(
        text="After the third winter the council moved the departure to half past eight.",
        marks=[],
    ),
]
# The block that first uses the kept term, and one that uses it later.
FIRST_USE_BLOCK = 1
LATER_USE_BLOCK = 3
CUSTOM_INSTRUCTIONS = "Three sentences on what the ferry book records, then one on why."


class Told(BaseModel):
    # Each request as its messages, every one a role and a text.
    survey: list[tuple[str, str]]
    passages: list[list[tuple[str, str]]]
    again_at_the_first_use: list[tuple[str, str]]
    again_later: list[tuple[str, str]]
    digests: dict[DigestStyle, list[tuple[str, str]]]


def asked_since(app: App, sent: int) -> Asked:
    [asked] = app.model.asked()[sent:]
    return asked


def told_in_simplified_chinese(app: App) -> Told:
    # The requests of a translation, of two blocks asked again and of a digest of each style,
    # made by a service that translates into 简体中文 and has nothing chosen otherwise.
    app.model.reset(
        translating(survey=survey_reply(terms={KEPT_TERM: KEPT_TERM, NAME: NAME_TRANSLATION}))
    )
    document = kept(app, BLOCKS)
    translated_whole(app, document.item_id)
    asked = app.model.asked()
    again: list[list[tuple[str, str]]] = []
    for number in (FIRST_USE_BLOCK, LATER_USE_BLOCK):
        sent = len(app.model.asked())
        answered = app.client.post(block_path(document.item_id, number))
        assert answered.status_code == HTTPStatus.OK, f"block {number} again: {answered.text}"
        again.append(asked_since(app, sent).messages())
    digests: dict[DigestStyle, list[tuple[str, str]]] = {}
    for style in DigestStyle:
        body: dict[str, str] = {"style": style}
        if style == DigestStyle.CUSTOM:
            body["instructions"] = CUSTOM_INSTRUCTIONS
        sent = len(app.model.asked())
        written = app.client.post(f"/api/items/{document.item_id}/digest", json=body)
        assert written.status_code == HTTPStatus.OK, f"a digest of {style}: {written.text}"
        digests[style] = asked_since(app, sent).messages()
    [survey] = [request.messages() for request in asked if is_survey(request)]
    return Told(
        survey=survey,
        passages=sorted(request.messages() for request in asked if asks_passages(request)),
        again_at_the_first_use=again[0],
        again_later=again[1],
        digests=digests,
    )


def test_make_the_instructions_told_before_reading_languages(
    start_app: Callable[..., App],
) -> None:
    told = told_in_simplified_chinese(start_app(language=SIMPLIFIED_CHINESE))
    with FIXTURE.open("x", encoding="utf-8") as kept_file:
        json.dump(told.model_dump(mode="json"), kept_file, ensure_ascii=False, indent=1)
        kept_file.write("\n")
