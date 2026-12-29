"""Offline symbol navigation comparison. See navigation_protocol.md."""
import argparse
import ast
import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import median
from time import perf_counter

from argo.memory.retrieval import BM25
from benchmarks.click_repair import git

# Package, source number, fix, original title, changed symbols.
CASES = (
    ("flask", 5258, "438edcdf01c392619449a6bdbb18f6cf72ef7bb9",
     "TypeError: Flask.url_for() got multiple values for argument 'self'", ["app.Flask.url_for"]),
    ("flask", 5553, "4995a775df21a206b529403bc30d71795a994fd4",
     "Revisit SERVER_NAME's impact on routing and external URL generation", ["app.Flask.create_url_adapter"]),
    ("flask", 5916, "e82db2ca3a22c9614c1987392c9cfaa8c6ce99ad",
     "`provide_automatic_options` is weird", ["sansio.app.App.add_url_rule"]),
    ("flask", 3358, "980168d08498c00a14ab0f687ffac8cc50edb326",
     "Flask.send_file incorrectly sends blank files", ["helpers.send_file"]),
    ("requests", 7432, "6404f345e562d962abe6700a1c357ec1e7e18232",
     "`prepare_body` stream detection regression", ["models.PreparedRequest.prepare_body"]),
    ("requests", 6586, "3fd309a5c14e4cfbd96bea6c8e71b4958fe090bb",
     "The Content-Length header for string `data` counts Unicode characters in the string "
     "when it should count encoded bytes", ["utils.super_len"]),
    ("requests", 7309, "f0198e6dfc431a2293dc16e1b1e8fcddc910a7f3",
     "Fix malformed value parsing for Content-Type", ["utils._parse_content_type_header"]),
    ("requests", 7671, "411597aec6a58dd07c89e27edfd3c092fc5a9cb8",
     "Fix mishandling of bytes file names in guess_filename",
     ["utils.guess_filename", "models.RequestEncodingMixin._encode_files"]),
)
REPLICATION = (
    ("jinja2", 1921, "2eb4542cbab101910d220229a8f09c94f76c19d1",
     "The `int` filter throws `OverflowError` when the incoming string looks like scientific notation",
     ["filters.do_int"]),
    ("jinja2", 2021, "4936e4d48207c449f7713392e1ae83a1407aec1d",
     "non-deterministic output from compile templates when using tuple unpacking",
     ["compiler.CodeGenerator.pop_assign_tracking"]),
    ("jinja2", 1661, "ed5f76206aa0a1e86ef087a18bc69643b484f029",
     "Add searchpath to TemplateNotFound exception message", ["loaders.FileSystemLoader.get_source"]),
    ("jinja2", 1624, "d05bd3858c3f4990e91201dae058147caf317462",
     "Can't use a test decorated with `@pass_context` in `select`", ["filters.prepare_select_or_reject"]),
    ("werkzeug", 3108, "b913d68db5898c8f3def3c09a653aaf95abe38e5",
     "Response.make_conditional(..., accept_ranges=True) does not send Accept-Ranges header early enough",
     ["wrappers.response.Response._process_range_request", "wrappers.response.Response.make_conditional"]),
    ("werkzeug", 3142, "deab88f61fa57d37d19f83ea438d4bdebb5a743c",
     "`get_host` should allow empty host", ["sansio.utils.get_host"]),
    ("werkzeug", 3121, "23142a3cb5d1b5ba8e9914980934477e0abdc30e",
     "Rule.compile uses non-greedy regex to merge slashes",
     ["routing.matcher.StateMachineMatcher.match", "routing.rules.Rule.compile"]),
    ("werkzeug", 3138, "7d49189baa4f27873ee4698396ad38d85bc6e1a2",
     "WSGIRequestHandler sends 100 Continue twice when client sends Expect: 100-continue",
     ["serving.WSGIRequestHandler.run_wsgi"]),
)
DISTRACTORS = dict(flask="flash", requests="get_environ_proxies", jinja2="clear_caches", werkzeug="parse_list_header")
TRIALS = {
    "db99f59": (3, ("bm25", "graph", "reserved"), CASES),
    "2e8c843": (4, ("bm25", "fourth"), CASES),
    "59136a4": (4, ("bm25", "fourth"), REPLICATION),
}
SYMBOL = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def snapshot(repo, package, fix):
    root = f"src/{package}/"
    paths = git(repo, "ls-tree", "-r", "--name-only", fix + "^", root).splitlines()
    return {p[len(root):-3].replace("/", "."): git(repo, "show", fix + "^:" + p)
            for p in paths if p.endswith(".py")}


