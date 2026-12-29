"""Paired historical Click regressions. See click_protocol.md."""
import argparse
import ast
import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
from textwrap import dedent, indent

from benchmarks.paired_repair import grade, proposal
from benchmarks.shared_review import ask, run


@dataclass(frozen=True)
class Issue:
    revision: str
    module: str
    symbols: tuple
    test: str
    request: str
    visible: str


ISSUES = {
    "help": Issue("f67c2bb6c2f055c1c7a57cd46c3697fc26a7742e", "utils",
                  ("_make_default_short_help",), "test_utils/test_make_default_short_help",
                  "Keep abbreviations before lowercase words. End sentences before uppercase or digits. "
                  "Respect the width without splitting words. Keep the entire ellipsis even at tiny widths.",
                  """from click.utils import _make_default_short_help as short
def test_help():
    assert short('Choose vs. another option.') == 'Choose vs. another option.'
    assert short('enormous', 2) == '...'
"""),
    "sentinel": Issue("f58ca3e81424a35626c8a475eb59ab95589008ce", "_utils", ("Sentinel",),
                      "test_utils/test_sentinel", "Preserve member identity across copy, deepcopy and pickle.",
                      """import copy
from click._utils import Sentinel
def test_identity():
    assert copy.deepcopy(Sentinel.UNSET) is Sentinel.UNSET
    import pickle
    assert pickle.loads(pickle.dumps(Sentinel.UNSET)) is Sentinel.UNSET
"""),
    "color": Issue("07c909f23f0f83b5ca137c167b9a134d66201f67", "termui", ("_interpret_color", "style"),
                   "test_utils/test_style", "Support explicit color index 0. Validate fg/bg names, 0-255 "
                   "indices and RGB triples. Reject invalid values with ValueError containing Unknown color. "
                   "Preserve other styling. _ansi_colors maps valid names to ANSI numbers.",
                   r"""import click
import pytest
def test_color():
    assert click.style('a', fg=0).startswith('\x1b[38;5;0m')
    with pytest.raises(ValueError, match='Unknown color'):
        click.style('a', bg=True)
"""),
    "metavar": Issue("762c97eef7c1b3779678992f26a553a2a8c80793", "core", ("Argument.make_metavar",), "test_basic",
                     "Avoid double brackets on optional and variadic arguments whose types "
                     "already supply bracketed metavars, including Choice and DateTime.",
                     """import click
def test_argument():
    arg = click.Argument(['x'], type=click.Choice(['x', 'y']), required=False)
    assert arg.make_metavar(click.Context(click.Command('demo'))) == '[x|y]'
"""),
}
PAIRS = [("help", "sentinel"), ("color", "metavar")]


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args]).decode()


def definitions(source, symbols):
    tree = ast.parse(source)
    nodes = []
    for symbol in symbols:
        node = tree
        for part in symbol.split("."):
            node = next(child for child in node.body if getattr(child, "name", None) == part)
        nodes.append(node)
    return nodes


def fixture(repo, issue):
    rev = issue.revision
    parent = rev + "^"
    paths = git(repo, "ls-tree", "-r", "--name-only", parent, "src/click").splitlines()
    files = {path[4:]: git(repo, "show", parent + ":" + path) for path in paths if path.endswith(".py")}
    files["tests/test_visible.py"] = issue.visible
    files["tests/conftest.py"] = git(repo, "show", parent + ":tests/conftest.py")
    hidden = {"tests/test_upstream.py": git(repo, "show", rev + ":tests/" + issue.test + ".py")}
    path = f"click/{issue.module}.py"
    source = files[path].splitlines(keepends=True)
    nodes = definitions(files[path], issue.symbols)
    start, end = nodes[0].lineno-1, nodes[-1].end_lineno
    code = dedent("".join(source[start:end]))
    if issue.module == "termui":
        # Keep the long style manual out of the generated replacement.
        doc = nodes[-1].body[0]
        code = code.replace(ast.get_source_segment(files[path], doc), '"""Style text."""')
    context = dict(request=issue.request, file=path, code=code, visible=issue.visible)

    def evaluate(answer):
        replacement = indent(dedent(answer), " " * nodes[0].col_offset)
        patched = "".join(source[:start]) + replacement + "\n" + "".join(source[end:])
        return grade(files, hidden, {path: patched})

    original = grade(files, hidden, {})
    fixed_source = git(repo, "show", rev + ":src/" + path)
    fixed = evaluate("\n\n".join(ast.get_source_segment(fixed_source, node)
                                 for node in definitions(fixed_source, issue.symbols)))
    upstream = grade(files | {"tests/test_visible.py": hidden["tests/test_upstream.py"]}, {}, {})
    if upstream["visible"]:
        raise RuntimeError(f"{path}: upstream tests did not detect original bug")
    if any(original.values()) or not all(fixed.values()):
        raise RuntimeError(f"{path}: {original=} {fixed=}")
    return context, evaluate


def prompt(context, keys, previous=None):
    text = ("Fix these independent Click bugs. Return only a JSON object mapping each requested key "
            "to the complete replacement Python snippet as a string. Retain all definitions shown, "
            "use top-level indentation even for methods. Module imports exist. No markdown.\n"
            + json.dumps(context) + "\nRequested keys: " + json.dumps(keys))
    if previous:
        text += "\nThis previous answer failed its visible check. Correct it:\n" + json.dumps(previous)
    return text


async def trial(client, fixtures, pair, reverse):
    contexts = {k: fixtures[k][0] for k in pair}
    row = dict(case="+".join(pair), reverse=reverse, calls={}, scores={})
    order = ["single", "full", "scoped"]
    for arm in reversed(order) if reverse else order:
        requests = [list(pair)] if arm == "single" else [[k] for k in pair]

        async def generate(keys, previous=None):
            context = contexts if arm == "full" else {k: contexts[k] for k in keys}
            call, value = await ask(client, prompt(context, keys, previous), 1200 * len(keys))
            patch = proposal(value, keys)
            call["format_ok"] = patch is not None
            return call, patch or {}

        replies = await asyncio.gather(*(generate(keys) for keys in requests))
        row["calls"][arm] = [c for c, _ in replies]
        if any("error" in c for c, _ in replies):
            return dict(row, incomplete=True)
        patches = {k: v for _, values in replies for k, v in values.items()}
        scores = row["scores"][arm] = {k: fixtures[k][1](patches[k]) if k in patches else None for k in pair}
        if arm == "single":
            revised = row["scores"]["conditional"] = scores.copy()
            row["calls"]["retry"] = []
            for k in pair:
                if scores[k] is None or scores[k]["visible"]:
                    continue
                await asyncio.sleep(6)
                call, patch = await generate([k], {k: patches[k]})
                row["calls"]["retry"].append(dict(call, key=k))
                if "error" in call:
                    return dict(row, incomplete=True)
                revised[k] = fixtures[k][1](patch[k]) if patch else None
        await asyncio.sleep(6)
    return row


async def pilot(client, save, repo):
    fixtures = {k: fixture(repo, issue) for k, issue in ISSUES.items()}
    for reverse in (False, True):
        for pair in PAIRS:
            row = await trial(client, fixtures, pair, reverse)
            save(row)
            if row.get("incomplete"):
                return


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--click", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--live", type=Path)
    args = parser.parse_args()
    if args.check:
        for name, issue in ISSUES.items():
            fixture(args.click, issue)
            print(name, "controls passed")
    else:
        asyncio.run(run(args.live, lambda client, save: pilot(client, save, args.click), protocol="c57a8d7"))
