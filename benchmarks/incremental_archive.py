"""Time localized updates and check each query against a full scan."""
import json
import os
from pathlib import Path
from statistics import median
import tempfile

from argo.recall import ArchiveSearch, search_history
from benchmarks.archive_search import changes, record, run, timed


def mixed(root):
    index = ArchiveSearch()
    paths = [root / f"session-{i}.jsonl" for i in range(96)]
    for i, path in enumerate(paths):
        events = [dict(type="message", role="user", content=f"Release {i} · Straße"),
                  dict(type="message", role="assistant", content="Check build results. " * 55)]
        path.write_text("".join(json.dumps(e) + "\n" for e in events) +
                        record("".join(f"src/module-{i}/{j}.py: check {j * 3}\n" for j in range(550))))
        os.utime(path, (100+i, 100+i))

    def check(query):
        result, ms = timed(lambda: index.search(root, query))
        assert result.pop("engine") == "fts5"
        scan = search_history(root, query, files=500)
        assert result["items"] == scan["items"] and result["partial"] == scan["partial"]
        return ms

    cold = check("module-7/")
    times = []
    for i in range(5):
        with paths[i].open("a") as stream:
            stream.write(record(f"append-only-{i}"))
        os.utime(paths[i], (300+i, 300+i))
        times.append(check(f"append-only-{i}"))
        check("STRASSE")
    paths[4].unlink()
    check("append-only-4")
    paths[1].write_text(record("replacement"))
    check("append-only-1")
    check("replacement")
    return dict(cold_ms=cold, append_ms=times, median_ms=median(times))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name in ["changes", "mixed", "large"]:
            (root / name).mkdir()
        changes(root / "changes")
        print(json.dumps(dict(protocol="d6f128b", mixed=mixed(root / "mixed"),
                              large=run(root / "large")), indent=2))
