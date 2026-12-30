import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from argo.cli import app
from argo.trace_locations import MAX_TRACE, locate
from benchmarks import traceback_navigation as bench


@pytest.fixture
def package(tmp_path):
    root = tmp_path / "demo"
    root.mkdir()
    (root / "worker.py").write_text(
        "raise RuntimeError('never import me')\n"
        "def outer(): pass\nclass A:\n    async def work(self): pass\n"
        "class B:\n    def work(self): pass\n")
    return root


def test_cli_deduplicates_and_labels_stale_locations(package):
    trace = ('  File "/private/demo/worker.py", line 777, in outer\r\n'
             '  File "C:\\demo\\worker.py", line 6, in work\r\n'
             '  File "demo/worker.py", line 6, in work\n'
             '  File "other/worker.py", line 4, in work\n'
             '  File "demo/worker.py", line 1, in work\n')
    args = ["trace-locations", str(package)]
    result = CliRunner().invoke(app, args + ["--json"], input=trace)
    assert result.exit_code == 0
    assert json.loads(result.stdout) == [
        dict(path="demo/worker.py", line=6, symbol="worker.B.work", match="line"),
        dict(path="demo/worker.py", line=2, symbol="worker.outer", match="name-only"),
    ]
    result = CliRunner().invoke(app, args + ["--exact"], input=trace)
    assert result.stdout.strip() == "demo/worker.py:6  worker.B.work  (line)"
    assert len(locate(package, trace, limit=1)) == 1


def test_external_malformed_and_no_trace(package):
    for text in ("none", 'File "demo/../worker.py", line 2, in outer',
                 'File "/notdemo/worker.py", line 2, in outer',
                 'File "demo/worker.py", line -1, in outer',
                 'File "demo/worker.py", line 2, in missing'):
        assert locate(package, text) == []
    with pytest.raises(ValueError):
        locate(package, "x" * (MAX_TRACE + 1))


def test_no_symlink_or_unparseable_source(package, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("def target(): pass")
    (package / "alias.py").symlink_to(outside)
    (package / "broken.py").write_text("def target(")
    (package / "other").symlink_to(tmp_path, target_is_directory=True)
    for name in ("alias", "broken", "other/outside"):
        assert not locate(package, f'File "demo/{name}.py", line 1, in target')
    alias = tmp_path / "link"
    alias.symlink_to(package, target_is_directory=True)
    with pytest.raises(ValueError):
        locate(alias, "")


def test_trace_replay_and_stale_controls():
    path = Path(bench.__file__).with_name("results") / "traceback_20261230.json"
    report = json.loads(path.read_text())
    result = bench.summarize(report)
    assert result["advance"]
    assert result["arms"]["trace"]["complete"] == 5
    assert result["arms"]["lexical"]["complete"] == 3
    assert result["controls"]["no_frames"] == 2
    report["rows"][0]["arms"]["shifted"]["resolved"][0] = "different"
    assert not bench.summarize(report)["advance"]
    report["rows"].pop()
    with pytest.raises(ValueError):
        bench.summarize(report)
