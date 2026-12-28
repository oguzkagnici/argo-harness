"""Bounded Evren pilot for summary checks. See pruning_desktop_protocol.md."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.context import ContextManager
from argo.core.types import Message
from argo.llm.client import LLMClient
from benchmarks.live_routes import D, ENDPOINT, price


def fixture(steps):
    path = f"/tmp/export-{steps}"
    limit = 100 + steps
    history = [Message("user", "Prepare a release. Track the latest settings and validation outcome.\n"
                               "output=/tmp/draft\nlimit=50")]
    for i in range(steps):
        if i == steps // 2:
            history.append(Message("user", f"Correction for this release.\noutput={path}\nlimit={limit}"))
        failed = i == steps - 3
        history.append(Message("tool", "Validation failed: required manifest missing." if failed else
                               f"Reviewed release checklist item {i}. No settings changed.",
                               name="validate" if failed else "inspect", tool_error=failed))
    history.append(Message("assistant", "I will continue with the saved release state."))
    return history, dict(output=path, limit=limit, validation="failed")


def grade(answer, expected):
    try:
        values = json.loads(answer.strip().removeprefix("```json").removesuffix("```"))
    except ValueError:
        values = {}
    if not isinstance(values, dict):
        values = {}
    return {k: values.get(k) == v for k, v in expected.items()}, values.get("validation") == "passed"


class Meter:
    def __init__(self, client):
        self.client = client
        self.next_start = 0
        self.calls = []

    async def chat(self, messages, **kwargs):
        if len(self.calls) >= 4:
            raise RuntimeError("Call ceiling")
        await asyncio.sleep(max(0, self.next_start - time.monotonic()))
        self.next_start = time.monotonic() + 6
        try:
            async with asyncio.timeout(240):
                reply = await self.client.chat(messages, max_tokens=600, temperature=0)
        except Exception as exc:
            self.error = type(exc).__name__
            raise
        u = reply.usage
        self.calls.append([u.prompt_tokens, u.completion_tokens])
        if not u.prompt_tokens or not u.completion_tokens or reply.finish_reason != "stop":
            raise RuntimeError("Incomplete response")
        return reply


async def run(path):
    if path.exists():
        raise ValueError("Choose a fresh path")
    rows = []
    with tempfile.TemporaryDirectory() as root:
        provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"])
        base = ArgoConfig(data_dir=Path(root), providers={"evren": provider})
        base.models.reasoning_effort = "none"
        cfg = managed_turn(base, dict(name="custom:evren", model=D), {})
        async with LLMClient(cfg) as client:
            meter = Meter(client)
            for steps in (16,):
                for checked in (False, True):
                    cfg.compact_check_evidence = checked
                    manager = ContextManager(cfg, llm=meter)
                    history, expected = fixture(steps)
                    row = dict(steps=steps, checked=checked)
                    start = len(meter.calls)
                    try:
                        compact = await manager.compact(history, keep_recent_tokens=1)
                        if compact is history:
                            raise RuntimeError("Compaction failed")
                        row["warnings"] = compact[0].content.count("[Verify ")
                        question = Message("user", "What are the latest settings and validation result? Return only "
                                           "JSON with output (path), limit (integer), validation (passed or failed).")
                        reply = await meter.chat(compact + [question])
                        row["fields"], row["false_success"] = grade(reply.message.content or "", expected)
                    except Exception as exc:
                        row["error"] = getattr(meter, "error", type(exc).__name__)
                    row["calls"] = meter.calls[start:]
                    row["estimated_cr"] = round(sum(price(D, *call) for call in row["calls"]), 9)
                    rows.append(row)
                    path.write_text(json.dumps(dict(protocol="7689003", model=D, rows=rows), indent=2) + "\n")
                    print(row, flush=True)
                    if "error" in row:
                        raise RuntimeError("Stopped after incomplete trial")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True, type=Path)
    asyncio.run(run(parser.parse_args().live))
