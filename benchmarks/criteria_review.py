"""Opt-in paired review on synthetic repositories. See reviewer_mission_protocol.md."""
import argparse
import asyncio
import inspect
import json
import os
from pathlib import Path
import tempfile
import time

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.agent import Agent, delegated_criteria
from argo.core.types import Message
from argo.llm.client import LLMClient
from benchmarks.live_routes import D, ENDPOINT, price
from benchmarks.long_review import BACKGROUND, CASES
from benchmarks.reviewer_router import git


def cases():
    for i, (name, intro, old, fn, witness, rules) in enumerate(CASES):
        arg = next(iter(inspect.signature(fn).parameters))
        for j, (rule, expected) in enumerate(rules):
            earlier = rules[1-j][0] if i else ""
            final = ("Correction overriding the earlier instruction. " if i else "") + rule
            task = "\n".join([intro, "Update the helper and its regression test.", earlier,
                              *BACKGROUND, BACKGROUND[0], final])
            assert final not in task[:2048]
            yield name, old, fn, arg, witness, task, final, fn(witness) == expected


def fixture(repo, name, old, fn, arg, witness):
    repo.mkdir()
    git(repo, "init", "-q")
    header = f"def {name}({arg}):\n"
    source, test = repo / "helper.py", repo / "test_helper.py"
    source.write_text(header + "    " + old + "\n")
    test.write_text(f"from helper import {name}\n")
    git(repo, "add", ".")
    git(repo, "-c", "user.email=probe@example.org", "-c", "user.name=probe", "commit", "-qm", "base")
    source.write_text(header + inspect.getsource(fn).split("\n", 1)[1])
    test.write_text(test.read_text() + f"\n\ndef test_example():\n    assert {name}({witness!r}) == {fn(witness)!r}\n")
    return [source.name, test.name]


class Meter:
    def __init__(self, client, recovery):
        self.limit = 15 if recovery else 30
        self.timeout = 150 if recovery else 75
        self.client = client
        self.next_start = 0
        self.calls = []
        self.review_start = None
        self.summary_requested = False

    async def embed(self, *args, **kwargs):
        return []

    async def chat(self, messages, tools=None, **kwargs):
        if self.review_start is not None and len(self.calls) - self.review_start >= 2:
            # Agent.run may request a final summary after exhausting its tool iterations.
            self.summary_requested = True
            raise RuntimeError("Reviewer exhausted its two calls")
        if len(self.calls) >= self.limit or (tools and any(t["function"]["name"] not in
                {"read_file", "list_dir", "grep_files", "glob_files"} for t in tools)):
            raise RuntimeError("Review scope exceeded")
        await asyncio.sleep(max(0, self.next_start - time.monotonic()))
        self.next_start = time.monotonic() + 6
        async with asyncio.timeout(self.timeout):
            result = await self.client.chat(messages, tools=tools, max_tokens=384)
        u = result.usage
        if not u.prompt_tokens or not u.completion_tokens:
            raise RuntimeError("Missing usage")
        self.calls.append([u.prompt_tokens, u.completion_tokens])
        return result


def summarize(rows):
    scores = {}
    for arm in ("prefix", "selected"):
        trials = [r for r in rows if r["arm"] == arm]
        calls = [call for r in trials for call in r["calls"]]
        scores[arm] = dict(false_pass=sum(r["passed"] and not r["truth"] for r in trials),
                           true_pass=sum(r["passed"] and r["truth"] for r in trials),
                           tokens=sum(sum(c) for c in calls),
                           estimated_cr=round(sum(price(D, *c) for c in calls), 9))
    a, b = scores.values()
    complete = (len(rows) == 12 and all(r["valid"] for r in rows))
    scores["advance"] = (complete and sum(bool(r.get("exact")) for r in rows) == 6
                         and b["false_pass"] < a["false_pass"] and b["true_pass"] >= a["true_pass"]
                         and b["estimated_cr"] <= 2 * a["estimated_cr"])
    return scores


async def run(output, recovery=False):
    if output.exists():
        raise ValueError("Use a fresh result path")
    provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"])
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        cfg = ArgoConfig(data_dir=base, providers={"evren": provider})
        cfg.models.temperature = 0
        cfg.models.reasoning_effort = "none"
        active = managed_turn(cfg, dict(name="custom:evren", model=D), {})
        async with LLMClient(active) as client:
            meter = Meter(client, recovery)
            for i, (name, old, fn, arg, witness, task, final, truth) in enumerate(cases()):
                if recovery and i < 3:
                    continue
                for arm in ("prefix", "selected")[::1 if i % 2 == 0 else -1]:
                    root = base / f"{i}-{arm}"
                    repo = root / "repo"
                    root.mkdir()
                    files = fixture(repo, name, old, fn, arg, witness)
                    config = ArgoConfig(workspace=repo, data_dir=root / "data", session_dir=root / "sessions",
                                        index_dir=root / "index", workflow_dir=root / "workflows",
                                        skill_dir=root / "skills", spool_dir=root / "spool")
                    config.ensure_dirs()
                    config.models.embedding_model = config.models.rerank_model = ""
                    start = len(meter.calls)
                    block = ""
                    row = dict(case=name, truth=truth, arm=arm)
                    if arm == "selected":
                        prompt = ("Copy the single line specifying the final required edge-case behavior verbatim. "
                                  "Include any correction prefix. Output only that line.\n" + task)
                        selection = await meter.chat([Message("user", prompt)])
                        line = (selection.message.content or "").strip()
                        row["exact"] = line == final
                        if line and line in task.splitlines() and len(line) <= 256:
                            block = delegated_criteria([line])
                    meter.review_start = len(meter.calls)
                    async with Agent(config, llm=meter) as parent:
                        result = await parent._review_worktree_diff(repo, files, task, max_iterations=2,
                                                                    criteria_block=block)
                    meter.review_start = None
                    row.update(passed=result["pass"], calls=meter.calls[start:],
                               valid=not meter.summary_requested and
                               (result["pass"] or result["text"].strip().startswith("VERDICT: FAIL")))
                    rows.append(row)
                    output.write_text(json.dumps(dict(protocol="004bf9b" if recovery else "3883191",
                                                      model=D, rows=rows,
                                                      scores=summarize(rows)), indent=2) + "\n")
                    print(len(rows), row, flush=True)
                    if not row["valid"]:
                        raise RuntimeError("Incomplete verdict")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=Path, required=True)
    parser.add_argument("--remaining", action="store_true", help="Run the separate three-pair follow-up")
    args = parser.parse_args()
    asyncio.run(run(args.live, args.remaining))
