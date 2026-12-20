import json
import sys
from pathlib import Path

import pytest

from infonium.accounts import console
from infonium.plugin_manifest import read_manifest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/plugins/connector/plugin.json"


def test_connector_check_needs_only_a_manifest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (tmp_path / "plugin.json").write_bytes(EXAMPLE.read_bytes())
    monkeypatch.setenv("INFONIUM_DATA_DIR", str(tmp_path / "missing-library"))
    for path in (tmp_path, tmp_path / "plugin.json"):
        monkeypatch.setattr(sys, "argv", ["infonium", "plugin", "check", str(path)])
        console.main()
        assert "example-connector: valid v1 connector manifest" in capsys.readouterr().out
    assert not (tmp_path / "missing-library").exists()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("protocol_version", True),
        ("protocol_version", 2),
        ("kind", "other"),
        ("name", "   "),
        ("name", "a" * 121),
        ("version", "next"),
        ("version", "0.1.0\n"),
        ("id", "example\n"),
        ("client_id", "reader\n"),
        ("client_id", "space here"),
        ("scopes", []),
        ("scopes", ["unknown"]),
        ("scopes", ["items:read", "items:read"]),
        ("client_secret", "sensitive-value"),
    ],
)
def test_connector_check_reports_invalid_field(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    field: str,
    value: object,
) -> None:
    manifest = tmp_path / "plugin.json"
    fields = json.loads(EXAMPLE.read_bytes())
    fields[field] = value
    manifest.write_text(json.dumps(fields))
    monkeypatch.setattr(sys, "argv", ["infonium", "plugin", "check", str(manifest)])
    with pytest.raises(SystemExit) as failure:
        console.main()
    assert failure.value.code == 1
    error = capsys.readouterr().err
    assert field in error
    assert "sensitive-value" not in error


def test_connector_rejects_repeated_fields_and_missing_manifest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "argv", ["infonium", "plugin", "check", str(tmp_path)])
    with pytest.raises(SystemExit):
        console.main()
    assert "regular file" in capsys.readouterr().err
    (tmp_path / "plugin.json").write_text('{"name":"First","name":"Second"}')
    with pytest.raises(SystemExit):
        console.main()
    assert "each field only once" in capsys.readouterr().err


def test_manifest_versions_follow_json_integer_semantics(tmp_path: Path) -> None:
    path = tmp_path / "plugin.json"
    fields = json.loads(EXAMPLE.read_bytes())
    path.write_text(json.dumps(fields | {"protocol_version": 1.0}))
    assert read_manifest(path).protocol_version == 1
