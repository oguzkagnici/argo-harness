"""Paired synthetic question and worker checks. Explicit live opt-in."""
import argparse
import asyncio
import json
from pathlib import Path
import random
import re
import tempfile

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


async def run(path):
    path.touch(exist_ok=False)
    report = dict(protocol="a99ef91", model=PRIMARY, rows=list(cases()))
    with tempfile.TemporaryDirectory() as folder:
        cfg = config(Path(folder))
        sem = asyncio.Semaphore(4)

        async def trial(row):
            async with sem:
                for candidate in ([True, False] if row["number"] % 2 else [False, True]):
                    if row["kind"] == "question":
                        record = await arm(cfg, row["case"], True, GUIDANCE if candidate else "")
                    else:
                        record = await worker(cfg, row["logs"], candidate)
                    row["candidate" if candidate else "baseline"] = record
                    path.write_text(json.dumps(report, indent=2) + "\n")

        await asyncio.gather(*(trial(row) for row in report["rows"]))
        report["scores"] = score(report["rows"])
        path.write_text(json.dumps(report, indent=2) + "\n")
        print(report["scores"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("output", type=Path)
    asyncio.run(run(parser.parse_args().output))
