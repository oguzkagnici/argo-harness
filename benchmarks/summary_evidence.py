"""Replay seeded mistakes through two compactions without a provider."""
import asyncio
import json

from argo.config import ArgoConfig
from argo.core.context import ContextManager
from argo.core.tokens import estimate_tokens
from argo.core.types import Message, LLMResponse, Usage


class Script:
    def __init__(self):
        self.prompts = []

    async def chat(self, messages, **kwargs):
        self.prompts.append(messages[0].content)
        return LLMResponse(Message("assistant", self.summary), Usage())


async def trial(enabled):
    cfg = ArgoConfig()
    if hasattr(cfg, "compact_check_evidence"):
        cfg.compact_check_evidence = enabled
    script = Script()
    manager = ContextManager(cfg, llm=script)
    history = [Message("system", "Keep the original task.")]
    rows = []
    for i in (1, 2):
        old, new = f"/tmp/v{i}", f"/tmp/release{i}"
        history.extend([Message("user", f"output={old}\nlimit={i}"),
                        Message("user", f"output={new}\nlimit={i+10}")])
        for n, failed in enumerate((True, False, None), 1):
            result = Message("tool", "test output", name="check", tool_call_id=str(n))
            if hasattr(result, "tool_error"):
                result.tool_error = failed
            history.append(result)
        history.append(Message("assistant", "Recent exchange " * 100))
        mistakes = [f"output={old}", f"limit={i}", "Tool #1: succeeded"]
        controls = [f"output={new}", f"limit={i+10}", "Tool #2: succeeded",
                    "Tool #3: succeeded", "Tool #1: failed", "other=1"]
        script.summary = "\n".join(mistakes + controls)
        original = repr(history)
        result = await manager.compact(history, keep_recent_tokens=50)
        assert original == repr(history) and result is not history
        block = result[1].content
        flagged = [line for line in block.splitlines() if line.startswith("[Verify ")]
        rows.append(dict(detected=sum(any(line.endswith("] " + m) for line in flagged) for m in mistakes),
                         false_flags=sum(any(line.endswith("] " + c) for line in flagged) for c in controls),
                         tokens=estimate_tokens(block) + estimate_tokens(script.prompts[-1])))
        history = result
    return dict(calls=len(script.prompts), rounds=rows)


async def run():
    return {name: await trial(flag) for name, flag in (("ledger", False), ("checked", True))}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
