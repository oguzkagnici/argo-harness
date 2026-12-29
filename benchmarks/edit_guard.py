"""Offline identical edit replay against the file tool."""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import Mock

from argo.config import ArgoConfig
from argo.tools.base import ToolContext
from argo.tools.files import _edit_file


def replay(root):
    events = Mock()
    ctx = ToolContext(ArgoConfig(workspace=root), events=events)
    path = root / "example.txt"
    results = {}
    for key, raw in (("lf", b"value\n"), ("crlf", b"value\r\n"), ("all", b"value value\n")):
        path.write_bytes(raw)
        os.utime(path, (100, 100))
        before = path.stat().st_mtime_ns
        events.reset_mock()
        reply = _edit_file(ctx, path.name, "value", "value", replace_all=key == "all")
        results[key] = dict(unchanged_bytes=path.read_bytes() == raw, unchanged_time=path.stat().st_mtime_ns == before,
                            events=events.emit.call_count, rejected=reply.is_error)
    path.write_bytes(b"first\n")
    events.reset_mock()
    for old, new in (("first", "second"), ("second", "first")):
        assert not _edit_file(ctx, path.name, old, new).is_error
        assert path.read_text() == new + "\n"
    results["real_writes"] = events.emit.call_count
    return results


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(replay(Path(tmp)), indent=2))
