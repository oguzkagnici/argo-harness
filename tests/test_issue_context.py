import hashlib
import json

import pytest

from benchmarks import issue_context as ic


def test_extract_only_opening_and_first_fence():
    body = "intro https://example.com/x\n```python\nassert False\n```\nsolution\n```diff\npatch\n```"
    assert ic.fields("bug", body) == ("bug", "intro", "assert False")
    assert ic.fields("bug", "```\ntrace\n```") == ("bug", "", "trace")
    assert ic.fields("bug", "hello\n```py\nunfinished") == ("bug", "hello", "")
    long = "ü" * 601
    assert ic.fields("bug", long + "```\n" + long + "\n```") == ("bug", long[:600], long[:600])


def test_cache_rejects_changed_issue_or_pr(tmp_path):
    file = tmp_path / "flask-1.json"
    issue = dict(number=1, title="title", body="a\r\nb", pull=False)
    case = dict(project="flask", issue=1, sha256=hashlib.sha256(b"title\na\nb").hexdigest())
    file.write_text(json.dumps(issue))
    assert ic.load_issue(case, tmp_path) == ("title", "a\nb")
    for change in (dict(number=2), dict(pull=True), dict(body="changed")):
        file.write_text(json.dumps(issue | change))
        with pytest.raises(ValueError):
            ic.load_issue(case, tmp_path)


def test_inert_queries_and_rank_depth():
    index = ic.Index({"mod": "def alpha(): raise RuntimeError\ndef beta(): pass"})
    parts = ("alpha", "", "beta")
    scores = ic.compare(index, parts)
    assert scores["title"] == scores["prose"]
    assert scores["block"] == scores["both"]
    assert list(scores["fusion"]["sources"]) == ["mod.alpha", "mod.beta"]
    depth = ic.rank_depth(index, parts, ["mod.beta"], scores)
    assert depth["title"]["mod.beta"] is None and depth["both"]["mod.beta"] <= 2
    scores["both"]["sources"] = {}
    with pytest.raises(ValueError, match="Top four"):
        ic.rank_depth(index, parts, ["mod.beta"], scores)


def test_primary_replay_and_budgets():
    report = json.loads(ic.PRIMARY.read_text())
    score = ic.summarize(report)
    assert not score["advance"]
    arms = score["arms"]
    assert arms["block"]["complete"] == 4 and not arms["block"]["losses"]
    assert arms["both"]["complete"] == 3 and arms["both"]["losses"][0][0] == 3127
    report["rows"][0]["arms"]["title"]["sources"] = dict.fromkeys("abcde", 1)
    with pytest.raises(ValueError, match="budget"):
        ic.summarize(report)
    report["rows"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        ic.summarize(report)


def test_depth_validates_labels_and_top_four():
    report = json.loads(ic.PRIMARY.with_name("issue_depth_20261230.json").read_text())
    depth = ic.depth_summary(report)
    original = ic.summarize(json.loads(ic.PRIMARY.read_text()))
    for arm, stats in depth.items():
        assert stats["at_4"] == original["arms"][arm]["complete"]
        assert stats["at_4"] <= stats["at_10"] <= stats["at_20"] <= len(ic.CASES) - stats["unmatched"]
    report["rows"][0]["arms"]["title"] = {"unknown": 1}
    with pytest.raises(ValueError, match="Malformed"):
        ic.depth_summary(report)
