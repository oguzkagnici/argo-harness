"""Equal completion ceilings for shared, ranked and single selection."""
import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from benchmarks import strategy as s

ARMS = ("single", "ranked", "peer")
ORDER = [(i, arm) for i in range(3) for arm in ARMS[i:] + ARMS[:i]]
# module, revision, risk, void
LOGS = [
    [("C", 9, 92, False), ("A", 13, 81, False), ("B", 8, 72, False), ("D", 10, 28, False),
     ("B", 11, 89, True), ("C", 12, 34, False), ("A", 8, 22, False)],
    [("B", 11, 15, False), ("C", 6, 77, False), ("D", 19, 99, True), ("A", 9, 86, False),
     ("B", 9, 88, False), ("D", 14, 71, False), ("A", 10, 19, False)],
    [("A", 3, 94, False), ("D", 17, 84, False), ("C", 12, 74, True), ("B", 8, 55, False),
     ("D", 9, 37, False), ("A", 14, 23, False), ("C", 6, 21, False), ("B", 10, 60, False)],
]


def active(i):
    latest = {}
    for key, rev, risk, void in sorted(LOGS[i], key=lambda r: r[1]):
        if not void:
            latest[key] = [key, rev, risk]
    return sorted(latest.values(), key=lambda r: -r[2])


def parse(text, count):
    try:
        rows = json.loads(text)
    except (TypeError, ValueError):
        return None
    if (isinstance(rows, list) and len(rows) == count and
            all(isinstance(r, list) and len(r) == 3 and r[0] in tuple("ABCD")
                and all(type(v) is int and 0 <= v <= 100 for v in r[1:]) for r in rows)):
        return rows
    return None


def prompt(i, arm, worker, first):
    if arm == "single":
        rule = "Select the highest and second highest in descending order."
    elif arm == "ranked":
        rule = "Select only the " + ("second highest." if worker else "highest.")
    else:
        exclude = " Exclude module " + first[0] + "." if first in active(i) else ""
        rule = "Select only the highest remaining module." + exclude
    return ("For each module, use the highest numeric revision after discarding void rows. "
            "Rank these latest records by risk. " + rule +
            ' Return only a JSON array of triples [["module",revision_integer,risk_integer],...].\n'
            + "\n".join(f"{key} r{rev} risk={risk}" + (" void" if void else "")
                        for key, rev, risk, void in LOGS[i]))


def evaluate(i, reports):
    valid = active(i)
    a, b = reports
    return dict(exact=reports == valid[:2] or reports == valid[1::-1], ordered=reports == valid[:2],
                invalid=sum(r not in valid for r in reports),
                duplicate=bool(a and b and a[0] == b[0]))


def score(data):
    if data["protocol"] != "a4300bd" or data["model"] != s.D or len(data["rows"]) != len(ORDER):
        raise ValueError("Incomplete block")
    totals = {k: dict(exact=[], ordered=0, duplicate=0, invalid=0, tokens=0, cost=0.) for k in ARMS}
    for row, (i, arm) in zip(data["rows"], ORDER, strict=True):
        n = 2 if arm == "single" else 1
        if (row["case"], row["arm"]) != (i, arm) or len(row["calls"]) != 2 // n or "error" in row:
            raise ValueError("Unmatched trial")
        t = totals[arm]
        reports = []
        for call in row["calls"]:
            p, c, result = call["prompt"], call["completion"], call["reports"]
            if (type(p) is not int or p <= 0 or type(c) is not int or not 0 < c <= 160*n
                    or (result is not None and parse(json.dumps(result), n) != result)):
                raise ValueError("Invalid call")
            reports.extend(result or [None]*n)
            t["tokens"] += p+c
            t["cost"] += s.price(s.D, p, c)
        outcome = evaluate(i, reports)
        if outcome.pop("exact"):
            t["exact"].append(i)
        for key, value in outcome.items():
            t[key] += value
    advance = [arm for arm in ARMS[1:] if all(
        set(totals[arm]["exact"]) > set(other["exact"]) and totals[arm]["invalid"] <= other["invalid"]
        and totals[arm]["cost"] <= 1.1 * other["cost"] for k, other in totals.items() if k != arm)]
    return dict(totals=totals, advance=advance)


def historical_overlap(data):
    """Post hoc descriptive check only. Does not enter the expansion decision."""
    score(data)
    rows = []
    for trial in data["rows"]:
        i = trial["case"]
        highest = max((r for r in LOGS[i] if not r[3]), key=lambda row: row[2])
        reports = [r for call in trial["calls"] for r in (call["reports"] or [])]
        leader = [r for r in reports if r[0] == highest[0]]
        rows.append(dict(case=i, arm=trial["arm"], historical_module=highest[0],
                         in_current_top_two=highest[0] in [r[0] for r in active(i)[:2]],
                         selected=bool(leader), current_value=any(r in active(i) for r in leader)))
    return rows


async def live(path):
    data = dict(protocol="a4300bd", model=s.D, rows=[])
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        provider = s.ProviderConfig(base_url=s.ENDPOINT, api_key=os.environ["LLM_API_KEY"])
        base = s.ArgoConfig(data_dir=Path(root), providers={"evren": provider})
        base.models.reasoning_effort = "none"
        cfg = s.managed_turn(base, dict(name="custom:evren", model=s.D), {})
        async with s.OneShot(cfg) as client:
            for i, arm in ORDER:
                row = dict(case=i, arm=arm, calls=[])
                data["rows"].append(row)
                n = 2 if arm == "single" else 1
                first = None
                for worker in range(2 // n):
                    if worker or len(data["rows"]) > 1:
                        await asyncio.sleep(6)
                    task = prompt(i, arm, worker, first)
                    try:
                        async with asyncio.timeout(240):
                            reply = await client.chat([s.Message("user", task)], temperature=0, max_tokens=160*n)
                        p, c = reply.usage.prompt_tokens, reply.usage.completion_tokens
                        if not p or not 0 < c <= 160*n:
                            raise ValueError("Invalid usage")
                        result = parse(reply.message.content, n) if reply.finish_reason == "stop" else None
                        row["calls"].append(dict(prompt=p, completion=c, reports=result))
                        first = result[0] if result else None
                    except Exception as exc:
                        row.update(error=type(exc).__name__, http_status=getattr(exc, "status", None))
                    out.seek(0)
                    json.dump(data, out, indent=2)
                    out.write("\n")
                    out.truncate()
                    out.flush()
                    if "error" in row:
                        return
                print(i, arm, flush=True)
    print(score(data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.live:
        asyncio.run(live(args.live))
    else:
        data = json.loads(args.score.read_text())
        print(json.dumps(dict(score=score(data), post_hoc=historical_overlap(data)), indent=2))
