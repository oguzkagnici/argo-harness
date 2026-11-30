"""policy.shell/network=ask must fail closed when no approval mechanism is configured."""
from __future__ import annotations

import asyncio
from pathlib import Path

from argo.config import ArgoConfig
from argo.core.types import ToolResult
from argo.tools.base import ToolContext, ToolRegistry


def make_ctx(tmp_path: Path, *, shell: str = "auto", network: str = "auto") -> ToolContext:
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p")
    cfg.policy.shell = shell
    cfg.policy.network = network
    return ToolContext(cfg=cfg)


def registry(ctx: ToolContext, category: str) -> ToolRegistry:
    reg = ToolRegistry(ctx)
    reg.add("op", "test op", {"type": "object", "properties": {}},
            lambda c: ToolResult("ran"), read_only=False, category=category)
    return reg


def test_shell_ask_without_approval_fails_closed(tmp_path):
    ctx = make_ctx(tmp_path, shell="ask")
    result = asyncio.run(registry(ctx, "shell").execute("op", {}))
    assert result.is_error and "no approval mechanism" in result.content


def test_network_ask_without_approval_fails_closed(tmp_path):
    ctx = make_ctx(tmp_path, network="ask")
    result = asyncio.run(registry(ctx, "network").execute("op", {}))
    assert result.is_error and "no approval mechanism" in result.content


def test_ask_with_approval_callback_runs(tmp_path):
    ctx = make_ctx(tmp_path, shell="ask")
    ctx.approvals = lambda tool, args, reason: True
    result = asyncio.run(registry(ctx, "shell").execute("op", {}))
    assert not result.is_error and result.content == "ran"


def test_ask_with_denying_callback_blocks(tmp_path):
    ctx = make_ctx(tmp_path, shell="ask")
    ctx.approvals = lambda tool, args, reason: False
    result = asyncio.run(registry(ctx, "shell").execute("op", {}))
    assert result.is_error and "denied by policy" in result.content


def test_mutating_tool_without_policy_ask_still_runs(tmp_path):
    # default behaviour must not regress: a mutating tool with no gate and no explicit "ask" proceeds.
    ctx = make_ctx(tmp_path, shell="auto")
    result = asyncio.run(registry(ctx, "shell").execute("op", {}))
    assert not result.is_error and result.content == "ran"


def test_shell_deny_still_blocks(tmp_path):
    ctx = make_ctx(tmp_path, shell="deny")
    result = asyncio.run(registry(ctx, "shell").execute("op", {}))
    assert result.is_error and "policy.shell=deny" in result.content
