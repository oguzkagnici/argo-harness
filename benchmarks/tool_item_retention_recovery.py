"""Compare grounded answers with a single optional read of a truncated result's spool."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
from random import Random
import re
import tempfile
from time import monotonic

from argo.config import load_config
from argo.core.types import Message, ToolCall, ToolResult, Usage
from argo.llm.client import LLMClient, LLMError
from argo.tools import files
from argo.tools.base import ToolContext, ToolRegistry
from benchmarks.tool_item_retention_answer import (
    ANSWER_INSTRUCTIONS, CAP, INSTRUCTIONS, MODES, TOOLS, Case, evidence_visible, fixture, grade, render,
)

SEED = 43
TASKS_PER_TOOL = 3
FOLLOWUP_TEMPLATE = (
    ANSWER_INSTRUCTIONS
    + " If the initial output lacks the evidence, use {tool_name} once on the saved output path shown in the "
    "truncation notice, if present. Use the original source in the saved output for the citation."
)
FOLLOWUP = FOLLOWUP_TEMPLATE.format(tool_name="read_file")


def sample_cases(fixtures: list[Case]) -> list[Case]:
    """Sample within each tool using fixture identities only, before rendering either mode."""
    rng = Random(SEED)
    cases = []
    for tool in TOOLS:
        candidates = [case for case in fixtures if case.tool == tool]
        cases.extend(rng.sample(candidates, TASKS_PER_TOOL))
        cases.append(Case(f"{tool}-absent", tool, "Yew", None, None, None, None))
    return cases


async def read_spool(registry: ToolRegistry, initial: ToolResult, call: ToolCall,
                     tool_name: str = "read_file") -> ToolResult:
    args = call.args()
    spool = (initial.truncation or {}).get("spool")
    if call.name != tool_name or not spool or spool not in initial.content or args.get("path") != spool:
        return ToolResult("Only the exact saved output path from the initial result is available.", is_error=True)
    return await registry.execute(call.name, args)


def remove_line_numbers(content: str) -> str:
    # Preserve the underlying record layout when verifying source and quote adjacency.
    return re.sub(r"^ {0,5}\d{1,6} {2}", "", content, flags=re.MULTILINE)


async def evaluate(llm: LLMClient, registry: ToolRegistry, case: Case, initial: ToolResult,
                   enabled: bool, timeout: float, *, tool_name: str = "read_file",
                   followup_instructions: str = FOLLOWUP, second_tool: str | None = None) -> dict:
    started = monotonic()
    usage = Usage()
    messages = [
        Message(role="system", content=followup_instructions if enabled else INSTRUCTIONS),
        Message(role="user", content=f"{case.question}\n\nTool output\n{initial.content}"),
    ]
    calls = 0
    reads = []
    final_evidence = initial.content
    response_model = None
    finish_reason = None
    allowed = [tool_name] if enabled else []
    if enabled and second_tool is not None:
        allowed.append(second_tool)
    try:
        async with asyncio.timeout(timeout):
            for action in [*allowed, None]:
                calls += 1
                response = await llm.collect_stream(messages, tools=registry.schemas({action}) if action else None,
                                                    temperature=0.0, max_tokens=768)
                usage.add(response.usage)
                response_model, finish_reason = response.model, response.finish_reason
                if not response.message.tool_calls or action is None:
                    break
                messages.append(response.message)
                for idx, call in enumerate(response.message.tool_calls):
                    result = (await read_spool(registry, initial, call, action) if idx == 0 else
                              ToolResult("Only one follow-up call is allowed per response.", is_error=True))
                    if not result.is_error:
                        excerpt = remove_line_numbers(result.content) if call.name == "read_file" else result.content
                        final_evidence += "\n\n" + excerpt
                    read = {"tool": call.name, "success": not result.is_error,
                            "output_chars": len(result.content)}
                    if not result.is_error and isinstance(term := call.args().get("term"), str):
                        read["term"] = term
                    reads.append(read)
                    messages.append(Message(role="tool", tool_call_id=call.id, name=call.name,
                                            content=result.content))
            scored = grade(case, final_evidence, response.message.content or "")
            if scored["status"] == "invalid_response":
                scored["raw_reply"] = response.message.content
    except TimeoutError:
        scored = {"status": "timeout"}
    except LLMError as exc:
        scored = {"status": "provider_error", "http_status": exc.status}

    visible_before = evidence_visible(case, initial.content)
    visible_after = evidence_visible(case, final_evidence)
    return {
        **scored,
        "initial_evidence_visible": visible_before,
        "final_evidence_visible": visible_after,
        "recovered_answer": not visible_before and visible_after and scored.get("grounded_answer", False),
        "initial_output_chars": len(initial.content),
        "provider_calls": calls,
        "followup_calls": reads,
        "usage": usage.as_dict(),
        "response_model": response_model,
        "finish_reason": finish_reason,
        "seconds": round(monotonic() - started, 3),
    }


async def run(timeout: float, concurrency: int, prepare: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="argo-retention-recovery-") as directory:
        root = Path(directory)
        cfg = load_config({"workspace": root, "data_dir": root / "data"})
        fixtures, search_rows = fixture(root)
        cases = sample_cases(fixtures)
        outputs = await render(cfg, search_rows)
        result = {
            "benchmark": "tool-item-retention-recovery",
            "schema_version": 1,
            "model": cfg.provider.model,
            "sampling_seed": SEED,
            "configured_cap_chars": CAP,
            "timeout_seconds_per_trial": timeout,
            "concurrency": concurrency,
            "manifest": [
                {**asdict(case), "question": case.question,
                 "initial_evidence_visible": {
                     mode: evidence_visible(case, outputs[mode][case.tool].content) for mode in MODES
                 }}
                for case in cases
            ],
        }
        if prepare:
            return result
        registry = ToolRegistry(ToolContext(cfg), allow={"read_file"})
        files.register(registry)
        trials = []
        for idx, case in enumerate(cases):
            modes = MODES if idx % 2 == 0 else MODES[::-1]
            followups = (False, True) if idx % 4 < 2 else (True, False)
            trials.extend((case, mode, enabled) for enabled in followups for mode in modes)

        async with LLMClient(cfg) as llm:
            async def trial(case: Case, mode: str, enabled: bool) -> dict:
                row = await evaluate(llm, registry, case, outputs[mode][case.tool], enabled, timeout)
                return {"case": case.name, "mode": mode, "followup_enabled": enabled, **row}

            rows = []
            for start in range(0, len(trials), concurrency):
                rows.extend(await asyncio.gather(*(trial(*args) for args in trials[start:start + concurrency])))
        return {**result, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=140)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--prepare", action="store_true", help="Print the offline manifest without provider calls")
    args = parser.parse_args()
    if args.timeout <= 0 or args.concurrency <= 0:
        parser.error("timeout and concurrency must be positive")
    print(json.dumps(asyncio.run(run(args.timeout, args.concurrency, args.prepare)), indent=2))


if __name__ == "__main__":
    main()
