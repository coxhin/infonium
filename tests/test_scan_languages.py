import gzip
import json
import os
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest
from scripts import scan_languages
from scripts.scan_languages import characters, edit_distance, main

from infonium import mineru
from tests.pdf_engine_standin import PDF_DATA
from tests.test_pdf import text_region


def test_character_error_counts_insertions_deletions_and_substitutions() -> None:
    assert characters("e\u0301\n !") == "é!"
    assert edit_distance("abc", "axyz") == 3
    assert edit_distance("abc", "") == 3
    assert edit_distance("a", "aaaa") == 3


def test_archived_scans_give_the_published_scores(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["scan_languages.py"])
    assert main() == 0
    scores = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    for row in scores:
        assert row["status"] == "ok"
        assert row["source"] == "archive"
        assert row["engine"] == {"version": "3.4.2", "backend": "hybrid", "ocr_enabled": True}
    assert [(row["sample"], row["characters"], row["edits"]) for row in scores] == [
        ("marks_scan", 733, 2),
        ("vertical_scan", 220, 0),
    ]


@pytest.mark.parametrize(("first_status", "exit_code"), [("empty", 1), ("error", 2), ("ok", 0)])
def test_batch_scores_every_sample_after_an_empty_or_failed_reading(
    first_status: str,
    exit_code: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    standin_pdf_engine: Callable[..., Path],
) -> None:
    replay = json.loads(gzip.decompress((PDF_DATA / "engine" / "marks_scan.json.gz").read_bytes()))
    if first_status == "empty":
        page = replay["middle"]["pdf_info"][0]
        page.update(preproc_blocks=[], para_blocks=[], discarded_blocks=[])
        replay["model"] = [[]]
    else:
        replay["middle"]["_ocr_enable"] = False
    results = tmp_path / "results.json.gz"
    results.write_bytes(gzip.compress(json.dumps(replay).encode()))
    first = standin_pdf_engine("marks_scan", results)
    second = standin_pdf_engine("vertical_scan")
    if first_status == "error":
        first.write_text("#!/bin/sh\necho 'engine failed on first sample'\nexit 3\n")

    monkeypatch.chdir(tmp_path)
    local = tmp_path / "mineru"
    local.write_text(
        f'#!/bin/sh\nif test -e first.called; then exec {shlex.quote(str(second))} "$@"; fi\n'
        f'touch first.called\nexec {shlex.quote(str(first))} "$@"\n'
    )
    local.chmod(0o755)
    path_dir = tmp_path / "bin"
    path_dir.mkdir()
    other = path_dir / "mineru"
    other.write_text("#!/bin/sh\necho 'engine from PATH'\nexit 4\n")
    other.chmod(0o755)
    monkeypatch.setenv("PATH", f"{path_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(sys, "argv", ["scan_languages.py", "--engine", "./mineru"])
    assert main() == exit_code
    first_row, second_row = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert first_row["status"] == first_status
    assert first_row["source"] == second_row["source"] == "live"
    assert second_row["sample"] == "vertical_scan" and second_row["status"] == "ok"
    assert second_row["edits"] == 0
    if first_status == "empty":
        assert first_row["edits"] == first_row["characters"] == 733
        assert first_row["cer"] == 1
        assert first_row["engine"]["ocr_enabled"] is True
    elif first_status == "error":
        assert first_row["error"] == "engine failed on first sample"
        assert first_row["edits"] is None and first_row["cer"] is None
    else:
        assert first_row["engine"]["ocr_enabled"] is False
        assert second_row["engine"]["ocr_enabled"] is True

    monkeypatch.setattr(sys, "argv", ["scan_languages.py", "--engine", "mineru"])
    assert main() == 2
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["error"] for row in rows] == ["engine from PATH", "engine from PATH"]


@pytest.mark.parametrize(("count", "layered"), [(65, False), (1, True)])
def test_evaluator_reports_engine_settings_before_window_cleanup(
    count: int, layered: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    samples = tmp_path / "pdf" / "samples"
    samples.mkdir(parents=True)
    with pikepdf.new() as doc:
        if layered:
            layer = doc.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.OCG, Name="Revision"))
            doc.Root.OCProperties = pikepdf.Dictionary(
                OCGs=[layer], D=pikepdf.Dictionary(ON=[layer])
            )
        for _ in range(count):
            doc.add_blank_page(page_size=(300, 400))
        doc.save(samples / "scan.pdf")

    folders: list[Path] = []
    pages_read = 0

    def results(request: mineru.FileToParse, page_count: int) -> Path:
        nonlocal pages_read
        assert all(not folder.exists() for folder in folders)
        folders.append(request.folder)
        pages = [
            {
                "page_idx": n,
                "page_size": [300, 400],
                "preproc_blocks": [text_region(0, (10, 20, 100, 50), f"Leaf {pages_read + n + 1}")],
                "para_blocks": [],
                "discarded_blocks": [],
            }
            for n in range(page_count)
        ]
        pages_read += page_count
        ocr = len(folders) == 1
        file = request.folder / "scan_middle.json"
        file.write_text(
            json.dumps(
                {
                    "_version_name": "3.4.2",
                    "_backend": "hybrid",
                    "_ocr_enable": ocr,
                    "pdf_info": pages,
                }
            )
        )
        if ocr:
            (request.folder / "scan_model.json").write_text(json.dumps([[] for _ in pages]))
        return file

    monkeypatch.setattr(mineru, "engine_results", results)
    monkeypatch.setattr(scan_languages, "FIXTURES", tmp_path)
    words, engine = scan_languages.reading("scan", tmp_path / "engine")
    assert words.splitlines() == [f"Leaf {n}" for n in range(1, count + 1)]
    assert all(not folder.exists() for folder in folders)
    first = {"version": "3.4.2", "backend": "hybrid", "ocr_enabled": True}
    if count == 1:
        assert engine == first
    else:
        assert engine == {
            "windows": [
                {**first, "first_page": 1, "last_page": 64},
                {**first, "first_page": 65, "last_page": 65, "ocr_enabled": False},
            ]
        }
