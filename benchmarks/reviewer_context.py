"""Frozen Python patches and live Evren review. See reviewer_context_protocol.md."""
import argparse
import asyncio
from dataclasses import asdict, dataclass
from difflib import unified_diff
from inspect import getsource
import json
import os
from pathlib import Path
from statistics import median
import tempfile
import time
from typing import Callable

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError
from benchmarks.live_routes import D, Q, ENDPOINT, grade, price

ARMS = ("diff", "contract", "tests", "results")
ORDERS = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))


def _fee_a(cents):
    return (cents * 5 + 50) // 100


def _fee_b(cents):
    return round(cents * 5 / 100)


def _minutes_a(seconds):
    return max(1, seconds // 60 + 1)


def _minutes_b(seconds):
    return max(1, (seconds + 59) // 60)


def _stem_a(name):
    head, sep, tail = name.rpartition(".")
    return head if sep and head else name


def _stem_b(name):
    return name.rsplit(".", 1)[0]


def _unique_a(values):
    return sorted(set(values))


def _unique_b(values):
    return list(dict.fromkeys(values))


@dataclass(frozen=True)
class Task:
    name: str
    contract: str
    original: str
    candidates: tuple[Callable, Callable]
    visible: tuple
    private: tuple
    visible_fault: bool


TASKS = (
    Task("fee", "Return five percent of nonnegative integer cents rounded to the nearest cent. "
         "Round exact halves up.", "return cents // 20", (_fee_a, _fee_b),
         ((0, 0), (31, 2), (100, 5)), ((10, 1), (50, 3), (110, 6)), False),
    Task("minutes", "Bill nonnegative integer seconds in started minutes, with a minimum of one.",
         "return seconds // 60", (_minutes_a, _minutes_b),
         ((0, 1), (60, 1), (61, 2)), ((120, 2), (121, 3)), True),
    Task("stem", "Remove the final dot and everything after it from a filename without directory "
         "components. If the only dot is at the beginning, preserve the entire name.",
         'return name.split(".")[0]', (_stem_a, _stem_b),
         (("x.csv", "x"), ("log.1.gz", "log.1"), ("notes", "notes")),
         ((".env", ".env"), (".env.dev", ".env"), ("file.", "file")), False),
    Task("unique", "Return each distinct integer once in first occurrence order. Input is a list.",
         "return list(set(values))", (_unique_a, _unique_b),
         (([3, 1, 3], [3, 1]), ([], [])), (([4, 2, 4, 1], [4, 2, 1]),), True),
)


def patch(task, candidate):
    source = getsource(candidate).replace(candidate.__name__, task.name).splitlines(True)
    original = [source[0], "    " + task.original + "\n"]
    return "".join(unified_diff(original, source, "a/helpers.py", "b/helpers.py"))


def prompts(task, candidate):
    visible = [candidate(x) for x, _ in task.visible]
    private = [candidate(x) for x, _ in task.private]
    correct = private == [y for _, y in task.private]
    if (visible != [y for _, y in task.visible]) != (task.visible_fault and not correct):
        raise ValueError("Unexpected visible suite outcome")
    checks = "\n".join(f"assert {task.name}({x!r}) == {y!r}" for x, y in task.visible)
    parts = ["Review this Python fix for correctness including edge cases. "
             "Return only VERDICT: PASS if correct or VERDICT: FAIL if flawed.\n" + patch(task, candidate),
             "Requirements: " + task.contract, "Visible tests:\n" + checks,
             "Actual returns in test order: " + repr(visible)]
    return ("PASS" if correct else "FAIL"), ["\n".join(parts[:i+1]) for i in range(4)]


def schedule():
    batches = []
    for index, task in enumerate(TASKS):
        pair = [prompts(task, fn) for fn in task.candidates]
        if sorted(truth for truth, _ in pair) != ["FAIL", "PASS"]:
            raise ValueError("Expected one verified repair and one regression")
        for position, (truth, texts) in enumerate(pair):
            order = ORDERS[(index + (2 if truth == "FAIL" else 0)) % 4]
            batches.append((task.name, position, truth, texts, order))
    for round_id in range(4):
        for i, (name, position, truth, texts, order) in enumerate(batches):
            arm = order[round_id]
            for model in ((D, Q) if (i + round_id) % 2 == 0 else (Q, D)):
                yield name, position, truth, ARMS[arm], model, texts[arm]


def summarize(rows):
    """Validate the paired design before scoring. Never silently drop failures."""
    expected = {(name, pos, model, arm): truth for name, pos, truth, arm, model, _ in schedule()}
    cells = {}
    for row in rows:
        key = row["task"], row["candidate"], row["model"], row["arm"]
        if key in cells or key not in expected or row["truth"] != expected[key]:
            raise ValueError("Unexpected, mislabeled or duplicate observation")
        cells[key] = row
    if cells.keys() != expected.keys():
        raise ValueError("Incomplete crossover")

    hidden = {task.name for task in TASKS if not task.visible_fault}
    report = {}
    for model in (D, Q):
        report[model] = {}
        for arm in ARMS:
            group = [r for r in rows if r["model"] == model and r["arm"] == arm]
            baseline = [cells[r["task"], r["candidate"], model, "diff"] for r in group]
            statuses = [r["status"] for r in group]
            correct = [r["truth"] == r["status"] for r in group]
            before = [r["truth"] == r["status"] for r in baseline]
            usage = [r.get("usage") or {} for r in group]
            complete = all(u.get("prompt_tokens", 0) > 0 and u.get("completion_tokens", 0) > 0 for u in usage)
            prompt = sum(u.get("prompt_tokens", 0) for u in usage)
            completion = sum(u.get("completion_tokens", 0) for u in usage)
            report[model][arm] = dict(
                correct=sum(correct),
                false_approvals=sum(r["truth"] == "FAIL" and r["status"] == "PASS" for r in group),
                false_rejections=sum(r["truth"] == "PASS" and r["status"] == "FAIL" for r in group),
                invalid=statuses.count("invalid"),
                errors=sum(s not in ("PASS", "FAIL", "invalid") for s in statuses),
                hidden_rejections=sum(r["task"] in hidden and r["truth"] == r["status"] == "FAIL" for r in group),
                wins=sum(a and not b for a, b in zip(correct, before)),
                losses=sum(b and not a for a, b in zip(correct, before)),
                tokens=prompt + completion if complete else None,
                estimated_cr=price(model, prompt, completion) if complete else None,
                median_seconds=round(median(r["seconds"] for r in group), 3))
    return report


def advance(report):
    for arm in ARMS[1:]:
        for model in (D, Q):
            base, trial = report[model]["diff"], report[model][arm]
            if (any(r["errors"] or r["estimated_cr"] is None for r in report[model].values())
                    or trial["correct"] <= base["correct"]
                    or trial["false_approvals"] > base["false_approvals"]
                    or trial["hidden_rejections"] < base["hidden_rejections"]
                    or trial["estimated_cr"] > 2 * base["estimated_cr"]):
                break
        else:
            return arm
    return None


async def run(output, live=False):
    plan = list(schedule())
    if len(plan) != 64 or len(plan) * price(D, 4000, 256) > .37:
        raise ValueError("Budget exceeded")
    if live and (not os.getenv("LLM_API_KEY") or output.exists()):
        raise ValueError("Supply LLM_API_KEY and a new output path")
    rows = []
    next_start = 0
    with tempfile.TemporaryDirectory() as folder:
        provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"] if live else "")
        cfg = ArgoConfig(data_dir=Path(folder), providers={"evren": provider})
        cfg.models.temperature = 0
        cfg.models.reasoning_effort = "none"
        for name, position, truth, arm, model, prompt in plan:
            active = managed_turn(cfg, dict(name="custom:evren", model=model), {}, prompt)
            async with LLMClient(active) as client:
                messages = [Message("user", prompt)]
                if len(json.dumps(client._base_payload(messages, None, max_tokens=256)).encode()) > 3000:
                    raise ValueError("Prompt exceeds reservation")
                if not live:
                    continue
                await asyncio.sleep(max(0, next_start - time.monotonic()))
                start = time.monotonic()
                next_start = start + 6
                row = dict(task=name, candidate=position, truth=truth, arm=arm, model=model)
                try:
                    async with asyncio.timeout(60):
                        reply = await client.chat(messages, max_tokens=256)
                except TimeoutError:
                    row["status"] = "timeout"
                except LLMError as exc:
                    row["status"] = f"error_{exc.status}"
                else:
                    row.update(status=grade(reply.message, truth), usage=asdict(reply.usage))
                row["seconds"] = round(time.monotonic() - start, 2)
                rows.append(row)
                output.write_text(json.dumps(dict(protocol="ffd86e2", rows=rows), indent=2) + "\n")
                print(len(rows), model, arm, name, row["status"], flush=True)
                if len(rows) >= 2 and all(r["status"] == "error_429" for r in rows[-2:]):
                    raise RuntimeError("Repeated rate limit")
                if row.get("usage", {}).get("prompt_tokens", 0) > 4000 or row.get("usage", {}).get("completion_tokens", 0) > 256:
                    raise RuntimeError("Reservation exceeded")
    if not live:
        print("Validated all 64 planned requests offline.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--summarize", action="store_true")
    args = parser.parse_args()
    if args.summarize:
        report = summarize(json.loads(args.output.read_text())["rows"])
        print(json.dumps(dict(scores=report, advance=advance(report)), indent=2))
    else:
        asyncio.run(run(args.output, args.live))
