"""Score archived readings or run infonium's installed PDF engine on the same scans."""

import argparse
import json
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

from infonium.pdf import extract_pdf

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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, help="run this MinerU command on each PDF")
    args = parser.parse_args()
    for language, sample in SAMPLES.items():
        pdf = FIXTURES / "pdf"
        if args.engine is None:
            saved = json.loads((pdf / "readings" / f"{sample}.json").read_text())
            words = "\n".join(block["text"] for block in saved["blocks"])
        else:
            with TemporaryDirectory() as folder:
                path = pdf / "samples" / f"{sample}.pdf"
                result = extract_pdf(path, path.name, args.engine, Path(folder))
                words = "\n".join(block.text for block in result.blocks)
        reference = characters((FIXTURES / "scan_languages" / f"{sample}.txt").read_text())
        edits = edit_distance(reference, characters(words))
        print(
            json.dumps(
                {
                    "language": language,
                    "sample": sample,
                    "source": "archive" if args.engine is None else "live",
                    "characters": len(reference),
                    "edits": edits,
                    "cer": round(edits / len(reference), 5),
                }
            )
        )


if __name__ == "__main__":
    main()
