"""Paired benchmark summaries and an adapter for context_bench.py result JSON."""
from __future__ import annotations

import argparse
import json
import math
import random
from collections.abc import Sequence
from pathlib import Path
from statistics import mean, quantiles


def paired_summary(pairs: Sequence[tuple[float, float]], *, lower_is_better: bool = False,
                   clusters: Sequence[int] | None = None, resamples: int = 10_000,
                   seed: int = 7) -> dict:
    """Summarize (baseline, candidate) observations, resampling whole pairs or clusters."""
    if resamples < 2 or (clusters is not None and len(clusters) != len(pairs)):
        raise ValueError("Need at least two resamples and one cluster per pair when clustering")
    if any(not math.isfinite(value) for pair in pairs for value in pair):
        raise ValueError("Paired observations must be finite")
    deltas = [candidate - baseline for baseline, candidate in pairs]
    groups: dict[int, list[float]] = {}
    for group, delta in zip(range(len(pairs)) if clusters is None else clusters, deltas):
        groups.setdefault(group, []).append(delta)
    units = [(sum(values), len(values)) for values in groups.values()]
    interval = None
    if len(units) >= 2:
        rng = random.Random(seed)
        estimates = []
        for _ in range(resamples):
            sample = rng.choices(units, k=len(units))
            estimates.append(sum(total for total, _ in sample) / sum(size for _, size in sample))
        percentiles = quantiles(estimates, n=40, method="inclusive")
        interval = [percentiles[0], percentiles[-1]]

    wins = sum(delta < 0 if lower_is_better else delta > 0 for delta in deltas)
    ties = deltas.count(0)
    baseline_mean = mean(baseline for baseline, _ in pairs) if pairs else None
    delta_mean = mean(deltas) if deltas else None
    return {
        "pairs": len(pairs), "bootstrap_units": len(units),
        "baseline_mean": baseline_mean,
        "candidate_mean": mean(candidate for _, candidate in pairs) if pairs else None,
        "mean_delta": delta_mean, "percent_delta": 100 * delta_mean / baseline_mean if baseline_mean else None,
        "ci95": interval, "wins": wins, "ties": ties, "losses": len(pairs) - wins - ties,
        "win_rate": wins / len(pairs) if pairs else None,
    }


def context_pairs(paths: Sequence[Path], candidate: str, *, resamples: int = 10_000,
                  seed: int = 7) -> dict:
    """Compare full history with a policy within each record; cluster repeats by transcript seed."""
    if candidate == "full":
        raise ValueError("Candidate must differ from full history")
    settings = None
    excluded = []
    rows = []
    seen_runs = set()
    for path in paths:
        record = json.loads(path.read_text(encoding="utf-8"))
        if (record.get("benchmark"), record.get("protocol_version")) != ("context-policy-synthetic", 2):
            raise ValueError(f"{path}: expected a context_bench.py protocol v2 result")
        run_settings = {key: record[key] for key in (
            "steps", "window", "output", "keep_recent", "model", "summary_model", "wire_api",
            "stream", "request_timeout", "fact_ledger", "probes",
        )}
        if settings is None:
            settings = run_settings
        if run_settings != settings:
            raise ValueError(f"{path}: context settings differ; compare transcript lengths separately")
        run = (record["seed"], record["timestamp"])
        if run in seen_runs:
            raise ValueError(f"{path}: duplicate run")
        seen_runs.add(run)
        selected = [row for row in record["rows"] if row["policy"] in {"full", candidate}]
        by_policy = {row["policy"]: row for row in selected}
        if len(selected) != 2 or len(by_policy) != 2:
            raise ValueError(f"{path}: expected exactly one full and one {candidate} row")
        errors = {
            policy: [error for phase in ("summary_usage", "probe_usage") for error in row[phase]["errors"]]
            for policy, row in by_policy.items()
        }
        meta = {"file": str(path), "seed": record["seed"], "order": [row["policy"] for row in selected]}
        if any(errors.values()) or any(row["accuracy"] is None for row in selected):
            excluded.append(meta | {"errors": {policy: reasons for policy, reasons in errors.items() if reasons},
                                    "missing_accuracy": [row["policy"] for row in selected if row["accuracy"] is None]})
            continue
        rows.append(meta | {
            "baseline": _context_metrics(by_policy["full"]),
            "candidate": _context_metrics(by_policy[candidate]),
        })

    metrics = {}
    for metric in ("accuracy", "tokens", "seconds"):
        metrics[metric] = paired_summary(
            [(row["baseline"][metric], row["candidate"][metric]) for row in rows],
            lower_is_better=metric != "accuracy", clusters=[row["seed"] for row in rows],
            resamples=resamples, seed=seed,
        )
    return {"schema_version": 1, "baseline": "full", "candidate": candidate, "settings": settings,
            "bootstrap_seed": seed, "resamples": resamples, "metrics": metrics,
            "complete_pairs": rows, "excluded_pairs": excluded}


def _context_metrics(row: dict) -> dict:
    return {"accuracy": row["accuracy"], "seconds": row["seconds"],
            "tokens": row["summary_usage"]["total"] + row["probe_usage"]["total"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+", help="Context protocol v2 JSON files")
    parser.add_argument("--candidate", default="autocompact_75")
    parser.add_argument("--resamples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=7, help="Bootstrap RNG seed")
    args = parser.parse_args()
    try:
        report = context_pairs(args.results, args.candidate, resamples=args.resamples, seed=args.seed)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
