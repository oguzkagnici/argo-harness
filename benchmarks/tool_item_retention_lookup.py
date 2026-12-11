"""Compare a bounded literal lookup with a full read of saved tool output."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import tempfile

from argo.config import load_config
from argo.core.security import wrap_untrusted
from argo.core.types import ToolResult
from argo.llm.client import LLMClient
from argo.tools import files
from argo.tools.base import ToolContext, ToolRegistry
from benchmarks.tool_item_retention_answer import CAP, Case, evidence_visible, fixture, render
from benchmarks.tool_item_retention_recovery import FOLLOWUP, FOLLOWUP_TEMPLATE, SEED, evaluate, sample_cases

LOOKUP_TOOL = "lookup_saved_output"
LOOKUP_CAP = 1_600
CONTEXT_LINES = 2
MAX_MATCHES = 3
MODES = ("full_read", "focused_lookup")
LOOKUP_INSTRUCTIONS = FOLLOWUP_TEMPLATE.format(tool_name=LOOKUP_TOOL) + (
    " Use a short literal search term from the question."
)
# Freeze the queries and their expected evidence before testing the model's own query choice.
STRESS_TERMS = {
    "grep-unique": (("Oriole", True),),
    "grep-ambiguous": (("Meridian", False), ("Meridian in release Delta", True)),
    "web-late": (("Helix in stage Blue", False), ("approval code for Helix in stage Blue", True)),
    "web-ambiguous": (("Juniper", False), ("Juniper in wave Nine", True)),
    "web-absent": (("Meridian in release Omega", False),),
}


def stress_fixture(root: Path) -> tuple[list[Case], list[dict[str, str]]]:
    records = [
        ("Meridian in release Alpha", "AC-13796"),
        ("Meridian in release Beta", "AC-64281"),
        ("Meridian in release Gamma", "AC-89144"),
        ("Meridian in release Sigma", "AC-50724"),
        ("Helix in stage Blue", None),
        ("Helix in stage Blue", None),
        ("Helix in stage Blue", None),
        ("Helix in stage Blue", None),
        ("Juniper in wave One", "AC-74536"),
        ("Juniper in wave Five", "AC-21038"),
        ("Juniper in wave Seven", "AC-82493"),
        ("Oriole", "AC-35881"),
        ("Tern", "AC-74920"),
        ("Meridian in release Delta", "AC-96953"),
        ("Helix in stage Blue", "AC-27489"),
        ("Juniper in wave Nine", "AC-64802"),
        ("Teal", "AC-81176"),
        ("Wren", "AC-52279"),
    ]
    targets = {
        12: ("grep-unique", "grep_files"),
        14: ("grep-ambiguous", "grep_files"),
        15: ("web-late", "web_search"),
        16: ("web-ambiguous", "web_search"),
    }
    return build_register(root, records, targets, "Meridian in release Omega")


def build_register(root: Path, records: list[tuple[str, str | None]],
                   targets: dict[int, tuple[str, str]], absent_project: str) -> tuple[list[Case], list[dict[str, str]]]:
    cases = []
    search_rows = []
    grep_lines = []
    for idx, (project, answer) in enumerate(records, 1):
        quote = (f"The approval code for {project} is {answer}." if answer
                 else "This request is pending review.")
        snippet = f"Register entry for {project}. " + "Received and filed by the review board. " * 4 + quote
        url = f"https://example.org/approval-register/record-{idx:02d}"
        search_rows.append({"title": f"Project {project}", "url": url, "snippet": snippet})
        grep_lines.append(snippet)
        if idx in targets:
            name, tool = targets[idx]
            if tool == "grep_files":
                source = f"register.txt:{idx}"
                evidence = f"{source}: {snippet}"
            else:
                source = url
                evidence = f"{source}\n    {snippet}"
            cases.append(Case(name, tool, project, answer, source, quote, evidence))
    cases.append(Case("web-absent", "web_search", absent_project, None, None, None, None))
    (root / "register.txt").write_text("\n".join(grep_lines) + "\n", encoding="utf-8")
    return cases, search_rows


def lookup_saved_output(ctx: ToolContext, path: str, term: str) -> ToolResult:
    """Return bounded excerpts with neighboring lines for citations."""
    term = term.strip()
    if not 1 <= len(term) <= 80 or "\n" in term or "\r" in term:
        return ToolResult("Provide a single-line literal search term of up to 80 characters.", is_error=True)
    try:
        lines = ctx.resolve(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return ToolResult("Could not read the saved output.", is_error=True)

    lines = [line for line in lines if line not in ("<<<BEGIN_UNTRUSTED>>>", "<<<END_UNTRUSTED>>>")]
    needle = term.casefold()
    matches = [idx for idx, line in enumerate(lines) if needle in line.casefold()]
    windows: list[tuple[int, int]] = []
    for idx in matches[:MAX_MATCHES]:
        start, end = max(0, idx - CONTEXT_LINES), min(len(lines), idx + CONTEXT_LINES + 1)
        if windows and start <= windows[-1][1]:
            windows[-1] = (windows[-1][0], end)
        else:
            windows.append((start, end))
    header = f"{len(matches)} matching line(s). Up to {MAX_MATCHES} matches with context."
    notice = "\n[Some matching excerpts exceeded the character cap.]"
    content = wrap_untrusted(header, "saved tool output", "excerpts")
    budget = LOOKUP_CAP - len(content) - len(notice)
    kept = []
    for start, end in windows:
        entry = "\n\n" + "\n".join(lines[start:end])
        if len(entry) <= budget:
            kept.append(entry)
            budget -= len(entry)
    content = wrap_untrusted(header + "".join(kept), "saved tool output", "excerpts")
    if len(kept) < len(windows):
        content += notice
    return ToolResult(content, metadata={"matching_lines": len(matches), "omitted_excerpts": len(windows) - len(kept)})


def register_lookup(registry: ToolRegistry) -> None:
    registry.add(LOOKUP_TOOL, "Find a literal term in saved tool output and return nearby lines.",
                 {"type": "object", "required": ["path", "term"],
                  "properties": {"path": {"type": "string"}, "term": {"type": "string"}}},
                 lookup_saved_output, read_only=True, max_output=LOOKUP_CAP)


async def run(timeout: float, concurrency: int, prepare: bool, suite: str = "pilot") -> dict:
    with tempfile.TemporaryDirectory(prefix="argo-retention-lookup-") as directory:
        root = Path(directory)
        cfg = load_config({"workspace": root, "data_dir": root / "data"})
        if suite == "stress":
            cases, search_rows = stress_fixture(root)
        else:
            fixtures, search_rows = fixture(root)
            cases = sample_cases(fixtures)
        outputs = (await render(cfg, search_rows))["whole_items"]
        report = {
            "benchmark": "tool-item-retention-lookup",
            "schema_version": 1,
            "model": cfg.provider.model,
            "suite": suite,
            "initial_retention": "whole_items",
            "initial_cap_chars": CAP,
            "lookup_cap_chars": LOOKUP_CAP,
            "lookup_context_lines": CONTEXT_LINES,
            "lookup_max_matching_lines": MAX_MATCHES,
            "timeout_seconds_per_trial": timeout,
            "concurrency": concurrency,
            "manifest": [{**asdict(case), "question": case.question,
                          "initial_evidence_visible": evidence_visible(case, outputs[case.tool].content)}
                         for case in cases],
        }
        if suite == "stress":
            replay = []
            ctx = ToolContext(cfg)
            for case in cases:
                initial = outputs[case.tool]
                spool = (initial.truncation or {}).get("spool")
                if evidence_visible(case, initial.content) or not spool or spool not in initial.content:
                    raise ValueError(f"Stress case does not require a saved output lookup: {case.name}")
                for term, expected in STRESS_TERMS[case.name]:
                    result = lookup_saved_output(ctx, spool, term)
                    visible = evidence_visible(case, result.content)
                    if result.is_error or visible != expected:
                        raise ValueError(f"Stress lookup exposure changed: {case.name}, {term!r}")
                    replay.append({"case": case.name, "term": term, "evidence_visible": visible,
                                   "output_chars": len(result.content), **result.metadata})
            report["fixed_query_replay"] = replay
        else:
            report["sampling_seed"] = SEED
        if prepare:
            return report

        reader = ToolRegistry(ToolContext(cfg), allow={"read_file"})
        files.register(reader)
        lookup = ToolRegistry(ToolContext(cfg), allow={LOOKUP_TOOL})
        register_lookup(lookup)
        settings = {
            "full_read": (reader, "read_file", FOLLOWUP),
            "focused_lookup": (lookup, LOOKUP_TOOL, LOOKUP_INSTRUCTIONS),
        }
        trials = [(case, mode) for idx, case in enumerate(cases)
                  for mode in (MODES if idx % 2 == 0 else MODES[::-1])]
        rows = []
        async with LLMClient(cfg) as llm:
            async def trial(case: Case, mode: str) -> dict:
                registry, tool_name, instructions = settings[mode]
                row = await evaluate(llm, registry, case, outputs[case.tool], True, timeout,
                                     tool_name=tool_name, followup_instructions=instructions)
                return {"case": case.name, "mode": mode, **row}

            for start in range(0, len(trials), concurrency):
                rows.extend(await asyncio.gather(*(trial(*args) for args in trials[start:start + concurrency])))
        return {**report, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=150)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--suite", choices=("pilot", "stress"), default="pilot")
    parser.add_argument("--prepare", action="store_true", help="Print the offline manifest without provider calls")
    args = parser.parse_args()
    if args.timeout <= 0 or args.concurrency <= 0:
        parser.error("timeout and concurrency must be positive")
    print(json.dumps(asyncio.run(run(args.timeout, args.concurrency, args.prepare, args.suite)), indent=2))


if __name__ == "__main__":
    main()
