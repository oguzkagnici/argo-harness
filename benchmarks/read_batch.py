"""Offline programmatic lookup experiment. No script interpreter or new agent tools."""
import asyncio
import json
import tempfile
import time
from pathlib import Path

from argo.config import ArgoConfig
from argo.core.tokens import estimate_tokens
from argo.tools import files
from argo.tools.base import ToolContext, ToolRegistry


async def lookup(registry, paths, *, batch):
    """Compare returning all tool output with a local projection of the same reads."""
    if not 1 <= len(paths) <= 4:
        raise ValueError("Expected one to four reads")
    results = []
    for path in paths:
        result = await registry.execute("read_file", {"path": path})
        if result.is_error:
            raise PermissionError("Lookup failed")
        results.append(result.content)
    amounts = [int(line.split("amount=")[1]) for text in results
               for line in text.splitlines() if "  amount=" in line]
    if len(amounts) != len(paths):
        raise ValueError("Bad fixture")
    return sum(amounts), json.dumps(amounts) if batch else "\n".join(results)


async def run():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = ArgoConfig(workspace=root)
        cfg.policy.read_outside_workspace = "deny"
        paths = ["one", "two", "three", "four"]
        for n, path in enumerate(paths, 1):
            (root / path).write_text(f"amount={n}\n" + "irrelevant fixture text\n" * 100)
        ctx = ToolContext(cfg)
        registry = ToolRegistry(ctx, allow={"read_file"})
        files.register(registry)
        rows = []
        for batch in (False, True):
            ctx.events.history.clear()
            start = time.monotonic()
            answer, output = await lookup(registry, paths, batch=batch)
            elapsed = round((time.monotonic() - start) * 1000, 3)
            assert answer == 10
            assert [e.type for e in ctx.events.history] == ["tool_start", "tool_end"] * 4
            rows.append(dict(projection=batch, answer=answer, reads=4, milliseconds=elapsed,
                             estimated_result_tokens=estimate_tokens(output)))
        assert rows[1]["estimated_result_tokens"] < rows[0]["estimated_result_tokens"]
        assert (await registry.execute("write_file", {"path": "new", "content": "x"})).is_error
        assert not (root / "new").exists()
        assert "refusing to read" in (await registry.execute("read_file", {"path": "../outside"})).content
        return rows


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
