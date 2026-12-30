"""Bounded report context for BM25. See issue_context_protocol.md."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

from argo.memory.retrieval import rrf
from benchmarks.navigation import Index, snapshot

PROTOCOL = "3c9bf84"
CASES = json.loads(Path(__file__).with_name("issue_context_cases.json").read_text())
ARMS = ("title", "prose", "block", "both", "fusion")
FENCE = "`" * 3


def load_issue(case, cache):
    project, number = case["project"], case["issue"]
    if cache:
        data = json.loads((cache / f"{project}-{number}.json").read_text())
    else:
        data = json.loads(subprocess.check_output([
            "gh", "api", f"repos/pallets/{project}/issues/{number}",
            "--jq", '{title,body,number,pull:has("pull_request")}',
        ]))
    if data["number"] != number or data["pull"]:
        raise ValueError(f"Wrong issue type or number for {project}/{number}")
    title, body = data["title"], data["body"].replace("\r\n", "\n")
    if hashlib.sha256((title + "\n" + body).encode()).hexdigest() != case["sha256"]:
        raise ValueError(f"Report drift for {project}/{number}. Use the original cached snapshot.")
    return title, body


def fields(title, body):
    lead, _, rest = body.partition(FENCE)
    lead = re.sub(r"https?://\S+", "", lead).strip()[:600]
    block, closed, _ = rest.partition(FENCE)
    example = block.partition("\n")[2].strip()[:600] if closed else ""
    return title, lead, example


def compare(index, parts):
    title, lead, example = parts
    queries = dict(title=(title,), prose=(title, lead), block=(title, example),
                   both=parts, fusion=parts)
    results = {}
    for arm, values in queries.items():
        nonempty = [s for s in values if s]
        query = "\n".join(nonempty)
        if arm == "fusion":
            scores = rrf([index.lexical.search(s, k=20) for s in nonempty])
            keys = [index.keys[i] for i, _ in scores[:4]]
        else:
            keys = index.search(query, "bm25", 4)
        results[arm] = dict(query_bytes=len(query.encode()),
                            sources={key: len(index.source[key].encode()) for key in keys})
    return results


DEPTH = "40a2b29"
PRIMARY = Path(__file__).with_name("results") / "issue_context_20261230.json"


def rank_depth(index, parts, targets, reference):
    title, lead, example = parts
    result = {}
    for arm, fields_used in (("title", (title,)), ("block", (title, example)), ("both", parts)):
        query = "\n".join(s for s in fields_used if s)
        ranked = index.search(query, "bm25", len(index.keys))
        if ranked[:4] != list(reference[arm]["sources"]):
            raise ValueError("Top four disagree with frozen rankings")
        positions = {key: i for i, key in enumerate(ranked, 1)}
        result[arm] = {key: positions.get(key) for key in targets}
    return result


def depth_summary(report):
    rows = report["rows"]
    if report["protocol"] != DEPTH or len(rows) != len(CASES):
        raise ValueError("Incomplete rank diagnostic")
    totals = {}
    for arm in ("title", "block", "both"):
        last = []
        for row, case in zip(rows, CASES, strict=True):
            ranks = row["arms"][arm]
            if (row["issue"] != case["issue"] or row["project"] != case["project"]
                    or set(ranks) != set(case["targets"])
                    or any(v is not None and (type(v) is not int or v < 1) for v in ranks.values())):
                raise ValueError("Malformed target ranks")
            last.append(None if None in ranks.values() else max(ranks.values()))
        totals[arm] = {f"at_{k}": sum(r is not None and r <= k for r in last) for k in (4, 10, 20)}
        totals[arm]["unmatched"] = last.count(None)
    return totals


def run(repos, cache, *, depth=False):
    if depth:
        reference = json.loads(PRIMARY.read_text())
        summarize(reference)
    rows = []
    for case in CASES:
        project = case["project"]
        parts = fields(*load_issue(case, cache))
        index = Index(snapshot(repos[project], "jinja2" if project == "jinja" else project, case["fix"]))
        if missing := set(case["targets"]) - index.source.keys():
            raise ValueError(f"Missing target definitions: {missing}")
        if depth:
            frozen = reference["rows"][len(rows)]["arms"]
            arms = rank_depth(index, parts, case["targets"], frozen)
        else:
            arms = compare(index, parts)
        rows.append(dict(project=project, issue=case["issue"], arms=arms))
    return dict(protocol=DEPTH if depth else PROTOCOL, rows=rows)


def summarize(report):
    rows = report["rows"]
    if report["protocol"] != PROTOCOL or len(rows) != len(CASES):
        raise ValueError("Incomplete or incompatible run")
    totals = {}
    for arm in ARMS:
        stats = dict(complete=0, any_hit=0, first=0, targets=0, gains=[], losses=[],
                     query_bytes=0, source_bytes=0, extra_bytes=0, groups={})
        for row, case in zip(rows, CASES, strict=True):
            project, number = case["project"], case["issue"]
            if (row["project"], row["issue"]) != (project, number) or set(row["arms"]) != set(ARMS):
                raise ValueError("Wrong trial identity or arms")
            record = row["arms"][arm]
            sources = record["sources"]
            if (len(sources) > 4 or not isinstance(sources, dict) or record["query_bytes"] <= 0
                    or any(type(v) is not int or v <= 0 for v in sources.values())):
                raise ValueError("Invalid context budget")
            targets = set(case["targets"])
            hits = targets.intersection(sources)
            base = targets.intersection(row["arms"]["title"]["sources"])
            stats["first"] += next(iter(sources), None) in targets
            stats["targets"] += len(hits)
            stats["any_hit"] += bool(hits)
            stats["complete"] += hits == targets
            stats["gains"].extend([number, key] for key in sorted(hits - base))
            stats["losses"].extend([number, key] for key in sorted(base - hits))
            stats["query_bytes"] += record["query_bytes"]
            stats["source_bytes"] += sum(sources.values())
            stats["extra_bytes"] += sum(v for key, v in sources.items() if key not in targets)
            for label in (project, "multi" if len(targets) > 1 else "single"):
                group = stats["groups"].setdefault(label, dict(count=0, complete=0))
                group["count"] += 1
                group["complete"] += hits == targets
        totals[arm] = stats
    primary, base = totals["both"], totals["title"]
    advance = (primary["complete"] >= base["complete"] + 2 and not primary["losses"]
               and primary["extra_bytes"] <= 1.25 * base["extra_bytes"])
    return dict(arms=totals, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--depth", type=Path)
    mode.add_argument("--score", type=Path)
    parser.add_argument("--cache", type=Path, help="Local issue JSON directory instead of gh api")
    for project in ("flask", "jinja", "werkzeug"):
        parser.add_argument("--" + project, type=Path)
    args = parser.parse_args()
    if args.score:
        result = json.loads(args.score.read_text())
    else:
        repos = {k: getattr(args, k) for k in ("flask", "jinja", "werkzeug")}
        if not all(repos.values()):
            parser.error("Supply --flask, --jinja and --werkzeug repository paths")
        result = run(repos, args.cache, depth=bool(args.depth))
        with (args.run or args.depth).open("x") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    score = depth_summary if result["protocol"] == DEPTH else summarize
    print(json.dumps(score(result), indent=2))
