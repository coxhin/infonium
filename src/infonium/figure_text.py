"""Read horizontal labels from the saved crop of a PDF figure."""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from infonium import lineage
from infonium.document import ExtractedPicture, Figure, PagePlace

if TYPE_CHECKING:
    from infonium.pdf import Area

logger = logging.getLogger(__name__)
OCR_TAKES = re.compile(r"PATH|TESSDATA_PREFIX")
MIN_CONFIDENCE = 65
FIGURE_SECONDS = 15
DOCUMENT_SECONDS = 120


def labels_in(tsv: str, picture: ExtractedPicture, region: Area) -> list[Figure]:
    # TSV word boxes are pixels from the top left of the displayed crop. Its page has
    # already been turned upright. Each line keeps a separate citation and translation.
    lines: dict[tuple[str, ...], list[tuple[str, int, int, int, int]]] = {}
    for row in tsv.splitlines()[1:]:
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5" or not fields[11].strip():
            continue
        try:
            x, y, width, height = map(int, fields[6:10])
            confident = float(fields[10]) >= MIN_CONFIDENCE
        except ValueError:
            continue
        x_end, y_end = x + width, y + height
        if confident and 0 <= x < x_end <= picture.width and 0 <= y < y_end <= picture.height:
            lines.setdefault(tuple(fields[1:5]), []).append((fields[11], x, y, x_end, y_end))
    labels = []
    for words in lines.values():
        text = " ".join(word[0] for word in words)
        left = region.left + min(word[1] for word in words) / picture.width * region.width
        top = region.top + min(word[2] for word in words) / picture.height * region.height
        right = region.left + max(word[3] for word in words) / picture.width * region.width
        bottom = region.top + max(word[4] for word in words) / picture.height * region.height
        place = PagePlace(
            start=0,
            end=len(text),
            page=region.page,
            left=left,
            top=top,
            width=min(1.0, right) - left,
            height=min(1.0, bottom) - top,
        )
        labels.append(Figure(source="", text=text, places=[place]))
    return labels


def read_labels(
    program: Path, languages: str, picture: ExtractedPicture, region: Area, seconds: float
) -> list[Figure]:
    command: list[str | Path] = [
        program,
        picture.file,
        "stdout",
        "-l",
        languages,
        "--psm",
        "11",
        "-c",
        "tessedit_create_tsv=1",
    ]
    try:
        with lineage.started(
            command,
            OCR_TAKES,
            {"OMP_THREAD_LIMIT": "1"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as engine:
            output, _ = engine.communicate(timeout=min(FIGURE_SECONDS, seconds))
            if engine.returncode == 0:
                return labels_in(output.decode("utf-8", "replace"), picture, region)
    except (OSError, subprocess.TimeoutExpired) as failure:
        logger.warning("Figure OCR on page %d failed: %s", region.page + 1, failure)
        return []
    logger.warning("Figure OCR failed on page %d (exit %d)", region.page + 1, engine.returncode)
    return []
