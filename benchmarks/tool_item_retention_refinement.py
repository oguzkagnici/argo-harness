"""Compare narrower retry, read fallback, and full read on two saved-output fixtures."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import tempfile

from argo.config import load_config
from argo.llm.client import LLMClient
from argo.tools import files
from argo.tools.base import ToolContext, ToolRegistry
from benchmarks.tool_item_retention_answer import ANSWER_INSTRUCTIONS, CAP, Case, evidence_visible, render
from benchmarks.tool_item_retention_lookup import LOOKUP_CAP, LOOKUP_TOOL, build_register, register_lookup, stress_fixture
from benchmarks.tool_item_retention_recovery import FOLLOWUP, evaluate

LOOKUP_FIRST = (
    ANSWER_INSTRUCTIONS
    + " If the initial output lacks evidence, use lookup_saved_output on the saved output path shown in "
    "the truncation notice. Search for a short literal term and use the original source for the citation."
)
ARMS = {
    "full_read": ("read_file", None, FOLLOWUP),
    "narrower_retry": (LOOKUP_TOOL, LOOKUP_TOOL, LOOKUP_FIRST
                       + " If the first excerpt is insufficient, try one more lookup with a different, more specific term "
                         "using distinguishing details such as a release, wave, or record status."),
    "full_read_fallback": (LOOKUP_TOOL, "read_file", LOOKUP_FIRST
                           + " If the first excerpt is insufficient, use read_file once on the same saved output path."),
}


def heldout_fixture(root: Path) -> tuple[list[Case], list[dict[str, str]]]:
    records = [
        ("Crescent for zone West", None),
        ("Vireo in milestone Bronze", "AC-12673"),
        ("Crescent for zone West", None),
        ("Vireo in milestone Silver", "AC-82941"),
        ("Crescent for zone West", None),
        ("Vireo in milestone Gold", "AC-54173"),
        ("Crescent for zone West", None),
        ("Vireo in milestone Copper", "AC-36974"),
        ("Transit in batch East", "AC-85062"),
        ("Transit in batch North", "AC-71532"),
        ("Bay", "AC-57239"),
        ("Swift", "AC-27054"),
        ("Vireo in milestone Platinum", "AC-94081"),
        ("Harbor", "AC-14238"),
        ("Transit in batch South", "AC-61548"),
        ("Crescent for zone West", "AC-79462"),
        ("Perch", "AC-50892"),
        ("Coral", "AC-67935"),
    ]
    targets = {
        13: ("grep-milestone", "grep_files"),
        15: ("grep-batch", "grep_files"),
        16: ("web-pending-decoys", "web_search"),
    }
    return build_register(root, records, targets, "Vireo in milestone Nickel")


async def run(timeout: float, concurrency: int, prepare: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="argo-retention-refinement-") as directory:
        root = Path(directory)
        trials = []
        manifest = []
        for label, fixture in (("stress", stress_fixture), ("heldout", heldout_fixture)):
            workspace = root / label
            workspace.mkdir()
            cfg = load_config({"workspace": workspace, "data_dir": workspace / "data"})
            cases, search_rows = fixture(workspace)
            outputs = (await render(cfg, search_rows))["whole_items"]
            registry = ToolRegistry(ToolContext(cfg), allow={LOOKUP_TOOL, "read_file"})
            files.register(registry)
            register_lookup(registry)
            for idx, case in enumerate(cases, len(manifest)):
                initial = outputs[case.tool]
                spool = (initial.truncation or {}).get("spool")
                if evidence_visible(case, initial.content) or not spool or spool not in initial.content:
                    raise ValueError(f"Expected missing initial evidence and a visible spool path for {case.name}")
                manifest.append({"fixture": label, **asdict(case), "question": case.question})
                orders = tuple(ARMS)
                shift = idx % len(orders)
                trials.extend((label, case, initial, registry, mode) for mode in orders[shift:] + orders[:shift])
        report = {
            "benchmark": "tool-item-retention-refinement",
            "schema_version": 1,
            "model": cfg.provider.model,
            "initial_cap_chars": CAP,
            "lookup_cap_chars": LOOKUP_CAP,
            "timeout_seconds_per_trial": timeout,
            "concurrency": concurrency,
            "manifest": manifest,
        }
        if prepare:
            return report

        rows = []
        async with LLMClient(cfg) as llm:
            async def trial(label, case, initial, registry, mode):
                first, second, instructions = ARMS[mode]
                row = await evaluate(llm, registry, case, initial, True, timeout, tool_name=first,
                                     second_tool=second, followup_instructions=instructions)
                return {"fixture": label, "case": case.name, "mode": mode, **row}

            for start in range(0, len(trials), concurrency):
                rows.extend(await asyncio.gather(*(trial(*args) for args in trials[start:start + concurrency])))
        return {**report, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=210)
    parser.add_argument("--concurrency", type=int, default=6)
    parser.add_argument("--prepare", action="store_true", help="Print the offline manifest without provider calls")
    args = parser.parse_args()
    if args.timeout <= 0 or args.concurrency <= 0:
        parser.error("timeout and concurrency must be positive")
    print(json.dumps(asyncio.run(run(args.timeout, args.concurrency, args.prepare)), indent=2))


if __name__ == "__main__":
    main()
