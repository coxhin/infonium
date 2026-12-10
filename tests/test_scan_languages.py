import json
import sys

import pytest
from scripts.scan_languages import characters, edit_distance, main


def test_character_error_counts_insertions_deletions_and_substitutions() -> None:
    assert characters("e\u0301\n !") == "é!"
    assert edit_distance("abc", "axyz") == 3
    assert edit_distance("abc", "") == 3
    assert edit_distance("a", "aaaa") == 3


def test_archived_scans_give_the_published_scores(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["scan_languages.py"])
    main()
    scores = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(row["sample"], row["characters"], row["edits"]) for row in scores] == [
        ("marks_scan", 733, 2),
        ("vertical_scan", 220, 0),
    ]
