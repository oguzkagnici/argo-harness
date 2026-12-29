"""Issue-only localization pilot. See localization_protocol.md."""
import argparse
import ast
import asyncio
import json
import tempfile
from pathlib import Path

from argo.memory.retrieval import BM25
from benchmarks.click_repair import git
from benchmarks.diagnostic_repair import digest
from benchmarks.edit_transfer import paced_sender
from benchmarks.escalation import TASKS, check_source, fixture
from benchmarks.iter_context import SOURCE, grade
from benchmarks.live_routes import D
from benchmarks.targeted_edit import FORMAT, apply_edits

PROTOCOL = "145cec2"
SHORT = "b4b8175"
RECIPES = "more_itertools/recipes.py"
EDGES = dict(replace="consume", spy="take", intersperse="flatten", partitions="powerset")
ARMS = ("known", "retrieved")


def functions(files):
    symbols = {}
    for path in (SOURCE, RECIPES):
        lines = files[path].splitlines(keepends=True)
        for node in ast.parse(files[path]).body:
            if isinstance(node, ast.FunctionDef):
                key = f"{path}:{node.name}"
                symbols[key] = (node.lineno - 1, node.end_lineno,
                                "".join(lines[node.lineno-1:node.end_lineno]).rstrip("\n"))
    return symbols


def retrieve(symbols, issue):
    keys = list(symbols)
    index = BM25([{"text": symbols[k][2]} for k in keys])
    return [keys[i] for i, _ in index.search(issue, k=3)]


def dependencies(files, symbols, caller):
    imports = {alias.asname or alias.name: f"{RECIPES}:{alias.name}"
               for node in ast.parse(files[SOURCE]).body
               if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module == "recipes"
               for alias in node.names}
    tree = ast.parse(symbols[f"{SOURCE}:{caller}"][2])
    return sorted({imports[n.func.id] for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                   and imports.get(n.func.id) in symbols})


def prepare(repo):
    cases = {}
    for name, task in TASKS.items():
        files = {path: git(repo, "show", task.revision + "^:" + path)
                 for path in (SOURCE, RECIPES, "more_itertools/__init__.py")}
        symbols = functions(files)
        files["test_visible.py"] = check_source(task.visible)
        files["test_more.py"] = git(repo, "show", task.revision + ":tests/test_more.py")
        if name == "replace":
            edges = {key: dependencies(files, symbols, key) for key in EDGES}
        ranked = retrieve(symbols, task.request)
        print(name, len(symbols), ranked, flush=True)
        cases[name] = files, symbols, ranked
    return cases, edges


PUBLIC = dict(replace="replace", one="one", chunked_even="chunked_even",
              _windowed_running_min="running_min")


