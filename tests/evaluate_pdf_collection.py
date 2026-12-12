"""Run the two synthetic editorial judgements against the PDF recognition model."""

import json
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from infonium.api import pdf_works_model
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
    model = pdf_works_model()
    failures = []
    for case in cases:
        document = document_of(
            "evaluation",
            "synthetic",
            "0" * 64,
            PDF_MEDIA_TYPE,
            [Paragraph(text=text, marks=[]) for text in case.blocks],
        )
        result = assessed(document, lambda: model)
        actual = [(work.first, work.last) for work in result.works]
        print(json.dumps({"case": case.name, "model": model.name, "ranges": actual}), flush=True)
        if actual != case.works:
            failures.append(case.name)
    if failures:
        raise SystemExit("Unexpected ranges in: " + ", ".join(failures))


if __name__ == "__main__":
    main()