def links(module, tree):
    aliases = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level and node.module:
            base = module.split(".")[:-node.level] + [node.module]
            for alias in node.names:
                aliases[alias.asname or alias.name] = ".".join([*base, alias.name])
    return aliases


def direct_calls(module, owner, node, aliases):
    calls = sorted((c for c in ast.walk(node) if isinstance(c, ast.Call)),
                   key=lambda c: (c.lineno, c.col_offset))
    for call in calls:
        f = call.func
        if isinstance(f, ast.Name):
            yield aliases.get(f.id, f"{module}.{f.id}")
        elif (owner and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
              and f.value.id in ("self", "cls")):
            yield f"{module}.{owner}.{f.attr}"


class Index:
    def __init__(self, files):
        self.source = {}
        self.locations = {}
        self.names = defaultdict(list)
        self.callers = defaultdict(list)
        self.callees = {}
        for module, source in sorted(files.items()):
            tree = ast.parse(source)
            lines = source.splitlines(keepends=True)
            aliases = links(module, tree)
            scopes = [("", tree)] + [(n.name, n) for n in tree.body if isinstance(n, ast.ClassDef)]
            for owner, scope in scopes:
                for node in scope.body:
                    if not isinstance(node, FUNCTION):
                        continue
                    key = ".".join(filter(None, (module, owner, node.name)))
                    self.source[key] = "".join(lines[node.lineno-1:node.end_lineno])
                    self.locations[key] = (module, node.lineno)
                    self.callees[key] = list(dict.fromkeys(direct_calls(module, owner, node, aliases)))
        for key in self.source:
            parts = key.split(".")
            for i in range(len(parts)):
                self.names[".".join(parts[i:])].append(key)
            self.callees[key] = [k for k in self.callees[key] if k in self.source]
            for target in self.callees[key]:
                self.callers[target].append(key)
        self.keys = list(self.source)
        self.lexical = BM25([dict(text=s) for s in self.source.values()])

    def roots(self, query):
        roots = []
        for token in SYMBOL.findall(query):
            matches = self.names.get(token) or self.names.get(token.split(".")[-1], [])
            if len(matches) == 1 and matches[0] not in roots:
                roots.append(matches[0])
        return roots

    def search(self, query, arm, limit=3):
        ranked = [self.keys[i] for i, _ in self.lexical.search(query, k=limit)]
        if arm == "bm25":
            return ranked
        roots = self.roots(query)
        neighbors = [k for edges in (self.callees, self.callers) for r in roots for k in edges.get(r, [])]
        prefix = ranked[:limit-1] if arm in ("reserved", "fourth") else []
        return list(dict.fromkeys(prefix + roots + neighbors + ranked))[:limit]


def measure(index, query, arm, targets, limit):
    timings = []
    for _ in range(21):
        start = perf_counter()
        ranked = index.search(query, arm, limit)
        timings.append((perf_counter() - start) * 1000)
    return dict(ranked=ranked, ms=round(median(timings), 4),
                extra_bytes=sum(len(index.source[k].encode()) for k in ranked if k not in targets))


