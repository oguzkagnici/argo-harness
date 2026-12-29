"""Matched live synthesis pilot. See strategy_protocol.md."""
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
from argo.llm.client import LLMClient, LLMError
from benchmarks.live_routes import D, ENDPOINT, price

ARMS = ["single", "parallel", "supervised"]
CASES = [
    (["A r2=17 r1=22", "B r1=9 r3=31"], [17, 31]),
    (["A r9=45 r11=0 r10=7", "B r12=13 r8=98"], [0, 13]),
    (["A r7=14 r8=81 (void) r6=2", "B r2=1 r1=12 r4=90 (void)"], [14, 1]),
]
RULE = "For each log use the count at the highest numeric revision excluding void revisions. "
FORMAT = "Return only a JSON array of integers [A,B,A+B].\n"


class OneShot(LLMClient):
    async def _post(self, path, payload, **kwargs):
        return await super()._post(path, payload, retries=1, **kwargs)


async def audit(client, arm, logs, counts):
    start = time.monotonic()
    limit = dict(single=900, parallel=450, supervised=300)[arm]
    calls = {}

    async def ask(name, prompt):
        row = calls[name] = {}
        try:
            async with asyncio.timeout(90):
                r = await client.chat([Message("user", RULE + prompt)], temperature=0, max_tokens=limit)
            row.update(prompt=r.usage.prompt_tokens, completion=r.usage.completion_tokens, stop=r.finish_reason)
            if row["stop"] == "stop" and row["prompt"] and row["completion"]:
                return json.loads(r.message.content or "")
        except (TimeoutError, LLMError, ValueError) as exc:
            row["error"] = type(exc).__name__
        return None

    prompt = FORMAT + "\n".join(logs)
    if arm == "single":
        result = await ask("single", prompt)
    else:
        values = await asyncio.gather(*(ask(k, "Return only one integer.\n" + log)
                                        for k, log in zip("AB", logs)))
        result = None
        if all(type(v) is int for v in values):
            result = values + [sum(values)]
            if arm == "supervised":
                result = await ask("review", prompt + f"\nCheck proposed counts {values} and correct any errors.")
    p, c = (sum(r.get(k, 0) for r in calls.values()) for k in ("prompt", "completion"))
    cost = price(D, p, c)
    valid = (isinstance(result, list) and len(result) == 3 and all(type(v) is int for v in result)
             and p + c <= 3000 and c <= 900 and cost <= .008)
    return dict(arm=arm, calls=calls, ms=round(1000*(time.monotonic()-start)), tokens=p+c,
                estimated_cr=cost, valid=valid, answer=result if valid else None,
                correct=valid and result == counts + [sum(counts)])


async def run(path):
    rows = []
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"])
        base = ArgoConfig(data_dir=Path(root), providers={"evren": provider})
        base.models.reasoning_effort = "none"
        cfg = managed_turn(base, dict(name="custom:evren", model=D), {})
        async with OneShot(cfg) as client:
            for i, (logs, counts) in enumerate(CASES):
                for arm in ARMS[i:] + ARMS[:i]:
                    if rows:
                        await asyncio.sleep(6)
                    row = await audit(client, arm, logs, counts)
                    rows.append(dict(case=i, **row))
                    out.seek(0)
                    json.dump(dict(protocol="929e151", model=D, rows=rows), out, indent=2)
                    out.write("\n")
                    out.truncate()
                    out.flush()
                    print(i, arm, row["correct"], row["tokens"], flush=True)
                    if any("prompt" not in r for r in row["calls"].values()):
                        return


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=Path, required=True)
    asyncio.run(run(parser.parse_args().live))
