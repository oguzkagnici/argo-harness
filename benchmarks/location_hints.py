"""Separate location-only hints from source selection. See navigation_protocol.md."""
import argparse
import json
from pathlib import Path

from benchmarks.navigation import CASES, DISTRACTORS, REPLICATION, SYMBOL, Index, snapshot

COHORTS = {"pilot": CASES, "replication": REPLICATION}
PROTOCOL = "c8330dc"


def symbol_candidates(index, query):
    explicit = [m.group() for m in SYMBOL.finditer(query)
                if "_" in m.group() or "." in m.group() or query[m.end():].startswith("(")]
    roots = index.roots(" ".join(explicit))
    return roots + [key for edges in (index.callees, index.callers) for root in roots
                    for key in edges.get(root, [])]


def hints(index, package, source, candidates):
    results = {}
    remaining = 256
    for key in candidates:
        if key in source or key in results:
            continue
        module, lineno = index.locations[key]
        path = f"src/{package}/{module.replace('.', '/')}.py"
        line = f"{path}:{lineno} {key}\n"
        size = len(line.encode())
        if size <= remaining:
            results[key] = line
            remaining -= size
        if len(results) == 2:
            break
    return results


def run(repos):
    rows = []
    for cohort, cases in COHORTS.items():
        for package, number, fix, title, _ in cases:
            files = snapshot(repos[package], package, fix)
            index = Index(files)
            for kind, query in (("original", title), ("misleading", DISTRACTORS[package] + " " + title)):
                lexical = index.search(query, "bm25", 6)
                source = lexical[:4]
                rows.append(dict(cohort=cohort, number=number, kind=kind, source=source,
                                 lexical=hints(index, package, source, lexical[4:]),
                                 symbols=hints(index, package, source, symbol_candidates(index, query))))
    return dict(protocol=PROTOCOL, rows=rows)


def summarize(report):
    rows = report["rows"]
    expected = [(cohort, case[1], kind) for cohort, cases in COHORTS.items() for case in cases
                for kind in ("original", "misleading")]
    if report["protocol"] != PROTOCOL or [(r["cohort"], r["number"], r["kind"]) for r in rows] != expected:
        raise ValueError("Missing or reordered hint trial")
    result = {}
    for cohort, cases in COHORTS.items():
        targets = {case[1]: set(case[-1]) for case in cases}
        reference = "fourth" if cohort == "pilot" else "replication"
        path = Path(__file__).with_name("results") / f"navigation_{reference}_20261229.json"
        baseline = {r["number"]: r for r in json.loads(path.read_text())["rows"]}
        for kind in ("original", "misleading"):
            group = [r for r in rows if r["cohort"] == cohort and r["kind"] == kind]
            totals = {}
            for arm in ("lexical", "symbols"):
                complete = added = extra = size = 0
                for row in group:
                    number = row["number"]
                    source = row["source"]
                    if source != baseline[number][kind]["bm25"]["ranked"]:
                        raise ValueError("Changed source selection")
                    locations = row[arm]
                    cost = sum(len(v.encode()) for v in locations.values())
                    if len(locations) > 2 or cost > 256 or set(locations).intersection(source):
                        raise ValueError("Invalid hint budget or duplicate")
                    complete += targets[number].issubset(set(source).union(locations))
                    added += len(targets[number].intersection(locations))
                    extra += len(set(locations) - targets[number])
                    size += cost
                totals[arm] = dict(complete=complete, added=added, extra=extra, mean_bytes=size / len(group))
            result.setdefault(cohort, {})[kind] = totals
    advance = True
    for key, score in result.items():
        group = score["original"]
        if (group["symbols"]["complete"] <= group["lexical"]["complete"]
                or group["symbols"]["extra"] > len(COHORTS[key])):
            advance = False
    return dict(cohorts=result, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for package in DISTRACTORS:
        parser.add_argument("--" + package, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        report = json.loads(args.score.read_text())
    else:
        repos = {k: getattr(args, k) for k in DISTRACTORS}
        if not all(repos.values()):
            parser.error("Supply all four repository paths")
        report = run(repos)
        with args.run.open("x") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    print(json.dumps(summarize(report), indent=2))
