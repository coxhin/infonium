from collections.abc import Callable

from tests.instructions_before_reading_languages import (
    FIXTURE,
    SIMPLIFIED_CHINESE,
    Told,
    told_in_simplified_chinese,
)
from tests.service import App

# The judgments of the reading languages: what the models are told in each language, and the
# translations and digests made in the owner's.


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
