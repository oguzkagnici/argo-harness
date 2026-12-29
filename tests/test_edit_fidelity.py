from pathlib import Path

from argo.config import ArgoConfig
from argo.tools.base import ToolContext
from argo.tools.files import _edit_file, _read_file, _write_file
from benchmarks.edit_fidelity import replay


def test_edit_fidelity(tmp_path):
    checks = replay(tmp_path)
    assert len(checks) == 10 and all(checks.values()), checks


def test_line_endings_and_repeated_edits(tmp_path):
    ctx = ToolContext(ArgoConfig(workspace=tmp_path))
    path = tmp_path / "sample"
    path.write_bytes("α\r\nb\nc\rd".encode())
    _read_file(ctx, path.name, limit=1)
    assert not _edit_file(ctx, path.name, "α\nb\nc", "α\r\nB\nC\nX").is_error
    assert path.read_bytes() == "α\r\nB\nC\nX\rd".encode()
    assert not _edit_file(ctx, path.name, "X", "Y").is_error
    assert not _write_file(ctx, path.name, "new").is_error
    assert not _edit_file(ctx, path.name, "new", "edited").is_error


def test_conflict_during_edit(tmp_path, monkeypatch):
    ctx = ToolContext(ArgoConfig(workspace=tmp_path))
    path = tmp_path / "sample"
    path.write_bytes(b"match")
    read = Path.read_bytes

    def read_and_change(p):
        raw = read(p)
        p.write_bytes(b"external")
        return raw

    monkeypatch.setattr(Path, "read_bytes", read_and_change)
    assert _edit_file(ctx, path.name, "match", "change").is_error
    assert read(path) == b"external"


def test_ambiguity_reports_lines_without_content(tmp_path):
    ctx = ToolContext(ArgoConfig(workspace=tmp_path))
    path = tmp_path / "sample"
    path.write_bytes(b"private\r\nabc\r\nabc")
    result = _edit_file(ctx, path.name, "abc", "x")
    assert result.is_error and "2 and 3" in result.content and "private" not in result.content
    assert _edit_file(ctx, path.name, "", "x", True).is_error
    path.write_bytes(b"\x00abc")
    assert _edit_file(ctx, path.name, "abc", "x").is_error
