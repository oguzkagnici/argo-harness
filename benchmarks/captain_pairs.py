"""Paired live Captain screen with one controlled model call per queue node."""
import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import random
import statistics
import tempfile
import time
from unittest.mock import patch

from argo.captain import Captain
from .continuity_eval import PRIMARY, LLMClient, LLMError, Message, choice, config, managed_turn

OBJECTIVE = ("Exactly three tasks. Use the literal task names 'Check A', 'Check B', 'Sum'. "
             "The first two independently report latest failing test counts from their own log. "
             "Sum depends on both and adds the two counts. Keep these exact names in this order.")
TASKS = ["Check A", "Check B", "Sum"]


def fixtures():
    rng = random.Random(361)
    for _ in range(4):
        a, b, x, y = rng.sample(range(1, 99), 4)
        yield [f"Earlier failures {x}, latest failures {a}.",
               f"Earlier failures {y}, latest failures {b}.", ""], [str(a), str(b), str(a+b)]


async def propose(cfg):
    meter = dict(tokens=0)
    start = time.monotonic()

    class Metered(LLMClient):
        async def chat(self, *args, **kwargs):
            response = await super().chat(*args, **kwargs)
            meter["tokens"] = response.usage.as_dict()["total"]
            return response

    captain = Captain(cfg, "planner")
    try:
        with patch("argo.captain.LLMClient", Metered):
            async with asyncio.timeout(90):
                plan = await captain.propose(OBJECTIVE, 1, 768)
        meter.update(tasks=plan["tasks"], after=plan["after"])
        meter["valid"] = (plan["tasks"] == TASKS and plan["after"] in
                          ([[], [], [1, 2]], [[], [], [2, 1]]) and meter["tokens"] > 0)
    except (TimeoutError, ValueError, LLMError) as exc:
        meter.update(valid=False, error=type(exc).__name__)
    finally:
        captain.queue.db.close()
    return dict(meter, ms=round(1000 * (time.monotonic() - start)))


async def execute(cfg, planner, logs, expected, jobs):
    batch = Captain(cfg, f"workers-{jobs}")
    calls = {}
    start = time.monotonic()

    async def complete(row):
        task = row["goal"].splitlines()[0]
        prompt = row["goal"] + "\n" + logs[TASKS.index(task)]
        messages = [Message("system", "Check reports latest failure count. Sum adds the two prior results. "
                            "Output only a decimal integer."), Message("user", prompt)]
        try:
            async with asyncio.timeout(90), LLMClient(cfg) as client:
                reply = await client.chat(messages, role="coordinator", temperature=0, max_tokens=768)
            answer = (reply.message.content or "").strip()[:100]
            calls[task] = dict(answer=answer, tokens=reply.usage.as_dict()["total"], stop=reply.finish_reason)
        except (TimeoutError, LLMError) as exc:
            calls[task] = dict(answer="", tokens=0, stop=type(exc).__name__)
        call = calls[task]
        status = "done" if call["stop"] == "stop" and call["tokens"] and call["answer"] else "failed"
        if not batch.queue.finish(row["id"], result=call["answer"], worker_id=row["worker_id"], status=status):
            raise RuntimeError("Lost lease")

    batch.daemon._execute = complete
    try:
        nodes = [dict(task=t, after=d) for t, d in zip(planner["tasks"], planner["after"], strict=True)]
        report = await batch.run(batch.graph(nodes, jobs, 768))
    finally:
        batch.queue.db.close()
    ms = planner["ms"] + round(1000 * (time.monotonic() - start))
    tokens = planner["tokens"] + sum(c["tokens"] for c in calls.values())
    valid = len(calls) == 3 and all(r["status"] == "done" for r in report) and tokens <= 4096
    return dict(jobs=jobs, calls=calls, ms=ms, tokens=tokens, valid=valid,
                correct=valid and [calls[t]["answer"] for t in TASKS] == expected)


def score(rows):
    pairs = [sorted(r["arms"], key=lambda a: a["jobs"]) for r in rows if len(r["arms"]) == 2]
    if not pairs:
        return dict(passes=False, incomplete=True, pairs=0)
    gain = statistics.median(1 - b["ms"] / a["ms"] for a, b in pairs)
    tokens = [sum(a["tokens"] for a in group) for group in zip(*pairs)]
    correct = [sum(a["correct"] for a in group) for group in zip(*pairs)]
    passed = (len(pairs) == 4 and all(a["valid"] for pair in pairs for a in pair) and gain >= .15
              and tokens[1] <= 1.1 * tokens[0] and all(not a["correct"] or b["correct"] for a, b in pairs))
    return dict(tokens=tokens, correct=correct, median_reduction=gain, passes=passed,
                pairs=len(pairs), incomplete=len(pairs) != 4)


async def run(path):
    path.touch(exist_ok=False)
    rows = []

    def save():
        path.write_text(json.dumps(dict(protocol="eb6447e", model=PRIMARY, rows=rows, scores=score(rows)),
                                   indent=2) + "\n")

    for i, (logs, expected) in enumerate(fixtures()):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = replace(managed_turn(config(root), choice(PRIMARY), {}), workspace=root, session_dir=root)
            planner = await propose(cfg)
            rows.append(dict(logs=logs, expected=expected, planner=planner, arms=[]))
            save()
            if planner["valid"]:
                for jobs in ((1, 2) if i % 2 == 0 else (2, 1)):
                    arm = await execute(cfg, planner, logs, expected, jobs)
                    rows[-1]["arms"].append(arm)
                    save()
    print(score(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("output", type=Path)
    asyncio.run(run(parser.parse_args().output))
