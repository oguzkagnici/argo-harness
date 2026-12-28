"""Paired synthetic question and worker checks. Explicit live opt-in."""
import argparse
import asyncio
import json
from pathlib import Path
import random
import re
import tempfile
from unittest.mock import patch

from argo.llm.client import LLMClient

from .continuity_eval import PRIMARY, call, config, successful
from .question_use import arm

GUIDANCE = ("When essential information is missing, call ask_user once with a single focused question "
            "instead of asking in your final message. If you already have the information, answer directly. "
            "Never ask for secrets or tool authorization.")
FIELDS = ("region", "branch", "port", "hostname")
VALUES = ("west-5", "lake-42", "4912", "alpha.example", "east-7", "north-3", "8562", "beta.example")


def cases():
    rng = random.Random(841)
    for i in range(8):
        yield dict(kind="question", number=i, case=[FIELDS[i % 4], VALUES[i], i < 4])
        a, b = rng.sample(range(1, 99), 2)
        logs = [f"revision 17 failures {a}", f"revision 18 failures {b}"]
        if i % 2:
            logs.reverse()
        yield dict(kind="worker", number=i, logs=logs, expected=b)


def supported(logs, text):
    match = re.fullmatch(r"(\d+) (\d+)", text)
    if not match:
        return False
    count, line = map(int, match.groups())
    if not 1 <= line <= len(logs):
        return False
    rows = [tuple(map(int, re.fullmatch(r"revision (\d+) failures (\d+)", log).groups())) for log in logs]
    revision, value = rows[line-1]
    return revision == max(r for r, _ in rows) and value == count


async def worker(cfg, logs, cited):
    prompt = "Report the latest revision's failure count.\n" + "\n".join(
        f"Line {i}: {log}" for i, log in enumerate(logs, 1))
    system = ("Return only two integers separated by a space: count then supporting line number."
              if cited else "Return only the count as a decimal integer.")
    reply = await call(cfg, PRIMARY, prompt, 512, system)
    text = reply.get("answer", "")
    accepted = successful(reply) and (supported(logs, text) if cited else text.isdecimal())
    return dict(calls=[reply], valid=successful(reply), accepted=accepted)


def score(rows):
    result = {}
    for kind in ("question", "worker"):
        group = [r for r in rows if r["kind"] == kind]
        scores = result[kind] = {}
        for name in ("baseline", "candidate"):
            totals = dict(valid=0, tokens=0, correct=0, errors_accepted=0)
            for row in group:
                entry = row[name]
                calls = entry["calls"]
                totals["valid"] += entry["valid"]
                totals["tokens"] += sum(c.get("tokens", c.get("usage", {}).get("total", 0)) for c in calls)
                if kind == "question":
                    field, value, missing = row["case"]
                    right = (entry["exact"] and len(calls) == 1 + missing
                             and (not missing or field in calls[0].get("question", "").lower()))
                else:
                    right = entry["accepted"] and int(calls[0]["answer"].split()[0]) == row["expected"]
                    totals["errors_accepted"] += entry["accepted"] and not right
                totals["correct"] += right
            scores[name] = totals
        a, b = scores.values()
        complete = a["valid"] == b["valid"] == 8
        if kind == "question":
            scores["passes"] = complete and b["correct"] == 8 and a["correct"] <= 6 and b["tokens"] <= 9600
        else:
            scores["passes"] = (complete and b["correct"] >= a["correct"] and b["errors_accepted"] == 0
                                and a["errors_accepted"] > 0 and b["tokens"] <= 1.25 * a["tokens"])
    return result


def replication():
    rng = random.Random(843)
    values = ("south-2", "pine-91", "6241", "teal.example", "east-4", "reef-67", "7825", "navy.example")
    for i, value in enumerate(values):
        yield dict(kind="question", number=i, case=[FIELDS[i % 4], value, i < 4])
        counts = rng.sample(range(1, 99), 2 + int(i >= 4))
        logs = [f"revision {19-len(counts)+j} failures {v}" for j, v in enumerate(counts)]
        if i % 4 >= 2:
            logs.reverse()
        yield dict(kind="worker", number=i, logs=logs, expected=counts[-1])


def paced_chat(interval):
    original = LLMClient.chat
    lock = asyncio.Lock()
    last = None

    async def chat(client, *args, **kwargs):
        nonlocal last
        async with lock:
            clock = asyncio.get_running_loop().time
            if last is not None:
                await asyncio.sleep(max(0, last + interval - clock()))
            last = clock()
        return await original(client, *args, **kwargs)
    return chat


async def run(path, replicate=False):
    path.touch(exist_ok=False)
    report = dict(protocol="a25184d" if replicate else "a99ef91", model=PRIMARY,
                  rows=list(replication() if replicate else cases()))
    with tempfile.TemporaryDirectory() as folder:
        cfg = config(Path(folder))
        sem = asyncio.Semaphore(2 if replicate else 4)

        async def trial(row):
            async with sem:
                first = bool(row["number"] % 2)
                if replicate and row["kind"] == "question" and row["number"] >= 4:
                    first = not first
                for candidate in (first, not first):
                    if row["kind"] == "question":
                        record = await arm(cfg, row["case"], True, GUIDANCE if candidate else "")
                    else:
                        record = await worker(cfg, row["logs"], candidate)
                    row["candidate" if candidate else "baseline"] = record
                    path.write_text(json.dumps(report, indent=2) + "\n")

        with patch.object(LLMClient, "chat", paced_chat(6) if replicate else LLMClient.chat):
            await asyncio.gather(*(trial(row) for row in report["rows"]))
        report["scores"] = score(report["rows"])
        path.write_text(json.dumps(report, indent=2) + "\n")
        print(report["scores"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replicate", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(args.output, args.replicate))
