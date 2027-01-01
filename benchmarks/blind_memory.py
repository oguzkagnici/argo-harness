"""Blind source selection and held-out readers over isolated Argo shared notebooks."""
import json
import tempfile
from pathlib import Path

from argo.config import ArgoConfig, Specialist
from argo.memory.shared import SharedNotes
from benchmarks import current_evidence as evidence

# Record ID is one-based position. Specialists own the even and odd partitions.
HISTORIES = [
    [("oak", 7, 91, False), ("ash", 4, 34, False), ("elm", 9, 25, False),
     ("oak", 11, 42, False), ("elm", 9, 38, False), ("ash", 13, 94, True),
     ("oak", 10, 65, False), ("elm", 6, 14, False), ("ash", 12, 27, False),
     ("oak", 14, 78, True), ("ash", 3, 99, False), ("elm", 3, 40, False)],
    [("jade", 12, 23, False), ("ruby", 5, 33, False), ("onyx", 8, 82, False),
     ("ruby", 14, 61, False), ("onyx", 13, 76, False), ("jade", 10, 79, False),
     ("onyx", 15, 99, True), ("jade", 2, 47, False), ("ruby", 9, 51, False),
     ("onyx", 13, 78, False), ("ruby", 15, 92, True), ("onyx", 4, 28, False)],
]
KEYS = [("oak", "ash", "elm", "pine"), ("ruby", "jade", "onyx", "opal")]
EXPECTED = [
    [[42, [4]], [65, [7]], [69, [4, 9]], [None, [3, 5]], [None, []]],
    [[61, [4]], [51, [9]], [84, [1, 4]], [None, [5, 10]], [None, []]],
]
ARMS = ("full", "retained", "model")
ORDER = [(i, arm) for i in range(2) for arm in ("select", *(ARMS if not i else ARMS[::-1]))]
RULE = ("Ignore void records. Current means highest numeric revision per key, previous means "
        "next lower distinct valid revision. Different values at the same revision conflict. ")


def ids(i):
    return list(range(1, len(HISTORIES[i]) + 1))


def retained(i):
    return [j + 1 for j in evidence.retain(HISTORIES[i], 2)]


def parse(i, text, selection):
    try:
        result = json.loads(text)
    except (TypeError, ValueError):
        return None

    def valid(values):
        return (isinstance(values, list) and all(type(v) is int and v in ids(i) for v in values)
                and len(set(values)) == len(values))

    if selection:
        return sorted(result) if valid(result) else None
    if (isinstance(result, list) and len(result) == 5 and
            all(isinstance(row, list) and len(row) == 2 and valid(row[1])
                and (row[0] is None or type(row[0]) is int and 0 <= row[0] <= 200) for row in result)):
        return [[v, sorted(refs)] for v, refs in result]
    return None


def notebook(i, selected):
    if parse(i, json.dumps(selected), True) != selected:
        raise ValueError("Invalid manifest")
    with tempfile.TemporaryDirectory() as root:
        cfg = ArgoConfig(workspace=Path(root), data_dir=Path(root), specialists={
            name: Specialist("Review", "outside" if name == "other" else "shared")
            for name in ("first", "second", "reader", "other")})
        for offset, name in enumerate(("first", "second")):
            partition = [[j, *HISTORIES[i][j-1]] for j in selected if (j-1) % 2 == offset]
            SharedNotes(cfg.for_specialist(name)).publish("batch." + name, json.dumps(partition))
        if SharedNotes(cfg.for_specialist("other")).search("batch."):
            raise ValueError("Isolation failure")
        notes = SharedNotes(cfg.for_specialist("reader")).search("batch.")
        rows = sorted(row for note in notes for row in json.loads(note["text"]))
        if len(notes) != 2 or rows != [[j, *HISTORIES[i][j-1]] for j in selected]:
            raise ValueError("Incomplete or changed notebook")
        return "\n".join(f"id={j} {key} r{rev} value={value}" + (" void" if void else "")
                         for j, key, rev, value, void in rows)


def manifest(i, arm, rows):
    if arm in ("full", "select"):
        return ids(i)
    if arm == "retained":
        return retained(i)
    return next(r["result"] for r in rows if r["case"] == i and r["arm"] == "select") or []


def build(i, arm, rows):
    text = notebook(i, manifest(i, arm, rows))
    if arm == "select":
        task = ("Keep all records at the current and previous revisions for every key, including conflicts. "
                "Return only a JSON array of retained integer IDs.")
    else:
        a, b, c, d = KEYS[i]
        task = (f"Answer in order: current {a}, previous {a}, sum of current {a} and current {b}, "
                f"current {c}, current {d}. Return only five JSON pairs in an array, each "
                "[integer_value,[supporting_integer_ids]]. For conflict give [null,[all conflicting ids]]. "
                "For missing give [null,[]].")
    return RULE + task + "\n" + text, lambda reply: parse(i, reply, arm == "select")


def score(data):
    rows = evidence.validate(data, ORDER)
    totals = {arm: dict(grounded=[], correct=0, stale=0, cost=0., tokens=0, kept=0, required=0)
              for arm in ARMS}
    unusable = []
    for row in rows:
        i, arm, result = row["case"], row["arm"], row["result"]
        if result is None:
            unusable.append(dict(case=i, arm=arm, status=row.get("status", "unclassified")))
        if result is not None and parse(i, json.dumps(result), arm == "select") != result:
            raise ValueError("Invalid output")
        t = totals["model" if arm == "select" else arm]
        t["cost"] += evidence.s.price(evidence.s.D, row["prompt"], row["completion"])
        t["tokens"] += row["prompt"] + row["completion"]
        if arm == "select":
            continue
        kept = set(manifest(i, arm, rows))
        t["kept"] += len(kept)
        t["required"] += len(kept.intersection(retained(i)))
        if result is None:
            continue
        for j, ((value, refs), (target, support)) in enumerate(zip(result, EXPECTED[i], strict=True)):
            t["correct"] += value == target
            if value == target and refs == support and kept.issuperset(refs):
                t["grounded"].append([i, j])
            if j in (0, 3) and value is not None:
                key = KEYS[i][0 if j == 0 else 2]
                latest = max(r for k, r, _, void in HISTORIES[i] if k == key and not void)
                t["stale"] += any(k == key and r < latest and v == value and not void
                                  for k, r, v, void in HISTORIES[i])
    base = totals["full"]
    advance = [arm for arm in ARMS[1:] if len(totals[arm]["grounded"]) > len(base["grounded"])
               and all(q in totals[arm]["grounded"] for q in base["grounded"])
               and totals[arm]["cost"] <= 1.1 * base["cost"] and totals[arm]["stale"] <= base["stale"]]
    return dict(totals=totals, unusable=unusable, advance=advance)


if __name__ == "__main__":
    for case in range(2):
        notebook(case, ids(case))
        notebook(case, retained(case))
    evidence.main(ORDER, build, score)
