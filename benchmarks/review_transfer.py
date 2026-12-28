"""Offline transport probe through a real Git diff and Argo's worktree reviewer."""
import asyncio
import json
from pathlib import Path
import tempfile

from argo.config import ArgoConfig
from argo.core.agent import Agent
from argo.core.types import LLMResponse, Message, Usage
from benchmarks.reviewer_router import git

RULE = "Retain the original timezone when formatting an event."


class Probe:
    async def chat(self, messages, tools=None, **kwargs):
        brief = next(m.content for m in messages if m.role == "user")
        self.delivered = brief.split("The subagent was asked to: ", 1)[1].split("\nJudge the diff", 1)[0]
        self.tools = sorted(t["function"]["name"] for t in tools)
        if "+    return event.isoformat()" not in brief:
            raise AssertionError("Missing Git diff")
        return LLMResponse(Message("assistant", "VERDICT: FAIL\nTransport probe."), Usage())

    async def embed(self, texts, **kwargs):
        return []


async def run():
    intro = "Update event formatting. "
    filler = "The calendar and its export queue share this helper. " * 18
    tasks = {"short": intro + RULE, "early": intro + RULE + filler * 2,
             "middle": intro + filler + RULE + filler, "late": intro + filler * 2 + RULE,
             "boundary": intro.ljust(2048 - len(RULE), ".") + RULE,
             "overflow": intro.ljust(4000, ".") + RULE}
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        repo = root / "calendar"
        repo.mkdir()
        git(repo, "init", "-q")
        source = repo / "calendar_export.py"
        source.write_text("def render(event):\n    return str(event)\n")
        git(repo, "add", source.name)
        git(repo, "-c", "user.email=probe@example.org", "-c", "user.name=probe", "commit", "-qm", "base")
        source.write_text("def render(event):\n    return event.isoformat()\n")
        cfg = ArgoConfig(workspace=repo, data_dir=root / "data", session_dir=root / "sessions",
                         index_dir=root / "index", workflow_dir=root / "workflows",
                         skill_dir=root / "skills", spool_dir=root / "spool")
        cfg.ensure_dirs()
        cfg.models.embedding_model = cfg.models.rerank_model = ""
        rows = {}
        probe = Probe()
        async with Agent(cfg, llm=probe) as agent:
            for label, task in tasks.items():
                probe.delivered = None
                result = await agent._review_worktree_diff(repo, [source.name], task)
                if result["pass"] or not probe.delivered or not task.startswith(probe.delivered):
                    raise AssertionError("Unexpected review or altered assignment")
                rows[label] = dict(sent=len(probe.delivered), original=len(task),
                                   retained=RULE in probe.delivered, tools=probe.tools)
    return rows


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
