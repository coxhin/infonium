"""Run the two synthetic editorial judgements against the configured digest model."""

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from infonium.api import is_ready, language_model, offered_models, settings
from infonium.document import PDF_MEDIA_TYPE, Paragraph, document_of
from infonium.pdf_collection import assessed


class Case(BaseModel):
    name: str
    works: list[tuple[int, int]]
    blocks: list[str]


def main() -> None:
    cases = TypeAdapter(list[Case]).validate_json(
        Path(__file__).with_name("fixtures").joinpath("pdf/collection_evaluation.json").read_bytes()
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        choices=[name for name in offered_models() if is_ready(name)],
        default=settings.model,
    )
    model = language_model(parser.parse_args().model)
    failures = []
    for case in cases:
        document = document_of(
            "evaluation",
            "synthetic",
            "0" * 64,
            PDF_MEDIA_TYPE,
            [Paragraph(text=text, marks=[]) for text in case.blocks],
        )
        result = assessed(document, model)
        actual = [(work.first, work.last) for work in result.works]
        print(json.dumps({"case": case.name, "model": model.name, "ranges": actual}), flush=True)
        if actual != case.works:
            failures.append(case.name)
    if failures:
        raise SystemExit("Unexpected ranges in: " + ", ".join(failures))


if __name__ == "__main__":
    main()
