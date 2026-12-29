import json
from pathlib import Path

import pytest

from benchmarks import navigation as nav


def test_alias_and_reverse_edges():
    index = nav.Index({"pkg.main": "from ..helpers import run as start\ndef wrapper(): return start()",
                       "helpers": "def run(): pass"})
    assert index.callees["pkg.main.wrapper"] == ["helpers.run"]
    assert index.callers["helpers.run"] == ["pkg.main.wrapper"]
    assert index.search("wrapper", "graph")[:2] == ["pkg.main.wrapper", "helpers.run"]
    assert index.search("run", "graph")[:2] == ["helpers.run", "pkg.main.wrapper"]


def test_methods_and_ambiguous_names():
    index = nav.Index({"mod": "class A:\n    async def run(self): return self.done()\n"
                              "    def done(self): pass\nclass B:\n    def run(self): pass"})
    assert index.roots("run") == []
    assert index.roots("A.run()") == ["mod.A.run"]
    assert index.search("A.run", "graph")[:2] == ["mod.A.run", "mod.A.done"]
    assert index.search("unseen", "reserved") == []


def test_reserved_retains_first_two_lexical_hits():
    index = nav.Index({"a": "def first(): return 'query'\ndef second(): return 'query'\n"
                             "def third(): return 'query'\ndef helper(): pass"})
    query = "helper query query query"
    ranked = index.search(query, "reserved")
    assert ranked[:2] == index.search(query, "bm25")[:2]
    assert "a.helper" in ranked and len(set(ranked)) == 3


def test_replay_counts_all_targets_and_rejects_regressions():
    path = Path(nav.__file__).with_name("results") / "navigation_20261229.json"
    report = json.loads(path.read_text())
    arms = nav.summarize(report)["arms"]
    assert arms["bm25"]["original"]["any_hit"] == 4
    assert arms["bm25"]["original"]["complete"] == 3
    for key in ("reserved", "graph"):
        assert arms[key]["original"]["complete"] == 7
        assert arms[key]["lost"] and not arms[key]["advance"]
    report["rows"].pop()
    with pytest.raises(ValueError):
        nav.summarize(report)


def test_fourth_preserves_prefix_and_scores_against_four():
    path = Path(nav.__file__).with_name("results") / "navigation_fourth_20261229.json"
    report = json.loads(path.read_text())
    result = nav.summarize(report)
    assert result["limit"] == 4 and result["arms"]["fourth"]["advance"]
    assert result["arms"]["bm25"]["original"]["complete"] == 3
    assert result["arms"]["fourth"]["original"]["complete"] == 7
    report["rows"][0]["misleading"]["fourth"]["ranked"][0] = "unknown"
    with pytest.raises(ValueError, match="prefix"):
        nav.summarize(report)


def test_fourth_falls_back_to_lexical_without_identifier():
    index = nav.Index({str(i): f"def helper{i}(): return 'text'" for i in range(6)})
    baseline = index.search("text", "bm25", 4)
    assert len(baseline) == 4 and index.search("text", "fourth", 4) == baseline


def test_replication_tracks_lost_targets_even_when_hit_count_ties():
    path = Path(nav.__file__).with_name("results") / "navigation_replication_20261229.json"
    report = json.loads(path.read_text())
    arms = nav.summarize(report)["arms"]
    assert arms["fourth"]["original"]["complete"] == arms["bm25"]["original"]["complete"] == 4
    assert arms["fourth"]["lost"] == [[3121, "original"], [3121, "misleading"]]
    assert arms["fourth"]["issue"]["count"] == 8 and "pr" not in arms["fourth"]
    assert not arms["fourth"]["advance"]
