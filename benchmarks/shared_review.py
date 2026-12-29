"""Shared proposal pilot. See shared_review_protocol.md."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm.client import LLMError
from benchmarks.live_routes import D, ENDPOINT, price
from benchmarks.strategy import CASES, FORMAT, RULE, OneShot


async def ask(client, prompt, limit, *, model=D, timeout=90):
    start = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            reply = await client.chat([Message("user", prompt)], temperature=0, max_tokens=limit)
    except (TimeoutError, LLMError) as exc:
        return dict(error=type(exc).__name__), None
    p, c = reply.usage.prompt_tokens, reply.usage.completion_tokens
    row = dict(ms=round((time.monotonic()-start)*1000), prompt=p, completion=c,
               estimated_cr=price(model, p, c), stop=reply.finish_reason)
    if not p or not c:
        row["error"] = "missing usage"
    elif reply.finish_reason == "stop" and c <= limit:
        try:
            return row, json.loads(reply.message.content or "")
        except ValueError:
            row["invalid_json"] = True
    return row, None


async def reviews(client, save):
    for i, ((logs, expected), wrong) in enumerate(zip(CASES, [[22, 31], [7, 13], [2, 1]], strict=True)):
        for proposal in ([wrong, expected] if i % 2 else [expected, wrong]):
            prompt = RULE + FORMAT + "\n".join(logs) + f"\nCheck proposed counts {proposal} and correct any errors."
            call, result = await ask(client, prompt, 300)
            valid = isinstance(result, list) and len(result) == 3 and all(type(v) is int for v in result)
            save(dict(case=i, proposal=proposal, baseline=proposal == expected, call=call,
                      answer=result if valid else None, correct=valid and result == expected + [sum(expected)]))
            if "error" in call:
                return
            await asyncio.sleep(6)


async def run(path, experiment, *, protocol="b113ba9"):
    rows = []
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        def save(row):
            rows.append(row)
            out.seek(0)
            json.dump(dict(protocol=protocol, model=D, rows=rows), out, indent=2)
            out.write("\n")
            out.truncate()
            out.flush()
            print(row["case"], flush=True)

        provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"])
        base = ArgoConfig(data_dir=Path(root), providers={"evren": provider})
        base.models.reasoning_effort = "none"
        cfg = managed_turn(base, dict(name="custom:evren", model=D), {})
        async with OneShot(cfg) as client:
            await experiment(client, save)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=Path, required=True)
    asyncio.run(run(parser.parse_args().live, reviews))
