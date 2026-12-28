"""Measure exact delivery under forced summary loss, without a network."""
import asyncio
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from argo.config import ArgoConfig
from argo.core.agent import Agent
from argo.core.types import Message, LLMResponse, Usage, ToolCall
from benchmarks.reviewer_router import git

RULES = ["Keep whitespace intact.", "Return names in their original order."]


class Script:
    async def chat(self, messages, tools=None, **kwargs):
        user = next(m.content for m in messages if m.role == "user")
        reply = Message("assistant", "Work continues.")
        if not tools:
            return LLMResponse(reply, Usage())
        if "independent code reviewer" in user:
            reply.content = "VERDICT: FAIL\nRecheck the output."
        elif "isolated git worktree" in user and not any(m.role == "tool" for m in messages):
            if "Fix them now" not in user:
                args = dict(path="app.txt", old_text="before", new_text="after")
                reply = Message("assistant", tool_calls=[ToolCall("edit", "edit_file", json.dumps(args))])
        return LLMResponse(reply, Usage())

    async def embed(self, texts, **kwargs):
        return []


async def trial(root, position, structured):
    repo = root / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "probe")
    git(repo, "config", "user.email", "probe@example.org")
    (repo / "app.txt").write_text("before\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    cfg = ArgoConfig(workspace=repo, data_dir=root / "data", session_dir=root / "sessions",
                     index_dir=root / "index", workflow_dir=root / "workflows",
                     skill_dir=root / "skills", spool_dir=root / "spool")
    cfg.ensure_dirs()
    cfg.models.embedding_model = cfg.models.rerank_model = ""
    paragraphs = ["Background about export formats. " * 80] * 2
    args = dict(isolate=True, review_changes=True, repair_attempts=1)
    if structured:
        args["acceptance_criteria"] = RULES
    else:
        paragraphs.insert(position, "\n".join(RULES))
    args["task"] = "Update app.txt.\n" + "\n".join(paragraphs)
    stages = {}
    original = Agent.run

    def check(text):
        return all(rule in text for rule in RULES)

    async def probe(agent, *a, **kw):
        result = await original(agent, *a, **kw)
        user = next(m.content for m in agent.messages if m.role == "user")
        if agent.role == "reviewer":
            stages["recheck" if "review" in stages else "review"] = check(user)
        elif "child" in stages:
            stages["repair"] = check(user)
        else:
            stages["child"] = check(user)
            history = agent.messages + [Message("assistant", "More progress. " * 80) for _ in range(20)]
            compact = await agent.ctxmgr.compact(history, keep_recent_tokens=100)
            assert compact is not history
            stages["compaction"] = check("\n".join(m.content or "" for m in compact))
            handoff, tail = await agent.ctxmgr.make_handoff(compact)
            assert Path(agent.ctxmgr.stats.history[-1]["handoff"]).read_text() == handoff
            stages["artifact"] = check(handoff)
            stages["resumed"] = check("\n".join(m.content or "" for m in tail))
        return result

    async with Agent(cfg, llm=Script()) as parent:
        await parent.run("Prepare to delegate")
        with patch.object(Agent, "run", probe):
            result = await parent.registry.execute("spawn_subagent", args)
        assert len(stages) == 7, result.content[:300]
    return stages


async def run(structured=True):
    with tempfile.TemporaryDirectory() as root:
        return {name: await trial(Path(root) / name, i, structured)
                for i, name in enumerate(("early", "middle", "late"))}


if __name__ == "__main__":
    print(json.dumps({name: asyncio.run(run(flag)) for name, flag in (("plain", False), ("structured", True))},
                     indent=2))
