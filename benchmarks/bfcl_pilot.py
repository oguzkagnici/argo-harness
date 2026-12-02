"""Run a fixed Python BFCL v4 pilot through Argo and the direct provider client.

Supply a checkout of the pinned Gorilla revision. Only local fixture tools are
registered, and the upstream AST checker grades the first native tool batch.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config
from argo.core.agent import Agent
from argo.core.prompts import build_system_prompt
from argo.core.types import Message, ToolCall, ToolResult, Usage
from argo.llm.client import LLMClient, LLMError
from argo.tools.base import ToolRegistry

REVISION = "6ea57973c7a6097fd7c5915698c54c17c5b1b6c8"
CASE_IDS = {
    "simple_python": ("simple_python_0", "simple_python_1"),
    "parallel": ("parallel_1", "parallel_7"),
    "irrelevance": ("irrelevance_0", "irrelevance_1"),
}
FIXTURE_OUTPUT = "Fixture call recorded. The benchmark supplies no computed result."


def read_jsonl(path):
    with path.open(encoding="utf-8") as source:
        records = (json.loads(line) for line in source if line.strip())
        return {record["id"]: record for record in records}


def load_suite(checkout):
    revision = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"Expected BFCL revision {REVISION}, got {revision}")
    base = checkout / "berkeley-function-call-leaderboard"
    data = base / "bfcl_eval" / "data"
    cases = []
    for category, ids in CASE_IDS.items():
        filename = f"BFCL_v4_{category}.json"
        questions = read_jsonl(data / filename)
        answers = {} if category == "irrelevance" else read_jsonl(data / "possible_answer" / filename)
        for case_id in ids:
            expected = [] if category == "irrelevance" else answers[case_id]["ground_truth"]
            cases.append((category, questions[case_id], expected))

    # The AST checker imports the registry of inference SDKs only for dotted-name
    # conversion. We map native aliases back to the original names before scoring.
    registry = ModuleType("bfcl_eval.constants.model_config")
    registry.MODEL_CONFIG_MAPPING = {"argo-pilot": SimpleNamespace(underscore_to_dot=False)}
    sys.path.insert(0, str(base))
    try:
        with patch.dict(sys.modules, {registry.__name__: registry}):
            checker = import_module("bfcl_eval.eval_checker.ast_eval.ast_checker")
    finally:
        sys.path.remove(str(base))
    return cases, checker


def json_schema(value):
    if isinstance(value, list):
        return [json_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    schema = {key: json_schema(item) for key, item in value.items()}
    if schema.get("type") == "dict":
        schema["type"] = "object"
    elif schema.get("type") == "float":
        schema["type"] = "number"
    return schema


class FixtureAgent(Agent):
    functions = ()

    def _build_registry(self):
        registry = ToolRegistry(self.tool_ctx)

        async def record(_context, **_arguments):
            return ToolResult(FIXTURE_OUTPUT)

        for function in self.functions:
            registry.add(function["name"], function["description"], function["parameters"],
                         record, read_only=True, parallel_safe=True)
        self.tool_ctx.extra["registry"] = registry
        return registry


async def direct(llm, task, functions, usage, calls):
    messages = [Message(role="user", content=task)]
    tools = [{"type": "function", "function": function} for function in functions]
    for turn in range(2):
        reply = await llm.collect_stream(messages, tools)
        usage.add(reply.usage)
        if turn == 0:
            calls.extend(reply.message.tool_calls)
        if not reply.message.tool_calls:
            return "final" if reply.message.content and reply.finish_reason == "stop" else reply.finish_reason
        messages.append(reply.message)
        messages.extend(Message(role="tool", tool_call_id=call.id, name=call.name,
                                content=FIXTURE_OUTPUT) for call in reply.message.tool_calls)
    return "max_iterations"


def grade(checker, category, definitions, expected, aliases, calls):
    if category == "irrelevance":
        return not calls
    decoded = []
    for call in calls:
        try:
            params = json.loads(call.arguments)
        except (json.JSONDecodeError, TypeError):
            return False
        if call.name not in aliases or not isinstance(params, dict):
            return False
        decoded.append({aliases[call.name]: params})
    return checker.ast_checker(definitions, decoded, deepcopy(expected), checker.Language.PYTHON,
                               category, "argo-pilot")["valid"]


def case_functions(case):
    functions, aliases = [], {}
    for definition in case["function"]:
        function = json_schema(definition)
        alias = definition["name"].replace(".", "__")
        aliases[alias] = function["name"]
        function["name"] = alias
        functions.append(function)
    return functions, aliases


async def run_arm(checker, category, case, expected, arm, timeout):
    functions, aliases = case_functions(case)
    task = case["question"][0][0]["content"]
    calls, usage = [], Usage()
    observed = False
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="argo-bfcl-") as tmp:
        cfg = load_config({"workspace": tmp, "data_dir": tmp, "wire_api": "chat"})
        cfg.models.embedding_model = ""
        cfg.models.max_output_tokens = 1500
        cfg.models.temperature = 0.0
        cfg.review_policy = cfg.router_policy = "off"
        cfg.compaction_enabled = False
        async with LLMClient(cfg) as llm:
            agent = None
            try:
                async with asyncio.timeout(timeout):
                    if arm == "direct":
                        status = await direct(llm, task, functions, usage, calls)
                    else:
                        agent = FixtureAgent(cfg, llm=llm, max_iterations=2, mcp_servers=[])
                        agent.functions = functions
                        async with agent:
                            result = await agent.run(task, stream=True)
                        status = result.stop_reason
                        if status == "final" and result.output == "(no final answer)":
                            status = "empty"
                observed = arm == "direct"
            except TimeoutError:
                status = "timeout"
            except LLMError as exc:
                status = f"http_{exc.status}" if exc.status else "provider_error"
            if agent is not None:
                first = next((msg for msg in agent.messages if msg.role == "assistant"), None)
                observed = first is not None
                calls = first.tool_calls if first else []
                usage = agent.last_usage
            elif calls or usage.total_tokens:
                observed = True
    return {
        "id": case["id"], "category": category, "arm": arm, "status": status,
        "correct": grade(checker, category, deepcopy(case["function"]), expected, aliases, calls) if observed else None,
        "calls": [{"name": call.name, "arguments": call.arguments} for call in calls],
        "usage": usage.as_dict(), "seconds": round(time.monotonic() - started, 2),
    }


def replay_messages(task, calls):
    return [
        Message(role="user", content=task),
        Message(role="assistant", tool_calls=calls),
        *(Message(role="tool", tool_call_id=call.id, name=call.name, content=FIXTURE_OUTPUT) for call in calls),
    ]


async def replay_arm(llm, messages, tools, timeout):
    started = time.monotonic()
    first_delta = first_text = None

    async def observe(delta):
        nonlocal first_delta, first_text
        elapsed = round(time.monotonic() - started, 2)
        if first_delta is None:
            first_delta = elapsed
        if first_text is None and delta.text:
            first_text = elapsed

    usage = Usage()
    try:
        async with asyncio.timeout(timeout):
            response = await llm.collect_stream(messages, tools, on_delta=observe)
        usage = response.usage
        if response.message.tool_calls:
            status = "additional_tool_calls"
        elif response.finish_reason == "stop":
            status = "final" if (response.message.content or "").strip() else "empty"
        else:
            status = response.finish_reason
    except TimeoutError:
        status = "timeout"
    except LLMError as exc:
        status = f"http_{exc.status}" if exc.status else "provider_error"

    return {"status": status, "seconds": round(time.monotonic() - started, 2),
            "first_delta_seconds": first_delta, "first_text_seconds": first_text, "usage": usage.as_dict()}


async def replay(args, cases, checker):
    source = json.loads(args.replay.read_text())
    cfg = load_config({"wire_api": "chat"})
    cfg.models.max_output_tokens = 1500
    cfg.models.temperature = 0
    if source["dataset_revision"] != REVISION or source["model"] != cfg.provider.model:
        raise ValueError("Replay source must match the pinned BFCL revision and configured model")
    if args.result.resolve() == args.replay.resolve():
        raise ValueError("Replay output must differ from its input")
    fixtures = {row["id"]: row for row in source["rows"] if row["arm"] == "direct" and row["correct"]}
    report = {"benchmark": "bfcl-v4-parallel-followup-replay", "dataset_revision": REVISION,
              "source": args.replay.name, "model": cfg.provider.model, "timeout": args.timeout, "rows": []}
    args.result.parent.mkdir(parents=True, exist_ok=True)
    async with LLMClient(cfg) as llm:
        prefix = Message(role="system", content=build_system_prompt(cfg))
        for index, (_, case, expected) in enumerate(item for item in cases if item[0] == "parallel"):
            functions, aliases = case_functions(case)
            fixture = fixtures[case["id"]]
            calls = [ToolCall(id=f"call_{n}", **call) for n, call in enumerate(fixture["calls"], 1)]
            if not grade(checker, "parallel", deepcopy(case["function"]), expected, aliases, calls):
                raise ValueError(f"Invalid replay fixture for {case['id']}")
            messages = replay_messages(case["question"][0][0]["content"], calls)
            tools = [{"type": "function", "function": function} for function in functions]
            arms = ("direct", "argo_prefix") if index % 2 == 0 else ("argo_prefix", "direct")
            for arm in arms:
                history = [prefix, *messages] if arm == "argo_prefix" else messages
                row = {"id": case["id"], "arm": arm} | await replay_arm(llm, history, tools, args.timeout)
                report["rows"].append(row)
                args.result.write_text(json.dumps(report, indent=2) + "\n")
                print(row["id"], arm, row["status"], row["seconds"], flush=True)


async def main(args):
    cases, checker = load_suite(args.checkout)
    # Validate the upstream integration against its own accepted arguments before
    # spending provider quota. Cover both keyed and parallel checker paths.
    for category, case, expected in cases:
        if expected:
            decoded = [{name: {key: variants[0] for key, variants in parameters.items() if variants[0] != ""}
                        for name, parameters in item.items()} for item in expected]
            assert checker.ast_checker(deepcopy(case["function"]), decoded, deepcopy(expected),
                                       checker.Language.PYTHON, category, "argo-pilot")["valid"], case["id"]
    if args.self_check:
        print("Verified the six case IDs and accepted reference calls with the pinned BFCL checker.")
        return
    if args.replay:
        await replay(args, cases, checker)
        return
    report = {"benchmark": "bfcl-v4-single-turn-pilot", "dataset_revision": REVISION,
              "model": load_config().provider.model, "case_ids": CASE_IDS, "timeout": args.timeout, "rows": []}
    args.result.parent.mkdir(parents=True, exist_ok=True)
    for index, (category, case, expected) in enumerate(cases):
        arms = ("direct", "argo") if index % 2 == 0 else ("argo", "direct")
        for arm in arms:
            row = await run_arm(checker, category, case, expected, arm, args.timeout)
            report["rows"].append(row)
            args.result.write_text(json.dumps(report, indent=2) + "\n")
            print(row["id"], arm, row["correct"], row["status"], row["seconds"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--result", type=Path)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--replay", type=Path, help="replay parallel calls from an existing pilot result")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.result is None:
        name = "bfcl_parallel_replay.json" if args.replay else "bfcl_pilot.json"
        args.result = ROOT / "benchmarks" / "results" / name
    asyncio.run(main(args))
