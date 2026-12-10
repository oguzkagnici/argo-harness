"""Matched multi-turn tool-trace pilot on a pinned BFCL v4 subset."""
from __future__ import annotations

import argparse
import ast
import asyncio
import json
import statistics
import subprocess
import sys
import tempfile
import time
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.core.agent import Agent  # noqa: E402
from argo.core.prompts import build_system_prompt  # noqa: E402
from argo.core.session import _scrub  # noqa: E402
from argo.core.types import Message, ToolCall, ToolResult, Usage  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402
from argo.tools.base import ToolRegistry  # noqa: E402
from benchmarks.bfcl_pilot import REVISION, json_schema, read_jsonl  # noqa: E402

CASES = {
    "multi_turn_base_100": ("trading_bot", ("get_stock_info", "fund_account")),
    "multi_turn_base_104": ("trading_bot", ("get_stock_info", "get_watchlist", "add_to_watchlist")),
    "multi_turn_base_113": ("trading_bot", ("add_to_watchlist", "get_watchlist", "get_stock_info")),
    "multi_turn_base_139": ("trading_bot", ("add_to_watchlist", "get_watchlist", "get_stock_info")),
    "multi_turn_base_144": ("trading_bot", ("get_stock_info", "get_watchlist", "mean")),
    "multi_turn_miss_param_133": ("trading_bot", ("add_to_watchlist", "get_watchlist", "get_stock_info")),
    "multi_turn_miss_param_182": ("travel_booking", ("get_flight_cost", "set_budget_limit")),
    "multi_turn_miss_param_144": ("trading_bot", ("get_stock_info", "get_watchlist", "mean")),
}
MAX_ITERATIONS = 3
ARMS = ("direct", "argo")
REPLAY_CASES = ("multi_turn_base_100", "multi_turn_base_113", "multi_turn_base_144")


def reference_call(text, definitions):
    node = ast.parse(text, mode="eval").body
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        raise ValueError("Expected a simple reference call")
    name = node.func.id
    parameters = definitions[name]["parameters"]["properties"]
    if len(node.args) > len(parameters) or any(item.arg is None for item in node.keywords):
        raise ValueError("Unsupported reference call shape")
    args = {key: ast.literal_eval(value) for key, value in zip(parameters, node.args)}
    args.update({item.arg: ast.literal_eval(item.value) for item in node.keywords})
    return {"name": name, "arguments": args}


def load_cases(checkout):
    revision = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError(f"Expected BFCL revision {REVISION}, got {revision}")
    data = checkout / "berkeley-function-call-leaderboard" / "bfcl_eval" / "data"
    result = []
    for case_id, (domain, names) in CASES.items():
        category = case_id.rsplit("_", 1)[0]
        filename = f"BFCL_v4_{category}.json"
        case = read_jsonl(data / filename)[case_id]
        answers = read_jsonl(data / "possible_answer" / filename)[case_id]["ground_truth"]
        files = (domain, "math_api") if "mean" in names else (domain,)
        definitions = {}
        for file in files:
            for line in (data / "multi_turn_func_doc" / f"{file}.json").read_text().splitlines():
                definition = json.loads(line)
                if definition["name"] in names:
                    definitions[definition["name"]] = {key: json_schema(definition[key])
                                                       for key in ("name", "description", "parameters")}
        expected = [[reference_call(call, definitions) for call in turn] for turn in answers]
        turns = [turn[0]["content"] for turn in case["question"]]
        if len(turns) != len(expected):
            raise ValueError(f"Turn count mismatch for {case_id}")
        result.append({"id": case_id, "turns": turns, "expected": expected,
                       "tools": list(definitions.values()), "config": case["initial_config"]})
    return result


