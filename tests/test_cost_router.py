"""Cost-aware routing: per-run USD cap from [pricing] and downgrade-to-cheap under budget pressure."""
from __future__ import annotations

import json
from pathlib import Path

from argo.config import ArgoConfig
from argo.core.agent import Agent
from argo.core.router import ModelRouter, TurnSignal
from argo.core.types import LLMResponse, Message, ToolCall, Usage

PRICES = {"strong-x": {"input": 1.0, "output": 1.0}, "cheap-x": {"input": 0.01, "output": 0.01}}


def make_cfg(tmp_path: Path, cap: float) -> ArgoConfig:
    cfg = ArgoConfig(
        workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
        index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
        spool_dir=tmp_path / "p", max_iterations=6, compaction_threshold=0.95,
        reset_threshold=0.99, daily_token_budget=0, max_run_cost_usd=cap,
        cheap_model="cheap-x", router_policy="explore",
    )
    cfg.provider.model = "strong-x"
    cfg.model_prices = PRICES
    cfg.ensure_dirs()
    return cfg


class UsageLLM:
    def __init__(self, turns):
        self.turns = list(turns)
        self.models: list[str | None] = []

    async def chat(self, messages, tools=None, **kwargs):
        self.models.append(kwargs.get("model"))
        msg, usage, model = self.turns.pop(0)
        return LLMResponse(message=msg, usage=usage, model=model)

    async def embed(self, texts, model=None):
        return [[0.0] for _ in texts]

    async def rerank(self, query, docs, top_n=None):
        return list(range(len(docs)))


def tool_turn() -> Message:
    return Message(role="assistant", content=None,
                   tool_calls=[ToolCall(id="c0", name="glob", arguments=json.dumps({"pattern": "*.txt"}))])


# ---------------------------------------------------------------- router unit
def test_force_cheap_overrides_risk_and_explains():
    router = ModelRouter(strong="s", cheap="c", policy="explore")
    sig = TurnSignal(task_writes=True, force_cheap=True)
    assert router.choose(sig) == "c"
    assert "cost-aware" in router.reason(sig)


def test_force_cheap_without_distinct_cheap_falls_back():
    router = ModelRouter(strong="s", cheap="s", policy="off")
    sig = TurnSignal(task_writes=True, force_cheap=True)
    assert router.choose(sig) is None


def test_force_cheap_applies_even_without_explore_policy():
    router = ModelRouter(strong="s", cheap="c", policy="off")
    assert router.choose(TurnSignal(force_cheap=True)) == "c"


# ---------------------------------------------------------------- agent integration
async def test_run_stops_at_cost_cap(tmp_path):
    llm = UsageLLM([(tool_turn(), Usage(prompt_tokens=1000, completion_tokens=1000, total_tokens=2000),
                     "strong-x")])
    agent = Agent(make_cfg(tmp_path, cap=0.0001), llm=llm)
    async with agent:
        result = await agent.run("edit the file to fix the bug")
    assert result.stop_reason == "budget"
    budgets = [e for e in agent.events.history if e.type == "run_budget"]
    assert budgets and budgets[-1].data["reason"] == "run cost budget"
    assert budgets[-1].data["cost_usd"] >= 0.0001


async def test_run_downgrades_to_cheap_when_strong_exceeds_budget(tmp_path):
    # turn1 (risky task -> strong) costs 0.002; cap 0.0025 leaves 0.0005, enough for cheap but not strong.
    llm = UsageLLM([
        (tool_turn(), Usage(prompt_tokens=1000, completion_tokens=1000, total_tokens=2000), "strong-x"),
        (Message(role="assistant", content="done"), Usage(prompt_tokens=10, completion_tokens=5,
                                                          total_tokens=15), "cheap-x"),
    ])
    agent = Agent(make_cfg(tmp_path, cap=0.0025), llm=llm)
    async with agent:
        result = await agent.run("edit the file to fix the bug")
    assert result.stop_reason == "final"
    assert llm.models[0] is None, "first risky turn uses the strong default"
    assert llm.models[1] == "cheap-x", "second turn downgraded under budget pressure"
    routes = [e for e in agent.events.history if e.type == "model_route"]
    assert any("cost-aware" in e.data.get("reason", "") for e in routes)
    ends = [e for e in agent.events.history if e.type == "run_end"]
    assert ends and ends[-1].data["cost_usd"] > 0