def expand(symbols, api, ranked):
    roots = [k for k in symbols if k.partition(":")[2] == api]
    if len(roots) != 1:
        return ranked
    root = roots[0]
    path, _, _ = root.partition(":")
    calls = [node for node in ast.walk(ast.parse(symbols[root][2]))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
    callees = [f"{path}:{node.func.id}" for node in sorted(calls, key=lambda n: (n.lineno, n.col_offset))]
    return list(dict.fromkeys(k for k in [root, *callees, *ranked] if k in symbols))[:3]


def diagnostic(cases, edges):
    rankings = dict(issue={}, hint={}, expanded={})
    for name, (_, symbols, ranked) in cases.items():
        api = PUBLIC[name]
        enriched = retrieve(symbols, TASKS[name].request + " " + api)
        rankings["issue"][name] = ranked
        rankings["hint"][name] = enriched
        rankings["expanded"][name] = expand(symbols, api, enriched)
    return dict(protocol="82631b9", rankings=rankings, edges=edges,
                recall={key: recall(values, edges) for key, values in rankings.items()})


def short_keys(keys):
    mapping = {k.partition(":")[2]: k for k in keys}
    if len(mapping) != len(keys):
        raise ValueError("Ambiguous function name")
    return mapping


def short_request(issue, snippets):
    keys = short_keys(snippets)
    code = {name: snippets[key] for name, key in keys.items()}
    paths = {name: key.partition(":")[0] for name, key in keys.items()}
    return ("Repair this more-itertools issue. Preserve the Python interface. Edit exactly one "
            "function. No markdown. " + FORMAT.replace("previous proposal below", "original snippets below")
            + "\nAllowed method values: " + json.dumps(sorted(keys))
            + "\nIssue: " + issue + "\nFiles: " + json.dumps(paths, sort_keys=True)
            + "\nCandidates: " + json.dumps(code, sort_keys=True))


def request(issue, snippets):
    return ("Repair this more-itertools issue. Preserve the Python interface. Edit exactly one "
            "function using its full path:name key as method. No markdown. "
            + FORMAT.replace("previous proposal below", "original snippets below")
            + "\nIssue: " + issue + "\nCandidates: " + json.dumps(snippets, sort_keys=True))


def evaluate(files, symbols, tests, snippets, edits, *, short=False):
    mapping = short_keys(snippets) if short else {k: k for k in snippets}
    original = {k: snippets[v] for k, v in mapping.items()}
    patch, invalid = apply_edits(original, edits)
    if invalid:
        return dict(invalid=invalid)
    changed = {e["method"] for e in edits}
    if len(changed) != 1:
        return dict(invalid="multiple")
    method = changed.pop()
    key = mapping[method]
    if patch[method] == snippets[key]:
        return dict(invalid="unchanged")
    path = key.split(":")[0]
    start, end, _ = symbols[key]
    lines = files[path].splitlines(keepends=True)
    source = "".join(lines[:start]) + patch[method] + "\n" + "".join(lines[end:])
    candidate = files | {path: source}
    return dict(selected=key, digest=digest(patch), codes=grade(candidate, tests, candidate[SOURCE]))


async def live(repo, path, *, short=False):
    if path.exists():
        raise ValueError("Choose a new output path")
    cases, edges = prepare(repo)
    if short:
        for _, _, ranked in cases.values():
            short_keys(ranked)
    protocol = SHORT if short else PROTOCOL
    prompt = short_request if short else request
    for name, task in TASKS.items():
        fixture(repo, name, task)
    rows = []
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        send = paced_sender(root, 240)
        for i, (name, task) in enumerate(TASKS.items()):
            files, symbols, ranked = cases[name]
            for arm in ARMS[::-1] if (i + short) % 2 else ARMS:
                keys = ranked if arm == "retrieved" else [f"{task.module}:{name}"]
                snippets = {k: symbols[k][2] for k in keys}
                call, edits = await send(D, prompt(task.request, snippets), 1200)
                result = evaluate(files, symbols, task.tests, snippets, edits, short=short)
                rows.append(dict(case=name, arm=arm, ranked=ranked, original=digest(snippets),
                                 call=call, **result))
                out.seek(0)
                json.dump(dict(protocol=protocol, edges=edges, rows=rows), out, indent=2)
                out.write("\n")
                out.truncate()
                out.flush()
                print(name, arm, result, flush=True)
                if "error" in call:
                    return


def recall(rankings, edges):
    result = dict(file1=0, file3=0, symbol1=0, symbol3=0, edges=0)
    for name, task in TASKS.items():
        keys = rankings[name]
        if (len(keys) > 3 or len(set(keys)) != len(keys)
                or any(k.partition(":")[0] not in (SOURCE, RECIPES)
                       or not k.partition(":")[2].isidentifier() for k in keys)):
            raise ValueError("Invalid candidate list")
        for k in (1, 3):
            result[f"file{k}"] += any(key.startswith(task.module + ":") for key in keys[:k])
            result[f"symbol{k}"] += f"{task.module}:{name}" in keys[:k]
    result["edges"] = sum(edges[key] == [f"{RECIPES}:{target}"] for key, target in EDGES.items())
    return result


def summarize(report):
    rows = report["rows"]
    short = report["protocol"] == SHORT
    expected = [(name, arm) for i, name in enumerate(TASKS) for arm in (ARMS[::-1] if (i + short) % 2 else ARMS)]
    if report["protocol"] not in (PROTOCOL, SHORT) or [(r["case"], r["arm"]) for r in rows] != expected:
        raise ValueError("Incomplete or reordered run")
    rankings = {}
    totals = {arm: dict(calls=0, tokens=0, estimated_cr=0, ms=0, selected_target=0, invalid=0,
                        visible=0, solved=0, inconclusive=0) for arm in ARMS}
    for row in rows:
        name, arm, call = row["case"], row["arm"], row["call"]
        if rankings.setdefault(name, row["ranked"]) != row["ranked"]:
            raise ValueError("Inconsistent rankings")
        if ("error" in call or call["model"] != D or call["prompt"] <= 0 or call["estimated_cr"] <= 0
                or not 0 < call["completion"] <= 1200):
            raise ValueError("Invalid route or usage")
        counts = totals[arm]
        counts["calls"] += 1
        counts["tokens"] += call["prompt"] + call["completion"]
        counts["estimated_cr"] += call["estimated_cr"]
        counts["ms"] += call["ms"]
        if row.get("invalid"):
            if "codes" in row or "selected" in row:
                raise ValueError("Contradictory edit result")
            counts["invalid"] += 1
            continue
        target = f"{TASKS[name].module}:{name}"
        if row["selected"] not in ([target] if arm == "known" else row["ranked"]):
            raise ValueError("Edit outside candidates")
        counts["selected_target"] += row["selected"] == target
        codes = row["codes"]
        counts["visible"] += codes["visible"] == 0
        counts["solved"] += codes["visible"] == codes["upstream"] == 0
        counts["inconclusive"] += any(codes[key] not in (0, 1) for key in ("visible", "upstream"))
    hits = recall(rankings, report["edges"])
    known, retrieved = (totals[k] for k in ARMS)
    ratio = retrieved["estimated_cr"] / known["estimated_cr"]
    passed = (hits["symbol3"] >= 3 and hits["edges"] == 4 and retrieved["solved"] >= 3
              and retrieved["solved"] >= known["solved"] and ratio <= 2
              and not any(t["inconclusive"] for t in totals.values()))
    return dict(recall=hits, totals=totals, cost_ratio=ratio, passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--short", type=Path)
    mode.add_argument("--score", type=Path)
    mode.add_argument("--diagnostic", type=Path)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())), indent=2))
    elif not args.repo:
        parser.error("Supply --repo for --live or --check")
    elif args.diagnostic:
        result = diagnostic(*prepare(args.repo))
        with args.diagnostic.open("x") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
        print(result["recall"])
    elif args.check:
        cases, edges = prepare(args.repo)
        print(recall({name: case[2] for name, case in cases.items()}, edges))
    else:
        asyncio.run(live(args.repo, args.live or args.short, short=bool(args.short)))