class Fixture:
    def __init__(self, config):
        trading = config.get("TradingBot", {})
        self.watchlist = list(trading.get("watch_list", trading.get("watchlist", [])))
        self.stocks = trading.get("stocks", {})
        self.balance = trading.get("account_info", {}).get("balance", 0)
        self.authenticated = trading.get("authenticated", False)
        self.travel_token = config.get("TravelAPI", {}).get("access_token")
        self.budget = config.get("TravelAPI", {}).get("budget_limit")

    def call(self, name, args):
        match name:
            case "add_to_watchlist":
                stock = args["stock"]
                if stock not in self.watchlist:
                    self.watchlist.append(stock)
                return {"watchlist": list(self.watchlist)}
            case "get_watchlist":
                return {"watchlist": list(self.watchlist)}
            case "get_stock_info":
                return self.stocks.get(args["symbol"], {"error": "Unknown fixture symbol"})
            case "fund_account":
                amount = args["amount"]
                if not self.authenticated or amount <= 0:
                    return {"error": "Funding requires authentication and a positive amount"}
                self.balance += amount
                return {"status": "Account funded successfully", "new_balance": self.balance}
            case "mean":
                return {"result": statistics.mean(args["numbers"])}
            case "get_flight_cost":
                return {"travel_cost_list": [1825.0, 2100.0]}
            case "set_budget_limit":
                if args["access_token"] != self.travel_token:
                    return {"error": "Invalid access token"}
                self.budget = args["budget_limit"]
                return {"budget_limit": self.budget}
            case _:
                return {"error": "Tool is outside this fixture"}

    def result(self, name, args):
        try:
            return json.dumps(self.call(name, args))
        except (TypeError, ValueError, KeyError):
            return json.dumps({"error": "Invalid fixture arguments"})


class MultiTurnAgent(Agent):
    definitions = ()
    fixture = None

    def _build_registry(self):
        registry = ToolRegistry(self.tool_ctx)

        def handler(name):
            async def execute(_context, **args):
                return ToolResult(self.fixture.result(name, args))

            return execute

        for tool in self.definitions:
            registry.add(tool["name"], tool["description"], tool["parameters"],
                         handler(tool["name"]), read_only=True, parallel_safe=False)
        self.tool_ctx.extra["registry"] = registry
        return registry


def native_call(call):
    try:
        args = json.loads(call.arguments)
    except (TypeError, ValueError):
        args = None
    return {"name": call.name, "arguments": args}


def score_messages(messages, expected):
    assistant = [message for message in messages if message.role == "assistant"]
    first = [native_call(call) for call in assistant[0].tool_calls] if assistant else None
    calls = [native_call(call) for message in assistant for call in message.tool_calls]
    first_correct = None if first is None else (
        first == expected[:len(first)] if expected else not first
    )
    if first == [] and expected:
        first_correct = False
    return {"first_call_correct": first_correct,
            "call_trace_correct": calls == expected if assistant else None,
            "assistant_steps": len(assistant), "calls": calls}


async def drive_direct(llm, messages, tools, fixture, usage, *, stream=True):
    request = llm.collect_stream if stream else llm.chat
    for _ in range(MAX_ITERATIONS):
        reply = await request(messages, tools)
        usage.add(reply.usage)
        messages.append(reply.message)
        if not reply.message.tool_calls:
            if reply.finish_reason == "stop":
                return "final" if (reply.message.content or "").strip() else "empty"
            return reply.finish_reason
        for call in reply.message.tool_calls:
            parsed = native_call(call)["arguments"]
            output = fixture.result(call.name, parsed)
            messages.append(Message(role="tool", name=call.name, tool_call_id=call.id, content=output))
    return "max_iterations"


def reference_prefix(case, fixture):
    """Freeze the first user turn, reference calls, and simulated tool results."""
    calls = [ToolCall(f"replay-{index}", item["name"], json.dumps(item["arguments"]))
             for index, item in enumerate(case["expected"][0])]
    if not calls or len(case["turns"]) < 2:
        raise ValueError("Replay requires a first-turn tool exchange and a follow-up")
    messages = [Message(role="user", content=case["turns"][0]), Message(role="assistant", tool_calls=calls)]
    for call in calls:
        output = fixture.result(call.name, call.args())
        if "error" in json.loads(output):
            raise ValueError(f"Reference tool failed: {call.name}")
        messages.append(Message(role="tool", name=call.name, tool_call_id=call.id, content=output))
    messages.append(Message(role="assistant", content="The requested tool actions have completed."))
    return messages


