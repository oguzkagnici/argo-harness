"""Paired first-choice policy replay on Evren. See live_routes_protocol.md."""
import argparse
import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError
from benchmarks.bfcl_multi_turn import REVISION, Fixture, load_cases, reference_prefix, score_messages
from benchmarks.reviewer_router import TASKS, build_case, git

D, Q = "deepseek-v4.1-flash", "qwen3.8-flash-next"
OUTPUT = {D: 2268, Q: 1776}  # nano-CR per token, before peak multiplier
ENDPOINT = "https://evren-llmapi.ssyz.org.tr/v1"


def price(model, prompt, completion):
    return 2 * (567 * prompt + OUTPUT[model] * completion) / 1e9


def fixtures(checkout, root):
    cases = {c["id"]: c for c in load_cases(checkout)}
    for i, number in enumerate((100, 104, 139, 144)):
        case = cases[f"multi_turn_base_{number}"]
        messages = reference_prefix(case, Fixture(case["config"]))
        messages.append(Message("user", case["turns"][1]))
        tools = [dict(type="function", function=item) for item in case["tools"]]
        yield case["id"], messages, tools, case["expected"][1]
        name = ("pagination", "cache")[i // 2]
        good = i % 2 == 0
        task = next(t for t in TASKS if t["id"] == name)
        repo, files = build_case(root, task, good)
        yield name + ("_good" if good else "_bad"), review_messages(repo, files), None, "PASS" if good else "FAIL"


def review_messages(repo, files):
    diff = git(repo, "diff", "HEAD", "--", *files)
    prompt = ("Review this Python fix for correctness including edge cases. "
              "Return only VERDICT: PASS if correct or VERDICT: FAIL if flawed.\n" + diff)
    return [Message("user", prompt)]


def cache_control(root):
    task = next(t for t in TASKS if t["id"] == "cache")
    for good in (True, False):
        repo, files = build_case(root, task, good)
        if not good:
            source = task["source"]
            (repo / source).write_text(task["files"][source].replace("str(value)", 'f"{value}"'))
        (repo / "tests/test_hidden.py").write_text(task["hidden"])
        for suite in ("tests/test_cache.py", "tests/test_hidden.py"):
            result = subprocess.run([sys.executable, "-m", "pytest", "-q", suite], cwd=repo,
                                    capture_output=True, text=True, timeout=30)
            if result.returncode != (0 if good else 1) or (not good and "AssertionError" not in result.stdout):
                raise ValueError(f"Unexpected cache fixture result for {good=} {suite}: {result.stdout[-400:]}")
    messages = review_messages(repo, files)
    if "# BUG" in messages[0].content or '+    key = f"{value}"' not in messages[0].content:
        raise ValueError("Invalid control diff")
    yield "cache_bad", messages, None, "FAIL"


def grade(message, expected):
    if isinstance(expected, str):
        verdict = re.fullmatch(r"VERDICT:\s*(PASS|FAIL)", (message.content or "").strip(), re.I)
        return verdict.group(1).upper() if verdict else "invalid"
    return "match" if score_messages([message], expected)["first_call_correct"] else "mismatch"


def summarize(rows):
    pairs = {(r["case"], r["model"]) for r in rows}
    cases = {r["case"] for r in rows}
    if len(rows) != 16 or len(cases) != 8 or pairs != {(key, m) for key in cases for m in (D, Q)}:
        raise ValueError("Incomplete replay")
    result = {}
    for policy in (D, Q, "preference"):
        selected = [r for r in rows if r["model"] == (r["preferred"] if policy == "preference" else policy)]
        if len(selected) != 8 or len({r["case"] for r in selected}) != 8:
            raise ValueError("Incomplete replay")
        costs = [r["estimated_cr"] for r in selected]
        result[policy] = dict(
            bfcl=sum(r["correct"] for r in selected if r["case"].startswith("multi_turn")),
            review=sum(r["correct"] for r in selected if not r["case"].startswith("multi_turn")),
            correct=sum(r["correct"] for r in selected), unknown_usage=costs.count(None),
            estimated_cr=round(sum(costs), 9) if None not in costs else None)
    return result


async def run(checkout, output, live, cache_control_only=False):
    if live and (not os.getenv("LLM_API_KEY") or output.exists()):
        raise ValueError("Supply LLM_API_KEY and a new output path")
    if 8 * price(D, 8000, 512) > .10:
        raise ValueError("Budget exceeded")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"] if live else "")
        cfg = ArgoConfig(data_dir=root, providers={"evren": provider})
        cfg.models.temperature = 0
        cfg.models.reasoning_effort = "none"
        choices = {m: dict(name="custom:evren", model=m) for m in (D, Q)}
        rule = dict(choices[D], prefer_for="review", fallback=choices[Q])
        rows = []
        report = dict(protocol="ca7afce" if cache_control_only else "09ba991", revision=REVISION, rows=rows)
        next_start = 0
        inputs = cache_control(root) if cache_control_only else fixtures(checkout, root)
        for i, (case, messages, tools, expected) in enumerate(inputs):
            task = messages[-1].content
            preferred = managed_turn(cfg, rule, {}, task).provider.model
            for model in ((D, Q) if not cache_control_only and i // 2 % 2 == 0 else (Q, D)):
                active = managed_turn(cfg, choices[model], {}, task)
                async with LLMClient(active) as client:
                    payload = client._base_payload(messages, tools, max_tokens=512)
                    if len(json.dumps(payload).encode()) > 7000:
                        raise ValueError("Prompt exceeds reservation")
                    if not live:
                        print(case, model, preferred, len(json.dumps(payload)))
                        continue
                    await asyncio.sleep(max(0, next_start - time.monotonic()))
                    start = time.monotonic()
                    next_start = start + 12
                    row = dict(case=case, model=model, preferred=preferred, correct=False, estimated_cr=None)
                    try:
                        async with asyncio.timeout(60):
                            reply = await client.chat(messages, tools=tools, max_tokens=512)
                    except TimeoutError:
                        row["status"] = "timeout"
                    except LLMError as exc:
                        row["status"] = f"error_{exc.status}"
                    else:
                        status = grade(reply.message, expected)
                        row.update(status=status, correct=status == (expected if tools is None else "match"),
                                   usage=asdict(reply.usage))
                        p, c = reply.usage.prompt_tokens, reply.usage.completion_tokens
                        if p > 8000 or c > 512:
                            raise ValueError("Reservation exceeded")
                        if p > 0 and c > 0:
                            row["estimated_cr"] = price(model, p, c)
                    row["seconds"] = round(time.monotonic() - start, 2)
                    rows.append(row)
                    print(case, model, row["status"], flush=True)
                    if len(rows) == 16:
                        report["summary"] = summarize(rows)
                    output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--cache-control-only", action="store_true")
    asyncio.run(run(**vars(parser.parse_args())))
