from pathlib import Path

import pytest

from benchmarks.stats import context_pairs, paired_summary


def test_paired_summary_clusters_repeated_observations():
    pairs = [(10, 8), (10, 6), (10, 12), (10, 10)]
    report = paired_summary(pairs, lower_is_better=True, clusters=[7, 7, 8, 8], resamples=500)
    assert report["mean_delta"] == -1
    assert report["percent_delta"] == -10
    assert report["ci95"] == [-3, 1]
    assert report["bootstrap_units"] == 2
    assert (report["wins"], report["ties"], report["losses"], report["win_rate"]) == (2, 1, 1, 0.5)
    assert paired_summary(pairs[:2], clusters=[7, 7])["ci95"] is None


def test_context_report_reproduces_published_pair_and_excludes_timeout():
    results = Path(__file__).resolve().parents[1] / "benchmarks" / "results"
    clean = results / "context_20261202-184657.json"
    timeout = results / "context_20261202-185221.json"
    report = context_pairs([clean, timeout], "autocompact_75")
    accuracy = report["metrics"]["accuracy"]
    tokens = report["metrics"]["tokens"]
    assert accuracy["ties"] == 1
    assert tokens["baseline_mean"] == 9604 and tokens["candidate_mean"] == 8642
    assert tokens["percent_delta"] == pytest.approx(-10.0167, abs=0.0001)
    assert tokens["ci95"] is None
    assert report["excluded_pairs"][0]["order"] == ["autocompact_75", "full"]
    assert report["excluded_pairs"][0]["errors"] == {"autocompact_75": ["timeout", "timeout"]}
    with pytest.raises(ValueError, match="duplicate run"):
        context_pairs([clean, clean], "autocompact_75")
