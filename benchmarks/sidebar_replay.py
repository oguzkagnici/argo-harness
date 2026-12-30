"""Compare repeated and changing monitor requests on separate Argo revisions."""
import hashlib
import json
import os
import statistics
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.server import create_app


def run(root, size, rounds=21):
    sessions = root / "sessions"
    sessions.mkdir(parents=True)
    cfg = ArgoConfig(workspace=root, data_dir=root / "data", session_dir=sessions)
    start = json.dumps(dict(type="run_start", task="Review changes"))
    tool = json.dumps(dict(type="tool", name="read_file", result="x" * 512))
    files = [sessions / f"s{i}.jsonl" for i in range(30)]
    for i, path in enumerate(files):
        path.write_text(start + "\n" + (tool + "\n") * size)
        os.utime(path, (100 + i, 100 + i))
    times = {"unchanged": [], "append_one": []}
    digest = hashlib.sha256()
    with TestClient(create_app(cfg, require_key="fixture"), client=("127.0.0.1", 1),
                    headers={"Authorization": "Bearer fixture"}) as client:
        for i in range(rounds):
            for mode in times:
                if mode == "append_one":
                    with files[i].open("a") as out:
                        out.write(tool + "\n")
                    os.utime(files[i], (200 + i, 200 + i))
                before = time.perf_counter_ns()
                reply = client.get("/v1/sessions?monitor=true")
                elapsed = (time.perf_counter_ns() - before) / 1e6
                if not i and mode == "unchanged":
                    cold = elapsed
                else:
                    times[mode].append(elapsed)
                reply.raise_for_status()
                rows = reply.json()["data"]
                assert len(rows) == 30
                assert sum(r["tool_calls"] for r in rows) == 30 * size + i + (mode == "append_one")
                for row in rows:
                    row.pop("progress", None)  # compare fields shared with 0112181
                digest.update(json.dumps(rows, sort_keys=True).encode())
    return dict(size=size, rounds=rounds, digest=digest.hexdigest(), cold_ms=round(cold, 2),
                ms={key: dict(median=round(statistics.median(v), 2),
                              p95=round(statistics.quantiles(v, n=100, method="inclusive")[94], 2))
                    for key, v in times.items()})


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        print(json.dumps([run(Path(root) / str(n), n) for n in (10, 1000)], indent=2))
