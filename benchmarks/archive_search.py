"""Compare scan and contentless trigram search on a local, changing archive."""
import json
import os
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter
from unittest.mock import patch

from argo.recall import ArchiveSearch, search_history


def record(text):
    return json.dumps({"type": "tool", "result": text}) + "\n"


def timed(call):
    start = perf_counter()
    result = call()
    return result, round(1000 * (perf_counter() - start), 2)


def run(root):
    index = ArchiveSearch()
    for i in range(201):
        path = root / f"task-{i}.jsonl"
        path.write_text(record("review " * 750) * 8 + (record("signal") if not i else ""))
        os.utime(path, (i+1, i+1))
    default = search_history(root, "signal")
    assert not default["items"] and default["partial"]
    expected, scan = timed(lambda: search_history(root, "signal", files=500))
    assert expected["items"][0]["id"] == "task-0"
    warm = []
    for i in range(6):
        result, elapsed = timed(lambda: index.search(root, "signal"))
        assert result.pop("engine") == "fts5" and result == expected
        if not i:
            cold = elapsed
        else:
            warm.append(elapsed)
    size = (index.db.execute("pragma page_count").fetchone()[0] *
            index.db.execute("pragma page_size").fetchone()[0])
    with path.open("a") as stream:
        stream.write(record("appended phrase"))
    changed, append = timed(lambda: index.search(root, "appended phrase"))
    assert changed["items"] == search_history(root, "appended phrase", files=500)["items"]
    return dict(protocol="4d3f08d", scan_ms=scan, cold_ms=cold, warm_ms=warm, median_ms=median(warm),
                append_ms=append, database_bytes=size)


def changes(root):
    archive = ArchiveSearch()
    path = root / "task.jsonl"
    path.write_text(record('Straße "ok" build-42 OR *') + record("old-needle"))
    def lookup(query):
        result = archive.search(root, query)
        assert result["items"] == search_history(root, query)["items"]
        return result["items"]
    for term in ['STRASSE', '"ok"', "42", "OR *", "build-42", "old-needle"]:
        assert lookup(term)
    stamp = path.stat().st_mtime_ns
    path.write_text(path.read_text().replace("old-needle", "new-needle"))
    os.utime(path, ns=(stamp, stamp))
    assert not lookup("old-needle") and lookup("new-needle")
    with patch.dict(os.environ, {"TEST_ARCHIVE_TOKEN": "new-needle"}):
        assert not lookup("new-needle")
    other = root / "other"
    other.mkdir()
    (other / path.name).write_text(record("different"))
    assert not archive.search(other, "new-needle")["items"]
    assert lookup("new-needle")
    path.unlink()
    assert not lookup("new-needle")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        changes(Path(temp))
        print(json.dumps(run(Path(temp)), indent=2))