async def run_turns(case, arm, llm, cfg, timeout, *, stream=True, replay=False):
    fixture = Fixture(deepcopy(case["config"]))
    agent = None
    if arm == "argo":
        agent = MultiTurnAgent(cfg, llm=llm, max_iterations=MAX_ITERATIONS, mcp_servers=[])
        agent.fixture, agent.definitions = fixture, case["tools"]
    messages = reference_prefix(case, fixture) if replay else []
    start_turn = 1 if replay else 0
    if replay and agent is not None:
        names = {definition["name"] for definition in case["tools"]}
        agent.messages = [Message(role="system", content=build_system_prompt(cfg, available_tools=names)),
                          *messages]
    rows = []
    tools = [{"type": "function", "function": definition} for definition in case["tools"]]
    try:
        for i, (task, expected) in enumerate(zip(case["turns"], case["expected"], strict=True)):
            if i < start_turn:
                continue
            start = len(agent.messages) if agent is not None else len(messages)
            usage = Usage()
            before_usage = agent.last_usage.as_dict() if agent is not None else {}
            started = time.monotonic()
            try:
                async with asyncio.timeout(timeout):
                    if agent is None:
                        messages.append(Message(role="user", content=task))
                        status = await drive_direct(llm, messages, tools, fixture, usage, stream=stream)
                    else:
                        result = await agent.run(task, continue_conversation=i > 0, stream=stream)
                        status, usage = result.stop_reason, result.usage
                        if status == "final" and result.output == "(no final answer)":
                            status = "empty"
            except TimeoutError:
                status = "timeout"
            except LLMError as exc:
                status = f"http_{exc.status}" if exc.status else "provider_error"
            elapsed_usage = (usage.as_dict() if agent is None else
                             {key: value - before_usage[key] for key, value in agent.last_usage.as_dict().items()})
            observed = (agent.messages if agent is not None else messages)[start:]
            scored = score_messages(observed, expected)
            rows.append({"turn": i + 1, "status": status, **scored, "expected_calls": expected,
                         "seconds": round(time.monotonic() - started, 3), "usage": elapsed_usage})
            if status != "final":
                break
            if replay:
                break
    finally:
        if agent is not None:
            await agent.close()
    return {"case": case["id"], "arm": arm, "user_turns": 1 if replay else len(case["turns"]), "turns": rows}


def summarize(rows):
    summary = {}
    for arm in ARMS:
        selected = [row for row in rows if row["arm"] == arm]
        turns = [turn for row in selected for turn in row["turns"]]
        followups = [turn for turn in turns if turn["turn"] > 1]
        summary[arm] = {
            "cases": len(selected), "attempted_user_turns": len(turns),
            "unreached_user_turns": sum(row["user_turns"] for row in selected) - len(turns),
            "first_call_correct": sum(turn["first_call_correct"] is True for turn in turns),
            "first_calls_observed": sum(turn["first_call_correct"] is not None for turn in turns),
            "followup_traces_correct": sum(turn["call_trace_correct"] is True for turn in followups),
            "followup_traces_observed": sum(turn["call_trace_correct"] is not None for turn in followups),
            "timeouts": sum(turn["status"] == "timeout" for turn in turns),
            "timeouts_before_first_response": sum(turn["status"] == "timeout" and not turn["assistant_steps"]
                                                   for turn in turns),
            "timeouts_after_first_response": sum(turn["status"] == "timeout" and bool(turn["assistant_steps"])
                                                  for turn in turns),
            "completed_correct_turns": sum(turn["status"] == "final" and turn["call_trace_correct"] is True
                                           for turn in turns),
        }
    return summary


def matched_turns(rows):
    by_arm = {arm: {(row["case"], turn["turn"]): turn for row in rows if row["arm"] == arm
                   for turn in row["turns"] if turn["call_trace_correct"] is not None}
              for arm in ARMS}
    paired = by_arm["direct"].keys() & by_arm["argo"].keys()
    followups = {key for key in paired if key[1] > 1}
    completed = {key for key in paired if all(by_arm[arm][key]["status"] == "final" for arm in ARMS)}
    return {"observed_pairs": len(paired), "followup_pairs": len(followups),
            "completed_pairs": len(completed), "completed_followup_pairs": len(followups & completed),
            "correct_first_calls": {arm: sum(by_arm[arm][key]["first_call_correct"] for key in paired)
                                    for arm in ARMS},
            "correct_traces": {arm: sum(by_arm[arm][key]["call_trace_correct"] for key in paired)
                               for arm in ARMS},
            "correct_followup_traces": {
                arm: sum(by_arm[arm][key]["call_trace_correct"] for key in followups) for arm in ARMS
            }}


