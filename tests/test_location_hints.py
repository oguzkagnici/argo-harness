import json
from pathlib import Path

import pytest

from benchmarks import location_hints as hints


def test_explicit_symbols_and_line_locations():
    index = hints.Index({"pkg.main": "class Handler:\n    def run(self): return do_work()\n"
                         "def do_work(): pass\ndef empty(): pass\n"})
    assert hints.symbol_candidates(index, "empty run") == []
    keys = hints.symbol_candidates(index, "Handler.run() empty()")
    assert keys == ["pkg.main.Handler.run", "pkg.main.empty", "pkg.main.do_work"]
    result = hints.hints(index, "app", ["pkg.main.empty"], keys + keys)
    assert list(result.values()) == ["src/app/pkg/main.py:2 pkg.main.Handler.run\n",
                                     "src/app/pkg/main.py:3 pkg.main.do_work\n"]


def test_budget_is_utf8_and_no_lexical_fallback():
    index = hints.Index({"m": "def one(): pass\ndef two(): pass\ndef three(): pass"})
    assert hints.hints(index, "ü"*125, [], index.keys) == {}
    assert len(hints.hints(index, "app", [], index.keys)) == 2
    assert hints.hints(index, "app", [], []) == {}


def test_hint_replay_checks_source_and_budget():
    path = Path(hints.__file__).with_name("results") / "location_hints_20261229.json"
    report = json.loads(path.read_text())
    scores = hints.summarize(report)
    assert not scores["advance"]
    new = scores["cohorts"]["replication"]["original"]
    assert new["symbols"]["complete"] == new["lexical"]["complete"] == 5
    assert new["symbols"]["extra"] == 3
    report["rows"][0]["symbols"] = {"unrelated": "x"*257}
    with pytest.raises(ValueError, match="budget"):
        hints.summarize(report)
    report["rows"][0]["source"].pop()
    with pytest.raises(ValueError, match="source selection"):
        hints.summarize(report)
