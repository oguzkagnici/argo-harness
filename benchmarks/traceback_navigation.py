"""Frozen traceback localization comparison. See traceback_protocol.md."""
import argparse
import json
from pathlib import Path

from argo.trace_locations import Resolver, frames
from benchmarks.issue_context import load_issue
from benchmarks.location_hints import hints
from benchmarks.navigation import Index, snapshot

PROTOCOL = "559ed3d"
CASES = json.loads(Path(__file__).with_name("traceback_cases.json").read_text())
ARMS = ("lexical", "exact", "trace", "shifted", "external", "absent")


def compare(index, package, title, body):
    resolver = Resolver(package)
    for key, (module, first) in index.locations.items():
        resolver.add(module, key, first, first + len(index.source[key].splitlines()) - 1)
    observed = list(frames(body))
    shifted = [(parts, line + 100000, name) for parts, line, name in observed]
    external = [(["external", parts[-1]], line, name) for parts, line, name in observed]
    lexical = index.search(title, "bm25", 6)
    source = lexical[:4]
    variants = dict(lexical=[], exact=observed, trace=observed, shifted=shifted, external=external, absent=[])
    results = {}
    for arm, inputs in variants.items():
        resolved = [resolver.resolve(f, exact=arm == "exact") for f in inputs]
        keys = [key for key in reversed(resolved) if key]
        results[arm] = dict(resolved=resolved, hints=hints(index, package, source, keys + lexical[4:]))
    return dict(source=source, frames=len(observed), arms=results)


def run(repos, cache):
    rows = []
    for case in CASES:
        project = case["project"]
        package = "jinja2" if project == "jinja" else project
        title, body = load_issue(case, cache)
        index = Index(snapshot(repos[project], package, case["fix"]))
        if not set(case["targets"]) <= index.source.keys():
            raise ValueError(f"Missing target in {case['issue']}")
        rows.append(dict(project=project, issue=case["issue"], **compare(index, package, title, body)))
    return dict(protocol=PROTOCOL, rows=rows)


def summarize(report):
    if report["protocol"] != PROTOCOL or len(report["rows"]) != len(CASES):
        raise ValueError("Wrong or incomplete run")
    totals = {arm: dict(complete=0, added=0, extra=0, resolved=0, lost=[], gained=[], size=0) for arm in ARMS}
    controls = dict(remapped=0, external=0, absent=0, unresolved=0, no_frames=0)
    for case, row in zip(CASES, report["rows"], strict=True):
        if any(case[k] != row[k] for k in ("project", "issue")) or set(row["arms"]) != set(ARMS):
            raise ValueError("Wrong case or arms")
        arms = row["arms"]
        source, targets = set(row["source"]), set(case["targets"])
        if len(source) != len(row["source"]) or len(source) > 4:
            raise ValueError("Invalid source selection")
        base = targets.intersection(arms["lexical"]["hints"])
        for arm, trial in arms.items():
            locations = trial["hints"]
            size = sum(len(line.encode()) for line in locations.values())
            if size > 256 or len(locations) > 2 or source.intersection(locations):
                raise ValueError("Invalid location budget")
            if len(trial["resolved"]) != (0 if arm in ("absent", "lexical") else row["frames"]):
                raise ValueError("Invalid frame count")
            found = targets.intersection(locations)
            scores = totals[arm]
            scores["size"] += size
            scores["complete"] += targets <= source | found
            scores["added"] += len(found)
            scores["extra"] += len(locations) - len(found)
            scores["resolved"] += sum(bool(k) for k in trial["resolved"])
            for key, diff in (("lost", base - found), ("gained", found - base)):
                scores[key].extend([case["issue"], target] for target in sorted(diff))
        before, after = arms["trace"]["resolved"], arms["shifted"]["resolved"]
        controls["remapped"] += sum(bool(b) and a != b for a, b in zip(before, after, strict=True))
        for arm in ("external", "absent"):
            controls[arm] += (any(arms[arm]["resolved"]) or
                              list(arms[arm]["hints"].items()) != list(arms["lexical"]["hints"].items()))
        controls["no_frames"] += not before
        controls["unresolved"] += bool(before) and not any(before)
    trace, base = totals["trace"], totals["lexical"]
    advance = (trace["complete"] >= base["complete"] + 2 and trace["extra"] <= base["extra"]
               and not trace["lost"] and not any(controls[k] for k in ("remapped", "external", "absent")))
    return dict(arms=totals, controls=controls, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--score", type=Path)
    parser.add_argument("--cache", type=Path)
    for project in ("flask", "jinja", "werkzeug"):
        parser.add_argument("--" + project, type=Path)
    args = parser.parse_args()
    if args.score:
        result = json.loads(args.score.read_text())
    else:
        repos = {k: getattr(args, k) for k in ("flask", "jinja", "werkzeug")}
        if not all(repos.values()):
            parser.error("Supply --flask, --jinja and --werkzeug paths")
        result = run(repos, args.cache)
        with args.run.open("x") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    print(json.dumps(summarize(result), indent=2))
