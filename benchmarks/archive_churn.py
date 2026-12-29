"""Fixed-size session churn with a direct scan oracle. Run on Linux."""
import argparse
import json
from pathlib import Path
import resource
import sqlite3
import statistics
import tempfile

from benchmarks.archive_search import ArchiveSearch, record, search_history, timed


def run(root, cycles=100):
    index = ArchiveSearch()

    def size():
        return (index.db.execute("pragma page_count").fetchone()[0] *
                index.db.execute("pragma page_size").fetchone()[0])

    def replace(i):
        (root / f"task-{i % 32}.jsonl").write_text(record(
            f"revision-{i:05d} " + " ".join(f"file-{i:05d}-{j:04d}" for j in range(1000))))

    for i in range(32):
        replace(i)
    assert index.search(root, "revision-00000")["engine"] == "fts5"
    sizes = [size()]
    times = []
    for i in range(32, 32 + cycles):
        replace(i)
        query = f"revision-{i:05d}"
        result, elapsed = timed(lambda: index.search(root, query))
        assert result.pop("engine") == "fts5" and result == search_history(root, query)
        assert not index.search(root, f"revision-{i-32:05d}")["items"]
        times.append(elapsed)
        sizes.append(size())
    return dict(protocol="929e151", sqlite=sqlite3.sqlite_version, incremental=index.incremental,
                cycles=cycles, initial_bytes=sizes[0], peak_bytes=max(sizes), final_bytes=sizes[-1],
                median_ms=statistics.median(times), peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cycles", type=int, default=100)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(Path(directory), args.cycles), indent=2))
