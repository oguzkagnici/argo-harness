"""Warm desktop session list. Diagnostic substitutions only, no production cache."""
import json
import platform
import statistics
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from argo import server
from argo.config import ArgoConfig


def run(root, size, rounds=21):
    if hasattr(server, "session_paths"):
        raise RuntimeError("Historical substitutions require Argo 0112181. Use benchmarks.sidebar_replay here.")
    sessions = root / "sessions"
    sessions.mkdir(parents=True)
    cfg = ArgoConfig(workspace=root, data_dir=root / "data", session_dir=sessions)
    start = json.dumps({"type": "run_start", "task": "Review changes"})
    tool = json.dumps({"type": "tool", "name": "read_file", "result": "x" * 512})
    end = json.dumps({"type": "run_end", "stop_reason": "completed"})
    data = "\n".join([start] + [tool] * size + [end, ""])
    for i in range(30):
        (sessions / f"s{i}.jsonl").write_text(data)
    with TestClient(server.create_app(cfg, require_key="fixture"), client=("127.0.0.1", 1),
                    headers={"Authorization": "Bearer fixture"}) as client:
        def read():
            reply = client.get("/v1/sessions?monitor=true")
            reply.raise_for_status()
            return reply.content

        expected = read()
        rows = json.loads(expected)["data"]
        assert len(rows) == 30 and all(r["tool_calls"] == size for r in rows)
        listing = server.list_sessions(cfg)
        events = {p: server.load_events(p) for p in sessions.glob("*.jsonl")}
        samples = {"current": [], "fixed_listing": [], "fixed_listing_and_events": []}
        for i in range(rounds):
            modes = list(samples)
            for mode in modes[i % 3:] + modes[:i % 3]:
                with ExitStack() as stack:
                    if mode != "current":
                        stack.enter_context(patch.object(server, "list_sessions", lambda cfg, limit: listing))
                    if mode == "fixed_listing_and_events":
                        stack.enter_context(patch.object(server, "load_events", events.__getitem__))
                    before = time.perf_counter_ns()
                    actual = read()
                    samples[mode].append((time.perf_counter_ns() - before) / 1e6)
                    assert actual == expected
    return {"tools_per_session": size, "total_bytes": 30 * len(data.encode()), "rounds": rounds,
            "ms": {k: {"median": round(statistics.median(v), 2),
                       "p95": round(statistics.quantiles(v, n=100, method="inclusive")[94], 2)}
                   for k, v in samples.items()}}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        print(json.dumps({"python": platform.python_version(), "arch": platform.machine(),
                          "cases": [run(Path(root) / str(n), n) for n in (10, 1000)]}, indent=2))
