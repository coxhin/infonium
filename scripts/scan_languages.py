"""Score archived readings or run infonium's installed PDF engine on the same scans."""

import argparse
import gzip
import json
import os
import sys
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

from infonium.mineru import (
    BACKEND_KEY,
    READ_AS_PICTURES_KEY,
    VERSION_KEY,
    ParsedFile,
)
from infonium.pdf import NoReadablePdfText, extract_pdf

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
SAMPLES = {"en": "marks_scan", "ja-vertical": "vertical_scan"}


def characters(text: str) -> str:
    return "".join(unicodedata.normalize("NFC", text).split())


def edit_distance(reference: str, reading: str) -> int:
    previous = list(range(len(reading) + 1))
    for row, expected in enumerate(reference, 1):
        current = [row]
        for column, actual in enumerate(reading, 1):
            current.append(
                min(
                    previous[column] + 1,
                    current[-1] + 1,
                    previous[column - 1] + (expected != actual),
                )
            )
        previous = current
    return previous[-1]


def engine_command(argument: str) -> Path:
    # Path("./mineru") loses the directory and subprocess would search PATH for it.
    return Path(argument).absolute() if os.path.dirname(argument) else Path(argument)


def reading(sample: str, engine: Path | None) -> tuple[str, dict[str, object]]:
    pdf = FIXTURES / "pdf"
    if engine is None:
        saved = json.loads((pdf / "readings" / f"{sample}.json").read_bytes())
        words = "\n".join(block["text"] for block in saved["blocks"])
        with gzip.open(pdf / "engine" / f"{sample}.json.gz", "rb") as archived:
            middle = json.load(archived)["middle"]
        return words, {
            "version": middle[VERSION_KEY],
            "backend": middle[BACKEND_KEY],
            "ocr_enabled": middle[READ_AS_PICTURES_KEY],
        }

    windows: list[tuple[int, dict[str, object]]] = []

    def report(parsed: ParsedFile) -> None:
        windows.append(
            (
                len(parsed.pdf_info),
                {
                    "version": parsed.version,
                    "backend": parsed.backend,
                    "ocr_enabled": parsed.read_as_pictures,
                },
            )
        )

    path = pdf / "samples" / f"{sample}.pdf"
    with TemporaryDirectory() as temporary:
        try:
            result = extract_pdf(path, path.name, engine, Path(temporary), report_window=report)
        except NoReadablePdfText:
            words = ""
        else:
            words = "\n".join(block.text for block in result.blocks)

    if len(windows) == 1:
        return words, windows[0][1]
    reports = []
    first = 1
    for count, settings in windows:
        reports.append({"first_page": first, "last_page": first + count - 1, **settings})
        first += count
    return words, {"windows": reports}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=engine_command, help="run this MinerU command on each PDF")
    args = parser.parse_args()
    exit_code = 0
    for language, sample in SAMPLES.items():
        row: dict[str, object] = {
            "language": language,
            "sample": sample,
            "source": "archive" if args.engine is None else "live",
            "characters": None,
            "edits": None,
            "cer": None,
        }
        try:
            reference = characters((FIXTURES / "scan_languages" / f"{sample}.txt").read_text())
            row["characters"] = len(reference)
            if not reference:
                raise ValueError("the reference transcript has no characters")
            words, reported = reading(sample, args.engine)
            actual = characters(words)
            edits = edit_distance(reference, actual)
            row.update(
                status="ok" if actual else "empty",
                engine=reported,
                edits=edits,
                cer=round(edits / len(reference), 5),
            )
            if not actual:
                exit_code = max(exit_code, 1)
        except Exception as failure:
            # Each sample gets a result even when its engine, output or reference fails.
            row.update(status="error", error=str(failure))
            print(f"{sample}: {failure}", file=sys.stderr)
            exit_code = 2
        print(json.dumps(row), flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
