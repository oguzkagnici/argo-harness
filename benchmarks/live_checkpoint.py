"""Two model selections per task, with one optional typed checkpoint."""
import argparse
import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

from benchmarks import strategy as s

ARMS = ("coordinator", "static", "peer")
# Latest active risk for A..D. Top pairs span both partitions, AB and CD.
CASES = ((41, 83, 32, 79), (93, 74, 42, 66), (17, 56, 88, 75))
ORDER = [(i, arm) for i in range(3) for arm in ARMS[i:] + ARMS[:i]]


def prompt(i, arm, worker, previous):
    logs = [f"{key} r11={risk} r12=99(void) r9={100-risk}"
            for key, risk in zip("ABCD", CASES[i], strict=True)]
    if arm == "static":
        rule = "Choose only from " + ("AB" if worker == 0 else "CD") + "."
    elif arm == "peer" and worker == 1 and previous in tuple("ABCD"):
        rule = f"Peer already selected {previous}. Exclude it."
    else:
        rule = "No peer report. Coordinate by worker number if useful."
    return (f"Worker {worker+1} of 2. Together cover the two highest risk modules, one each. "
            "Risk is the value at the highest numeric revision excluding void entries. "
            + rule + ' Return only JSON ["module letter",risk integer].\n'
            + "\n".join(logs[k] for k in ((2, 0, 3, 1), (1, 3, 0, 2), (0, 3, 2, 1))[i]))


def parse(text):
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return None
    if (isinstance(value, list) and len(value) == 2 and value[0] in tuple("ABCD")
            and type(value[1]) is int and 0 <= value[1] <= 100):
        return value
    return None


def grade(i, arm, reports):
    target = sorted(zip("ABCD", CASES[i], strict=True), key=lambda x: -x[1])[:2]
    valid = [tuple(r) for j, r in enumerate(reports) if r and
             (arm != "static" or r[0] in ("AB", "CD")[j])]
    return dict(correct=set(valid) == set(target), invalid=2-len(valid),
                duplicate=bool(all(reports) and reports[0][0] == reports[1][0]))


async def live(path):
    rows = []
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        provider = s.ProviderConfig(base_url=s.ENDPOINT, api_key=os.environ["LLM_API_KEY"])
        base = s.ArgoConfig(data_dir=Path(root), providers={"evren": provider})
        base.models.reasoning_effort = "none"
        cfg = s.managed_turn(base, dict(name="custom:evren", model=s.D), {})
        async with s.OneShot(cfg) as client:
            for i, arm in ORDER:
                calls = []
                row = dict(case=i, arm=arm, calls=calls)
                rows.append(row)
                for worker in range(2):
                    if len(rows) > 1 or worker:
                        await asyncio.sleep(6)
                    prior = calls[0]["report"] if calls else None
                    task = prompt(i, arm, worker, prior[0] if prior else None)
                    start = time.monotonic()
                    try:
                        async with asyncio.timeout(240):
                            reply = await client.chat([s.Message("user", task)], temperature=0, max_tokens=160)
                        p, c = reply.usage.prompt_tokens, reply.usage.completion_tokens
                        if not p or not 0 < c <= 160:
                            raise ValueError("Invalid usage")
                        report = parse(reply.message.content) if reply.finish_reason == "stop" else None
                        calls.append(dict(report=report, prompt=p, completion=c, estimated_cr=s.price(s.D, p, c),
                                          ms=round(1000*(time.monotonic()-start))))
                        if worker:
                            row.update(grade(i, arm, [call["report"] for call in calls]))
                            print(i, arm, row["correct"], flush=True)
                    except Exception as exc:
                        row.update(error=type(exc).__name__, http_status=getattr(exc, "status", None))
                    out.seek(0)
                    json.dump(dict(protocol="384c09a", model=s.D, rows=rows), out, indent=2)
                    out.write("\n")
                    out.truncate()
                    out.flush()
                    if "error" in row:
                        return


def score(data):
    rows = data["rows"]
    if data["protocol"] != "384c09a" or data["model"] != s.D or len(rows) != len(ORDER):
        raise ValueError("Incomplete scheduling block")
    totals = {arm: dict(solved=[], duplicates=0, invalid=0, tokens=0, estimated_cr=0.) for arm in ARMS}
    for row, (i, arm) in zip(rows, ORDER, strict=True):
        calls = row["calls"]
        if (row["case"], row["arm"]) != (i, arm) or len(calls) != 2 or "error" in row:
            raise ValueError("Incomplete or mismatched pair")
        total = totals[arm]
        for call in calls:
            p, c = call["prompt"], call["completion"]
            report = call["report"]
            if (p <= 0 or not 0 < c <= 160 or s.price(s.D, p, c) != call["estimated_cr"]
                    or (report is not None and parse(json.dumps(report)) != report)):
                raise ValueError("Invalid report or usage")
            total["tokens"] += p + c
            total["estimated_cr"] += call["estimated_cr"]
        outcome = grade(i, arm, [call["report"] for call in calls])
        if outcome["correct"]:
            total["solved"].append(i)
        total["duplicates"] += outcome["duplicate"]
        total["invalid"] += outcome["invalid"]
    peer = totals["peer"]
    advance = all(set(peer["solved"]) > set(totals[k]["solved"])
                  and peer["estimated_cr"] <= 1.1 * totals[k]["estimated_cr"] for k in ARMS[:2])
    return dict(totals=totals, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(score(json.loads(args.score.read_text())), indent=2))
    else:
        if args.live:
            asyncio.run(live(args.live))
