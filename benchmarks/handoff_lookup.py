"""Offline evidence recovery across a synthetic long supervisor session."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from argo.config import ArgoConfig
from argo.core.history import search_history
from argo.core.session import Session
from argo.core.tokens import estimate_tokens


def run():
    with TemporaryDirectory() as root:
        cfg = ArgoConfig(workspace=Path(root), session_dir=Path(root))
        s = Session.create(cfg)
        filler = "No further changes to deployment or configuration. " * 80
        queries = {}
        for i in range(400):
            if i % 50 == 0:
                key, value = f"worker-{i}-setting", f"limit={9317+i}"
                queries[key] = value
                s.record("message", role="user", content=f"Keep {key} at {value}.")
            s.record("message", role="assistant", content=filler)
        s.record("context_reset")
        restored = Session.load(cfg, s.id)
        started = perf_counter()
        rows = ["\n".join(search_history(restored, cfg, key)) for key in queries]
        elapsed = perf_counter() - started
        result = {"estimated_filler_tokens": 400 * estimate_tokens(filler),
                  "found": sum(v in row for v, row in zip(queries.values(), rows)),
                  "queries": len(queries), "largest_result_chars": max(map(len, rows)),
                  "mean_ms": round(1000 * elapsed / len(rows), 2)}
        assert result["found"] == len(queries) and result["largest_result_chars"] < 3400
        return result


if __name__ == "__main__":
    print(json.dumps(run()))