def public_rows(rows, cases):
    names = {case["id"]: {tool["name"] for tool in case["tools"]} for case in cases}
    output = deepcopy(rows)
    for row in output:
        for turn in row["turns"]:
            for call in turn["calls"] + turn["expected_calls"]:
                arguments = call["arguments"]
                if call["name"] not in names[row["case"]]:
                    call["arguments"] = None
                elif isinstance(arguments, dict):
                    if "access_token" in arguments:
                        arguments["access_token"] = "[fixture token]"
                    call["arguments"] = _scrub(arguments)
    return output


async def run(args, cases):
    gate = asyncio.Semaphore(args.workers)

    async def one(case, arm):
        async with gate:
            with tempfile.TemporaryDirectory(prefix="argo-bfcl-multi-") as tmp:
                cfg = load_config({"workspace": tmp, "data_dir": tmp, "wire_api": "chat",
                                   "base_url": args.base_url, "model": args.model})
                cfg.models.embedding_model = ""
                cfg.models.max_output_tokens = 1500
                cfg.models.temperature = 0.0
                cfg.review_policy = cfg.router_policy = "off"
                cfg.compaction_enabled = False
                async with LLMClient(cfg) as llm:
                    row = await run_turns(case, arm, llm, cfg, args.timeout, stream=not args.no_stream,
                                          replay=args.replay_continuation)
        print(case["id"], arm, [(turn["status"], turn["call_trace_correct"]) for turn in row["turns"]], flush=True)
        return row

    rows = await asyncio.gather(*(one(case, arm) for i, case in enumerate(cases)
                                 for arm in ((args.arm,) if args.arm else (ARMS[::-1] if i % 2 else ARMS))))
    result = {"benchmark": "bfcl-v4-multi-turn-trace", "dataset_revision": REVISION,
              "model": args.model, "timeout_per_user_turn_s": args.timeout, "stream": not args.no_stream,
              "workers": args.workers,
              "replay_continuation": args.replay_continuation,
              "summary": summarize(rows), "matched_observed_turns": matched_turns(rows),
              "rows": public_rows(rows, cases)}
    args.result.parent.mkdir(parents=True, exist_ok=True)
    args.result.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("checkout", type=Path)
    cli.add_argument("--base-url")
    cli.add_argument("--model")
    cli.add_argument("--workers", type=int, default=4)
    cli.add_argument("--timeout", type=float, default=65)
    cli.add_argument("--no-stream", action="store_true")
    cli.add_argument("--case", action="append", choices=CASES)
    cli.add_argument("--arm", choices=ARMS)
    cli.add_argument("--result", type=Path, default=ROOT / "benchmarks" / "results" / "bfcl_multi_turn.json")
    cli.add_argument("--self-check", action="store_true")
    cli.add_argument("--replay-continuation", action="store_true", help="Start at turn two from verified reference calls")
    args = cli.parse_args()
    if args.timeout <= 0 or args.workers < 1:
        cli.error("timeout and workers must be positive")
    selected = args.case or (REPLAY_CASES if args.replay_continuation else CASES)
    cases = [case for case in load_cases(args.checkout) if case["id"] in selected]
    if args.self_check:
        for case in cases:
            fixture = Fixture(case["config"])
            if args.replay_continuation:
                reference_prefix(case, fixture)
                continue
            for turn in case["expected"]:
                for call in turn:
                    assert "error" not in json.loads(fixture.result(call["name"], call["arguments"]))
        print(f"Loaded {len(cases)} pinned cases and replayed reference calls offline.")
        return
    asyncio.run(run(args, cases))


if __name__ == "__main__":
    main()
