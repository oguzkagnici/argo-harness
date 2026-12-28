"""Counterfactual admission traces with parity against the deployed managed circuit."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from argo.llm import health
from argo.llm.capacity import CapacityExceeded
from argo.llm.client import LLMError

OUTAGES = {
    "healthy": [],
    "isolated": [(15, 16), (60, 61), (85, 86)],
    "short": [(20, 32)],
    "prolonged": [(20, 116)],
    "flapping": [(t, t + 8) for t in range(10, 130, 15)],
}
POLICIES = [(0, 0), (3, 30), (2, 10), (3, 10), (5, 30)]


def production(trace):
    state = {}
    actions = []
    for t, down in trace:
        with patch.object(health, "time", SimpleNamespace(time=lambda: 1000 + t)):
            try:
                with health.admission(state, 10):
                    if down:
                        raise LLMError("fixture", 503)
                    health.succeeded(state)
                    actions.append("success")
            except CapacityExceeded:
                actions.append("skip")
            except LLMError:
                actions.append("failure")
    return actions


def simulate(trace, threshold, duration):
    failures = until = 0
    actions = []
    for t, down in trace:
        if t < until:
            actions.append("skip")
        elif down:
            actions.append("failure")
            failures += 1
            if threshold and failures >= threshold:
                until = t + duration
        else:
            failures = 0
            actions.append("success")
    return actions


def trial(scenario, cadence):
    outages = OUTAGES[scenario]
    trace = [(t, any(start <= t < end for start, end in outages)) for t in range(0, 180, cadence)]
    deployed = production(trace)
    rows = []
    for threshold, duration in POLICIES:
        actions = simulate(trace, threshold, duration)
        if (threshold, duration) == (3, 30) and actions != deployed:
            raise AssertionError("Simulation differs from production")
        delays = [next(t - end for (t, _), a in zip(trace, actions) if t >= end and a == "success")
                  for _, end in outages]
        rows.append(dict(scenario=scenario, cadence=cadence, policy=f"{threshold}/{duration}",
                         failed=actions.count("failure"), succeeded=actions.count("success"),
                         skipped_healthy=sum(not down and a == "skip" for (_, down), a in zip(trace, actions)),
                         spared=sum(down and a == "skip" for (_, down), a in zip(trace, actions)),
                         delays=delays, max_delay=max(delays, default=0)))
    return rows


def run():
    rows = [row for s in OUTAGES for cadence in (1, 5) for row in trial(s, cadence)]
    scores = {}
    for threshold, duration in POLICIES:
        key = f"{threshold}/{duration}"
        selected = [r for r in rows if r["policy"] == key]
        scores[key] = {k: sum(r[k] for r in selected) for k in ("failed", "succeeded", "skipped_healthy", "spared")}
        scores[key]["max_delay"] = max(r["max_delay"] for r in selected)
    current = scores["3/30"]
    for row in scores.values():
        row["passes"] = (row["failed"] < current["failed"] and row["skipped_healthy"] <= current["skipped_healthy"]
                         and row["max_delay"] <= current["max_delay"])
    return dict(protocol="a952e73", outages=OUTAGES, scores=scores, records=rows)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
