"""Position-controlled worktree review replay. See long_review_protocol.md."""
import argparse
import asyncio
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import random
import re
from statistics import median
import tempfile
import time

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError
from benchmarks.live_routes import D, Q, ENDPOINT, grade, price
from benchmarks.reviewer_context import patch

POSITIONS = ("early", "middle", "late")
ARMS = ("prefix", "full", "bounded")
BACKGROUND = (
    """This helper is part of the import library shared by our desktop application and the nightly synchronization job. Both clients call it through a small adapter. The adapter has separate tests and is outside the requested scope. Keep the implementation in the existing module, using only the Python standard library. Preserve the function signature and return a value directly without printing or writing files.
The change belongs to a maintenance release that also includes documentation updates and unrelated interface work. Another contributor owns those changes. Our support team uses the sample import screen to reproduce customer reports, so it is important that the same code path is exercised by both clients. The documentation site displays a generated API index based on the existing public names. No changes to packaging, dependencies, or module exports are planned for this release.""",
    """For review, focus on the behavior of the edited function. The surrounding repository includes generated localization files and platform-specific launchers. Those are maintained independently and are irrelevant to this helper. The callers already validate incoming types and handle transport errors. Inputs in this task fit in memory. The library runs on Python 3.12. There is no need to provide compatibility shims for older installations.
During rollout, the desktop build goes first to a small internal group, then to all users after the nightly job completes a full cycle. Release notes will be prepared by the application team using its usual template. The QA team owns the matrix of supported operating systems and will handle installer checks. The implementation should be deterministic across platforms and independent of local time, user preferences, filesystem layout, and external network services.""",
)


def _index(items):
    return {key: value for key, value in items}


def _batches(count):
    return (count + 9) // 10


def _alias(text):
    return text.strip().lower()


# Each witness and its required outputs are private. Only the diff is displayed.
CASES = (
    ("index_records", "Build a dictionary from a list of string key and integer value pairs.",
     "return {}", _index, [("x", 2), ("x", 7)],
     (("Acceptance criteria: For repeated keys retain the last value.", {"x": 7}),
      ("Acceptance criteria: For repeated keys retain the first value.", {"x": 2}))),
    ("batch_count", "Count batches of ten for a nonnegative integer item count. Zero items means zero batches.",
     "return count", _batches, 13,
     (("A partial final batch must be excluded from the count.", 1),
      ("A partial final batch must be included in the count.", 2))),
    ("normalize_alias", "Remove surrounding whitespace from an ASCII account name. Preserve internal spaces.",
     "return text", _alias, "  Ada Lovelace ",
     (("Account names are stored entirely in lowercase.", "ada lovelace"),
      ("Account names retain their original capitalization.", "Ada Lovelace"))),
)


def bounded(task):
    if len(task) <= 800:
        return task
    first, *lines = task.splitlines()
    kept = [first]
    for line in lines:
        if re.search(r"^\s*acceptance criteria:|\b(?:must|shall)\b", line, re.I):
            if len("\n".join(kept + [line])) <= 800:
                kept.append(line)
    return "\n".join(kept) if len(kept) > 1 else task[:800]


def cells():
    from types import SimpleNamespace
    for name, intro, original, candidate, witness, rules in CASES:
        diff = patch(SimpleNamespace(name=name, original=original), candidate)
        observed = candidate(witness)
        if sum(observed == value for _, value in rules) != 1:
            raise ValueError("Contracts must disagree")
        for rule, expected in rules:
            for offset, position in enumerate(POSITIONS):
                paragraphs = list(BACKGROUND)
                paragraphs.insert(offset, rule)
                task = "\n".join([intro, *paragraphs])
                for arm, context in zip(ARMS, (task[:800], task, bounded(task))):
                    prompt = ("Review the Python diff against the assignment below. "
                              "Return only VERDICT: PASS if correct or VERDICT: FAIL if flawed.\n"
                              f"Assignment:\n{context}\nDiff:\n{diff}")
                    yield dict(case=name, truth="PASS" if expected == observed else "FAIL",
                               position=position, arm=arm, retained=rule in context,
                               key=hashlib.sha256(prompt.encode()).hexdigest(), prompt=prompt)


def plan():
    unique = {c["key"]: c["prompt"] for c in cells()}
    keys = sorted(unique)
    random.Random(428).shuffle(keys)
    for i, key in enumerate(keys):
        for model in ((D, Q) if i % 2 == 0 else (Q, D)):
            yield key, model, unique[key]