def run(repos, protocol):
    limit, arms, cases = TRIALS[protocol]
    rows = []
    for package, number, fix, title, targets in cases:
        files = snapshot(repos[package], package, fix)
        start = perf_counter()
        index = Index(files)
        build = (perf_counter() - start) * 1000
        distractor = DISTRACTORS[package]
        if not set(targets) <= index.source.keys() or len(index.roots(distractor)) != 1:
            raise ValueError((number, set(targets) - index.source.keys(), index.roots(distractor)))
        if number in (7671, 3108):
            target, caller = targets if number == 7671 else ("http.parse_range_header", targets[0])
            probes = [target in index.callees[caller], caller in index.callers[target]]
        row = dict(number=number, build_ms=round(build, 3), symbols=len(index.source))
        for kind, query in [("original", title), ("misleading", distractor + " " + title)]:
            row[kind] = {arm: measure(index, query, arm, targets, limit) for arm in arms}
        rows.append(row)
    return dict(protocol=protocol, rows=rows, probes=probes)


def summarize(report):
    rows = report["rows"]
    limit, arms, cases = TRIALS[report["protocol"]]
    if ([r["number"] for r in rows] != [c[1] for c in cases]
            or len(report["probes"]) != 2):
        raise ValueError("Incomplete or incompatible navigation run")
    results = {}
    for arm in arms:
        groups = defaultdict(list)
        lost = []
        for row, (_, number, _, title, targets) in zip(rows, cases, strict=True):
            words = re.findall(r"\w+", title)
            named = any(k.split(".")[-1] in words for k in targets)
            for kind in ("original", "misleading"):
                record = row[kind][arm]
                ranked = record["ranked"]
                if len(set(ranked)) != len(ranked) or len(ranked) > limit:
                    raise ValueError("Invalid ranking")
                base = row[kind]["bm25"]["ranked"]
                if arm == "fourth" and ranked[:len(base[:3])] != base[:3]:
                    raise ValueError("Displaced lexical prefix")
                if set(targets).intersection(base).difference(ranked):
                    lost.append([number, kind])
                hit = set(targets).intersection(ranked)
                metrics = dict(top1=bool(hit.intersection(ranked[:1])), any_hit=bool(hit),
                               complete=len(hit) == len(targets), extra_bytes=record["extra_bytes"],
                               ms=record["ms"])
                groups[kind].append(metrics)
                if kind == "original":
                    groups["pr" if number in (7309, 7671) else "issue"].append(metrics)
                    groups["named" if named else "unnamed"].append(metrics)
        summary = {}
        for group, values in groups.items():
            summary[group] = {k: sum(v[k] for v in values) for k in ("top1", "any_hit", "complete", "extra_bytes")}
            summary[group].update(count=len(values), ms=median(v["ms"] for v in values))
        summary["lost"] = lost
        if arm != "bm25":
            original = summary["original"]
            baseline = results["bm25"]["original"]
            summary["advance"] = (original["complete"] >= baseline["complete"] + 2 and not lost
                                  and report["probes"] == [True, True]
                                  and original["extra_bytes"] <= 1.25 * baseline["extra_bytes"]
                                  and max(original["ms"], summary["misleading"]["ms"]) < 50)
        results[arm] = summary
    return dict(limit=limit, arms=results, probes=report["probes"], build_ms=median(r["build_ms"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--flask", type=Path)
    parser.add_argument("--requests", type=Path)
    parser.add_argument("--jinja", type=Path)
    parser.add_argument("--werkzeug", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--fourth", type=Path)
    mode.add_argument("--replicate", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        report = json.loads(args.score.read_text())
    else:
        if args.replicate:
            if not args.jinja or not args.werkzeug:
                parser.error("Supply --jinja and --werkzeug repository paths")
            report = run(dict(jinja2=args.jinja, werkzeug=args.werkzeug), "59136a4")
        else:
            if not args.flask or not args.requests:
                parser.error("Supply --flask and --requests repository paths")
            report = run(dict(flask=args.flask, requests=args.requests), "2e8c843" if args.fourth else "db99f59")
        with (args.run or args.fourth or args.replicate).open("x") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    print(json.dumps(summarize(report), indent=2))
