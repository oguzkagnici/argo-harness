"""Official Anthropic Messages API wire helpers.

Uses documented API-key authentication (`x-api-key` + `anthropic-version`) only.
Does not use Claude.ai OAuth tokens or impersonate first-party CLI headers.
"""
from __future__ import annotations

import json
from typing import Any, Sequence

from ..core.types import Message, ToolCall, Usage

ANTHROPIC_VERSION = "2023-06-01"


def anthropic_headers(api_key: str) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "anthropic-version": ANTHROPIC_VERSION,
    }
    if api_key:
        headers["x-api-key"] = api_key
    return headers


def anthropic_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Convert chat-completions tool schemas to Anthropic Messages tool specs."""
    out: list[dict[str, Any]] = []
    for tool in tools or []:
        fn = tool.get("function", tool)
        name = fn.get("name")
        if not name:
            continue
        out.append({
            "name": name,
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return out


def _image_block(url: str) -> dict[str, Any]:
    if url.startswith("data:") and ";base64," in url:
        header, _, data = url[5:].partition(";base64,")
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": header or "image/png", "data": data},
        }
    return {"type": "image", "source": {"type": "url", "url": url}}


def _tool_input(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def messages_to_anthropic(messages: Sequence[Message]) -> tuple[str, list[dict[str, Any]]]:
    """Convert internal messages to ``(system_prompt, anthropic_messages)``.

    System messages become the top-level ``system`` field; consecutive tool
    results are grouped into a single ``user`` turn containing ``tool_result``
    blocks as required by the Messages API.
    """
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []
    for msg in messages:
        if msg.internal:
            continue
        if msg.role == "system":
            if msg.content:
                system_parts.append(msg.content)
        elif msg.role == "user":
            blocks: list[dict[str, Any]] = []
            if msg.content:
                blocks.append({"type": "text", "text": msg.content})
            for image in msg.images:
                blocks.append(_image_block(image))
            content = blocks or [{"type": "text", "text": ""}]
            if out and out[-1]["role"] == "user":
                out[-1]["content"].extend(content)
            else:
                out.append({"role": "user", "content": content})
        elif msg.role == "assistant":
            blocks = []
            if msg.content:
                blocks.append({"type": "text", "text": msg.content})
            for call in msg.tool_calls:
                blocks.append({
                    "type": "tool_use",
                    "id": call.id,
                    "name": call.name,
                    "input": _tool_input(call.arguments),
                })
            if blocks:
                out.append({"role": "assistant", "content": blocks})
        elif msg.role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": msg.tool_call_id or "",
                "content": msg.content or "",
            }
            if out and out[-1]["role"] == "user":
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return "\n\n".join(system_parts), out


def usage_from_anthropic(raw: dict[str, Any] | None) -> Usage:
    raw = raw or {}
    prompt = int(raw.get("input_tokens") or 0)
    completion = int(raw.get("output_tokens") or 0)
    cached = int(raw.get("cache_read_input_tokens") or 0)
    prompt += cached + int(raw.get("cache_creation_input_tokens") or 0)
    return Usage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        cached_tokens=cached,
    )


def map_stop_reason(reason: str | None) -> str:
    if reason == "max_tokens":
        return "length"
    if reason == "tool_use":
        return "tool_calls"
    if reason in ("end_turn", "stop_sequence", None, ""):
        return "stop"
    return reason


def parse_anthropic(data: dict[str, Any]) -> tuple[Message, str]:
    """Assemble a Message and finish_reason from a Messages API response body."""
    texts: list[str] = []
    reasoning: list[str] = []
    calls: list[ToolCall] = []
    for block in data.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and block.get("text"):
            texts.append(block["text"])
        elif kind == "thinking" and block.get("thinking"):
            reasoning.append(block["thinking"])
        elif kind == "tool_use":
            if not block.get("id") or not block.get("name") or not isinstance(block.get("input"), dict):
                raise ValueError("Invalid tool block")
            calls.append(ToolCall(
                id=block.get("id") or "",
                name=block.get("name") or "",
                arguments=json.dumps(block.get("input") or {}),
            ))
    msg = Message(
        role="assistant",
        content="".join(texts) or None,
        tool_calls=calls,
        reasoning="".join(reasoning) or None,
    )
    finish = map_stop_reason(data.get("stop_reason"))
    if not data.get("stop_reason") or bool(calls) != (finish == "tool_calls"):
        raise ValueError("Incomplete response")
    return msg, finish


def anthropic_tool_choice(choice: Any) -> dict[str, Any] | None:
    if choice is None or choice == "auto":
        return {"type": "auto"}
    if choice == "required":
        return {"type": "any"}
    if choice == "none":
        return {"type": "none"}
    if isinstance(choice, dict):
        if choice.get("type") == "function" and isinstance(choice.get("function"), dict):
            name = choice["function"].get("name")
            if name:
                return {"type": "tool", "name": name}
        return choice
    return None
