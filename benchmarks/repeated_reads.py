"""Measure duplicate read retention with actual file results and cold token estimates."""
import json
from pathlib import Path
import tempfile

from argo.config import ArgoConfig
from argo.core.context import ContextManager
from argo.core.types import Message, ToolCall
from argo.tools.base import ToolContext
from argo.tools.files import _read_file


def history(root, steps):
    cfg = ArgoConfig(workspace=root, spool_dir=root / "spool")
    ctx = ToolContext(cfg=cfg)
    messages = []
    for i in range(steps):
        path = "report.txt" if i % 4 else f"other-{i}.txt"
        target = root / path
        target.write_text((f"release {i // 8} line item\n" * 24))
        args = {"path": path, "offset": 1 if i == 2 else 0}
        call = ToolCall(f"r{i}", "read_file", json.dumps(args))
        result = _read_file(ctx, **args)
        messages.extend([Message("assistant", tool_calls=[call]),
                         Message("tool", result.content, tool_call_id=call.id, name=call.name, tool_error=False)])
    return cfg, messages


def trial(root, steps, enabled):
    cfg, messages = history(root, steps)
    if hasattr(cfg, "compact_repeated_reads"):
        cfg.compact_repeated_reads = enabled
    manager = ContextManager(cfg)
    original = [m.content for m in messages]
    pairs = [(m.role, m.tool_call_id, m.tool_calls) for m in messages]
    removed = manager.microcompact(messages)
    kept = [m.content for m in messages]
    assert original[-8:] == kept[-8:]
    assert pairs == [(m.role, m.tool_call_id, m.tool_calls) for m in messages]
    assert all(text in kept[i:] for i, text in enumerate(original))
    assert not manager.microcompact(messages)
    return dict(replaced=removed, tokens=manager.tokens(messages))


def run():
    with tempfile.TemporaryDirectory() as temp:
        return {str(n): {name: trial(Path(temp), n, flag)
                         for name, flag in (("age", False), ("repeated", True))}
                for n in (16, 24, 32)}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