def summarize(rows):
    """Expand unique responses to scored cells, keeping actual spend separate."""
    indexed = {(r["key"], r["model"]): r for r in rows}
    if len(indexed) != len(rows) or indexed.keys() != {(key, model) for key, model, _ in plan()}:
        raise ValueError("Expected one observation per unique prompt and model")
    design = list(cells())
    scores = {}
    for model in (D, Q):
        scores[model] = {}
        for arm in ARMS:
            group = [c for c in design if c["arm"] == arm]
            observed = [indexed[c["key"], model] for c in group]
            pairs = {}
            by_position = dict.fromkeys(POSITIONS, 0)
            false_pass = false_fail = invalid = errors = 0
            for cell, row in zip(group, observed, strict=True):
                status = row["status"]
                correct = cell["truth"] == status
                by_position[cell["position"]] += correct
                pairs.setdefault((cell["case"], cell["position"]), []).append(correct)
                false_pass += status == "PASS" and not correct
                false_fail += status == "FAIL" and not correct
                invalid += status == "invalid"
                errors += status not in ("PASS", "FAIL", "invalid")
            usage = [r.get("usage") or {} for r in observed]
            complete = all(u.get("prompt_tokens", 0) > 0 and u.get("completion_tokens", 0) > 0 for u in usage)
            prompt = sum(u["prompt_tokens"] for u in usage) if complete else 0
            completion = sum(u["completion_tokens"] for u in usage) if complete else 0
            scores[model][arm] = dict(
                correct=sum(by_position.values()), by_position=by_position,
                pairs=sum(all(p) for p in pairs.values()), lost=sum(not c["retained"] for c in group),
                false_pass=false_pass, false_fail=false_fail, invalid=invalid, errors=errors,
                tokens=prompt + completion if complete else None,
                estimated_cr=price(model, prompt, completion) if complete else None,
                median_seconds=round(median(r["seconds"] for r in observed), 3))
    complete = all(s["tokens"] is not None for arms in scores.values() for s in arms.values())
    total = sum(price(r["model"], r["usage"]["prompt_tokens"], r["usage"]["completion_tokens"])
                for r in rows) if complete else None
    return dict(unique=len(rows), estimated_cr=round(total, 9) if complete else None,
                scores=scores, advance=advance(scores))


def advance(scores):
    if any(s["errors"] or s["tokens"] is None for arms in scores.values() for s in arms.values()):
        return None
    eligible = {}
    for arm in ARMS[1:]:
        for model in (D, Q):
            base, trial = scores[model]["prefix"], scores[model][arm]
            if (trial["lost"] or trial["correct"] <= base["correct"] or trial["pairs"] <= base["pairs"]
                    or trial["false_pass"] > base["false_pass"]
                    or trial["by_position"]["early"] < base["by_position"]["early"]
                    or trial["tokens"] > 3 * base["tokens"]):
                break
        else:
            eligible[arm] = sum(scores[m][arm]["tokens"] for m in (D, Q))
    return min(eligible, key=eligible.get, default=None)


async def run(output, live):
    requests = list(plan())
    if len(requests) > 66 or len(requests) * price(D, 5000, 256) > .46:
        raise ValueError("Budget exceeded")
    if live and (not os.getenv("LLM_API_KEY") or output.exists()):
        raise ValueError("Supply LLM_API_KEY and a fresh output path")
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"] if live else "")
        cfg = ArgoConfig(data_dir=Path(folder), providers={"evren": provider})
        cfg.models.temperature = 0
        cfg.models.reasoning_effort = "none"
        next_start = 0
        for key, model, prompt in requests:
            active = managed_turn(cfg, dict(name="custom:evren", model=model), {}, prompt)
            async with LLMClient(active) as client:
                messages = [Message("user", prompt)]
                if len(json.dumps(client._base_payload(messages, None, max_tokens=256)).encode()) > 4000:
                    raise ValueError("Prompt exceeds reservation")
                if not live:
                    continue
                await asyncio.sleep(max(0, next_start - time.monotonic()))
                start = time.monotonic()
                next_start = start + 6
                row = dict(key=key, model=model)
                try:
                    async with asyncio.timeout(60):
                        reply = await client.chat(messages, max_tokens=256)
                except TimeoutError:
                    row["status"] = "timeout"
                except LLMError as exc:
                    row["status"] = f"error_{exc.status}"
                else:
                    row.update(status=grade(reply.message, "PASS"), usage=asdict(reply.usage))
                row["seconds"] = round(time.monotonic() - start, 2)
                rows.append(row)
                output.write_text(json.dumps(dict(protocol="f8e5b9d", rows=rows), indent=2) + "\n")
                print(len(rows), model, row["status"], flush=True)
                if len(rows) >= 2 and all(r["status"] == "error_429" for r in rows[-2:]):
                    raise RuntimeError("Repeated rate limit")
                usage = row.get("usage", {})
                if usage.get("prompt_tokens", 0) > 5000 or usage.get("completion_tokens", 0) > 256:
                    raise RuntimeError("Reservation exceeded")
    print("Validated requests:", len(requests))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--summarize", action="store_true")
    args = parser.parse_args()
    if args.summarize:
        print(json.dumps(summarize(json.loads(args.output.read_text())["rows"]), indent=2))
    else:
        asyncio.run(run(args.output, args.live))
