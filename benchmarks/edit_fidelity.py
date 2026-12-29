"""Offline byte and conflict comparison on the registered file handlers."""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import Mock

from argo.config import ArgoConfig
from argo.tools.base import ToolContext
from argo.tools.files import _edit_file, _read_file


def replay(root):
    path = root / "sample"
    cases = [
        ("lf", b"a\nb", "a", "x\ny", b"x\ny\nb", False),
        ("crlf", b"a\r\nb\r\n", "a\nb", "x\ny", b"x\r\ny\r\n", False),
        ("mixed", b"a\r\nb\nc\r\n", "b", "B", b"a\r\nB\nc\r\n", False),
        ("insert", b"a\r\nb", "b", "y\nz", b"a\r\ny\r\nz", False),
        ("all", b"a\r\na\n", "a", "a\nb", b"a\r\nb\r\na\nb\n", True),
        ("overlap", b"aaa", "aa", "c", None, False),
        ("duplicate", b"abc abc", "abc", "z", None, False),
        ("invalid", b"\xffabc", "abc", "xyz", None, False),
        ("stale", b"a1", "a", "b", None, False),
    ]
    results = {}
    for name, raw, old, new, expected, replace_all in cases:
        ctx = ToolContext(ArgoConfig(workspace=root), events=Mock())
        path.write_bytes(raw)
        if name == "stale":
            os.utime(path, (100, 100))
            _read_file(ctx, path.name)
            raw = b"a2"
            path.write_bytes(raw)
        os.utime(path, (100, 100))
        mtime = path.stat().st_mtime_ns
        result = _edit_file(ctx, path.name, old, new, replace_all)
        if expected is None:
            results[name] = (result.is_error and path.read_bytes() == raw and
                             path.stat().st_mtime_ns == mtime and not ctx.events.emit.called)
        else:
            results[name] = (not result.is_error and path.read_bytes() == expected and ctx.events.emit.call_count == 1)
        if name == "stale":
            path.write_bytes(raw)
            _read_file(ctx, path.name)
            results["reread"] = not _edit_file(ctx, path.name, old, new).is_error and path.read_bytes() == b"b2"
    return results


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        print(json.dumps(replay(Path(root)), indent=2))
