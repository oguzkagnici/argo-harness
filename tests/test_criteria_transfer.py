import json
from pathlib import Path

import pytest

from argo.config import ArgoConfig
from argo.core.agent import delegated_criteria
from argo.core.context import ContextManager
from argo.core.types import Message
from benchmarks.criteria_transfer import Script, run


async def test_delegation_and_worktree_reviews():
    results = Path(__file__).resolve().parents[1] / "benchmarks/results/criteria_transfer_20261228.json"
    expected = json.loads(results.read_text())
    assert await run(False) == expected["plain"]
    structured = await run()
    assert structured == expected["structured"]
    assert all(all(stages.values()) for stages in structured.values())


def test_criteria_bounds_and_redaction():
    assert not delegated_criteria(None)
    for invalid in ("goal", [], [" "], [7], ["a"] * 9, ["x" * 257], ["x" * 250] * 5):
        with pytest.raises(ValueError):
            delegated_criteria(invalid)
    assert "sensitive123" not in delegated_criteria(["Bearer sensitive123"])


async def test_criteria_stay_user_scoped(tmp_path):
    marker = "Preserve invoice ID 12345678."
    block = delegated_criteria([marker])
    prompts = []

    class Recorder(Script):
        async def chat(self, messages, **kwargs):
            prompts.extend(m.content for m in messages)
            return await super().chat(messages, **kwargs)

    cfg = ArgoConfig(session_dir=tmp_path)
    manager = ContextManager(cfg, llm=Recorder())
    manager.criteria = block
    messages = [Message("user", block + "\n\nCheck invoices.")]
    for _ in range(2):
        messages += [Message("assistant", "Progress " * 100) for _ in range(8)]
        messages = await manager.compact(messages, keep_recent_tokens=100)
        artifact, messages = await manager.make_handoff(messages)
        assert artifact.count(marker) == 1
        assert [m.role for m in messages if marker in (m.content or "")] == ["user"]
    assert prompts and "Check invoices." in prompts[0]
    assert all(marker not in prompt for prompt in prompts)
    other = ContextManager(cfg, llm=Recorder())
    artifact, messages = await other.make_handoff([Message("user", "Separate task")])
    assert marker not in artifact
    assert all(marker not in m.content for m in messages)
