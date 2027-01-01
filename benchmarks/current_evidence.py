"""Latest-valid projection screen and shared bounded live runner."""
import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from benchmarks import ranked_selection as rank
from benchmarks import strategy as s

PROTOCOL = "b78b54c"
LOGS = [
    "C9=97 A14=83 B7=68 D12=24 C11=31 A8=29 B13=94!",
    "B16=87 C5=23 D9=99! A14=16 D8=73 B8=93 A6=79",
    "D18=14 B7=92 C11=80 A4=75 D9=98 B12=39 C14=99!",
    "A7=96 D8=49 B14=76 C9=51 A12=89 C16=98! D17=63",
]
EXPECTED = [
    [["A", 14, 83], ["B", 7, 68]], [["B", 16, 87], ["D", 8, 73]],
    [["C", 11, 80], ["A", 4, 75]], [["A", 12, 89], ["B", 14, 76]],
]
ARMS = ("raw", "current")
ORDER = [(i, arm) for i in range(4) for arm in (ARMS if i < 2 else ARMS[::-1])]


def retain(records, depth):
    """Keep source order and all ties at the last depth distinct valid revisions."""
    if type(depth) is not int or depth < 1:
        raise ValueError("Invalid depth")
    revisions = {}
    for key, rev, value, void in records:
        if not void:
            revisions.setdefault(key, set()).add(rev)
    latest = {k: set(sorted(v, reverse=True)[:depth]) for k, v in revisions.items()}
    return [i for i, (key, rev, _, void) in enumerate(records) if not void and rev in latest[key]]


def records(i):
    result = []
    for token in LOGS[i].split():
        left, value = token.rstrip("!").split("=")
        result.append((left[0], int(left[1:]), int(value), token.endswith("!")))
    return result


def current(i):
    source = records(i)
    rows = [list(source[j][:3]) for j in retain(source, 1)]
    if len(rows) != 4 or len({r[0] for r in rows}) != 4 or sorted(
            rows, key=lambda r: -r[2])[:2] != EXPECTED[i]:
        raise ValueError("Invalid fixture")
    return rows


def prompt(i, arm):
    source = records(i)
    selected = range(len(source)) if arm == "raw" else retain(source, 1)
    text = "\n".join(f"{source[j][0]} r{source[j][1]} risk={source[j][2]}" +
                     (" void" if source[j][3] else "") for j in selected)
    return ("For each module, use the highest numeric revision after discarding void rows. "
            "Rank these latest records by risk. Select the highest and second highest in descending order. "
            'Return only a JSON array of triples [["module",revision_integer,risk_integer],...].\n' + text)


def outcome(reply, parse):
    """Keep failure categories without persisting free-form model output."""
    if reply.finish_reason != "stop":
        return None, "length" if reply.finish_reason == "length" else "incomplete"
    text = reply.message.content
    try:
        json.loads(text)
    except (TypeError, ValueError):
        return None, "invalid_json"
    result = parse(text)
    return result, "invalid_shape" if result is None else "accepted"


async def collect(path, order, build):
    data = dict(protocol=PROTOCOL, model=s.D, rows=[])
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        provider = s.ProviderConfig(base_url=s.ENDPOINT, api_key=os.environ["LLM_API_KEY"])
        cfg = s.ArgoConfig(data_dir=Path(root), providers={"evren": provider})
        cfg.models.reasoning_effort = "none"
        turn = s.managed_turn(cfg, dict(name="custom:evren", model=s.D), {})
        async with s.OneShot(turn) as client:
            for i, arm in order:
                task, parse = build(i, arm, data["rows"])
                if data["rows"]:
                    await asyncio.sleep(6)
                row = dict(case=i, arm=arm)
                try:
                    async with asyncio.timeout(240):
                        reply = await client.chat([s.Message("user", task)], temperature=0, max_tokens=320)
                    p, c = reply.usage.prompt_tokens, reply.usage.completion_tokens
                    if not p or not 0 < c <= 320:
                        raise ValueError("Missing usage")
                    result, status = outcome(reply, parse)
                    row.update(prompt=p, completion=c, result=result, status=status)
                except Exception as exc:
                    row.update(error=type(exc).__name__, http_status=getattr(exc, "status", None))
                data["rows"].append(row)
                out.seek(0)
                json.dump(data, out, indent=2)
                out.write("\n")
                out.truncate()
                out.flush()
                print(i, arm, row.get("error", "completed"), flush=True)
                if "error" in row:
                    return


def validate(data, order):
    if data["protocol"] != PROTOCOL or data["model"] != s.D or len(data["rows"]) != len(order):
        raise ValueError("Incomplete block")
    for row, key in zip(data["rows"], order, strict=True):
        if ("error" in row or (row["case"], row["arm"]) != key or "result" not in row
                or type(row["prompt"]) is not int or row["prompt"] <= 0
                or type(row["completion"]) is not int or not 0 < row["completion"] <= 320):
            raise ValueError("Invalid trial")
    return data["rows"]


def score(data):
    totals = {arm: dict(exact=[], ordered=0, invalid=0, duplicate=0, tokens=0, cost=0.) for arm in ARMS}
    for row in validate(data, ORDER):
        i, arm, result = row["case"], row["arm"], row["result"]
        t = totals[arm]
        if result is not None and rank.parse(json.dumps(result), 2) != result:
            raise ValueError("Invalid records")
        if result in (EXPECTED[i], EXPECTED[i][::-1]):
            t["exact"].append(i)
        t["ordered"] += result == EXPECTED[i]
        t["duplicate"] += int(bool(result and result[0][0] == result[1][0]))
        t["invalid"] += sum(r not in current(i) for r in result or [None, None])
        t["tokens"] += row["prompt"] + row["completion"]
        t["cost"] += s.price(s.D, row["prompt"], row["completion"])
    a, b = totals.values()
    return dict(totals=totals, advance=set(b["exact"]) > set(a["exact"])
                and b["invalid"] <= a["invalid"] and b["cost"] <= a["cost"] * 1.1)


def main(order, build, summarize):
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.live:
        asyncio.run(collect(args.live, order, build))
    else:
        print(json.dumps(summarize(json.loads(args.score.read_text())), indent=2))


if __name__ == "__main__":
    for case in range(4):
        current(case)
    main(ORDER, lambda i, arm, _: (prompt(i, arm), lambda text: rank.parse(text, 2)), score)
