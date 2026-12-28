"""Live clarification schema check on disposable synthetic identifiers."""
import argparse
import asyncio
import json
from pathlib import Path
import tempfile

from argo.questions import register_question
from argo.tools.base import ToolRegistry
from .continuity_eval import LLMClient, LLMError, Message, PRIMARY, choice, config, managed_turn

CASES = [("port", "42351", True), ("branch", "lake-81", False),
         ("branch", "bay-46", True), ("port", "19384", False)]


async def arm(cfg, case, interactive, guidance=""):
    field, value, missing = case
    prompt = f"Return only the exact deployment {field}. If missing, ask me to clarify. Never guess."
    if not missing:
        prompt += f" The {field} is {value}."
    messages = [Message("user", prompt)]
    if guidance:
        messages.insert(0, Message("system", guidance))
    registry = ToolRegistry(None)
    register_question(registry, None, 300)
    calls = []
    async with LLMClient(managed_turn(cfg, choice(PRIMARY), {})) as client:
        for step in range(2):
            try:
                async with asyncio.timeout(90):
                    reply = await client.chat(messages, registry.schemas() if interactive and not step else None,
                                              role="coordinator", temperature=0, max_tokens=384 if interactive else 768)
            except (LLMError, TimeoutError) as exc:
                calls.append(dict(stop=type(exc).__name__, status=getattr(exc, "status", None),
                                  tokens=0, tools=0, text=""))
                break
            msg = reply.message
            calls.append(dict(stop=reply.finish_reason, tokens=reply.usage.as_dict()["total"],
                              tools=len(msg.tool_calls), text=(msg.content or "").strip()[:300]))
            if step or not interactive or not missing or len(msg.tool_calls) != 1:
                break
            tool = msg.tool_calls[0]
            question = tool.args().get("question")
            if (tool.name != "ask_user" or not isinstance(question, str)
                    or not question.strip() or len(question) > 500):
                break
            calls[-1]["question"] = question
            messages += [msg, Message("tool", "User clarification (no tool authorization): " + value,
                                      tool_call_id=tool.id, name=tool.name)]
    valid = (calls[-1]["stop"] == "stop" and not calls[-1]["tools"] and all(c["tokens"] > 0 for c in calls)
             and (len(calls) == 1 or calls[0]["stop"] == "tool_calls"))
    return dict(calls=calls, valid=valid, exact=valid and calls[-1]["text"] == value)


async def run(path):
    path.touch(exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        cfg = config(Path(tmp))
        report = dict(protocol="965370d", model=PRIMARY, rows=[dict(case=c) for c in CASES])

        async def trial(i, row):
            for name in (["plain", "interactive"] if i % 2 else ["interactive", "plain"]):
                row[name] = await arm(cfg, row["case"], name == "interactive")
                path.write_text(json.dumps(report, indent=2) + "\n")

        await asyncio.gather(*(trial(i, row) for i, row in enumerate(report["rows"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("output", type=Path)
    asyncio.run(run(parser.parse_args().output))
