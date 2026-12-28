"""Async OpenAI-compatible client: chat (streaming + tools), embeddings, rerank.

Works with any endpoint implementing /chat/completions, /embeddings, /rerank
(vLLM, OpenAI, DeepSeek, Together, OpenRouter, Ollama, vLLM gateways...).
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import time
import uuid
from contextlib import aclosing
from dataclasses import replace
from email.utils import parsedate_to_datetime
from typing import Any, AsyncIterator, Sequence

import httpx

from ..config import ArgoConfig, ProviderConfig
from ..core.tokens import estimate_payload
from ..core.types import LLMResponse, Message, ToolCall, Usage
from .anthropic import (
    anthropic_tool_choice,
    anthropic_tools,
    map_stop_reason,
    messages_to_anthropic,
    parse_anthropic,
    usage_from_anthropic,
)
from .health import admission, succeeded
from .capacity import CapacityExceeded, Reservation


_SEMAPHORES: dict[tuple[int, str, int], asyncio.Semaphore] = {}


def provider_concurrency() -> int:
    """Max in-flight provider requests per event loop (``ARGO_MAX_CONCURRENCY``, default 2).

    The harness and an interactive session often share one rate-limited key; a hard cap plus jittered
    backoff is what keeps one process from starving the other (429 storms observed in practice).
    """
    try:
        return max(1, int(os.environ.get("ARGO_MAX_CONCURRENCY", "2")))
    except ValueError:
        return 2


def _limiter(provider: ProviderConfig | None = None) -> asyncio.Semaphore:
    limit = (provider.max_concurrency if provider else None) or provider_concurrency()
    key = (id(asyncio.get_running_loop()), provider.capacity_group if provider else "", limit)
    sem = _SEMAPHORES.get(key)
    if sem is None:
        sem = asyncio.Semaphore(limit)
        _SEMAPHORES[key] = sem
    return sem


def backoff_delay(attempt: int, retry_after: str | None = None) -> float:
    """Honor Retry-After when present, else exponential backoff with jitter (capped at 60 s)."""
    if retry_after:
        try:
            return min(max(float(retry_after), 0.5), 60.0)
        except ValueError:
            pass
    base = min(60.0, float(2 ** attempt))
    return min(60.0, base * (0.75 + random.random() * 0.5))


class LLMError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body

    @property
    def context_overflow(self) -> bool:
        if self.status not in (None, 400, 413, 422):
            return False
        try:
            error = json.loads(self.body)
        except (TypeError, ValueError):
            message = self.body or str(self)
        else:
            if isinstance(error, dict):
                error = error.get("error", error)
            if isinstance(error, dict):
                codes = {"context_length_exceeded", "context_window_exceeded", "max_context_length_exceeded"}
                if any(str(error.get(key, "")).lower() in codes for key in ("code", "type")):
                    return True
                message = str(error.get("message", ""))
            else:
                message = error if isinstance(error, str) else ""
        message = message.lower()
        return ("maximum context length" in message or "context length exceeded" in message
                or "prompt is too long" in message
                or ("context window" in message and ("exceed" in message or "too long" in message)))


class StreamDelta:
    __slots__ = ("text", "reasoning", "tool_call", "done", "final")

    def __init__(self, text: str = "", reasoning: str = "", tool_call: dict | None = None, done: bool = False):
        self.text = text
        self.reasoning = reasoning
        self.tool_call = tool_call
        self.done = done
        self.final = None


def responses_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Convert chat-completions tool schemas to the Responses API flat tool shape."""
    out: list[dict[str, Any]] = []
    for tool in tools or []:
        fn = tool.get("function", tool)
        if not fn.get("name"):
            continue
        out.append({
            "type": "function",
            "name": fn["name"],
            "description": fn.get("description", ""),
            "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return out


def messages_to_responses(messages: Sequence[Message]) -> tuple[str, list[dict[str, Any]]]:
    """Convert internal messages to (instructions, Responses input items).

    System messages become top-level instructions; assistant tool calls replay as
    function_call items and tool results as function_call_output items.
    """
    instructions: list[str] = []
    items: list[dict[str, Any]] = []
    for msg in messages:
        if msg.internal:
            continue
        if msg.role == "system":
            if msg.content:
                instructions.append(msg.content)
        elif msg.role == "user":
            content: list[dict[str, Any]] = []
            if msg.content:
                content.append({"type": "input_text", "text": msg.content})
            for image in msg.images:
                content.append({"type": "input_image", "image_url": image, "detail": "auto"})
            items.append({"role": "user", "content": content or [{"type": "input_text", "text": ""}]})
        elif msg.role == "assistant":
            if msg.content:
                items.append({"role": "assistant",
                              "content": [{"type": "input_text", "text": msg.content}]})
            for call in msg.tool_calls:
                items.append({"type": "function_call", "call_id": call.id, "name": call.name,
                              "arguments": call.arguments or "{}"})
        elif msg.role == "tool":
            items.append({"type": "function_call_output", "call_id": msg.tool_call_id or "",
                          "output": msg.content or ""})
    return "\n\n".join(instructions), items


def usage_from_responses(raw: dict[str, Any] | None) -> Usage:
    raw = raw or {}
    prompt = int(raw.get("input_tokens") or 0)
    completion = int(raw.get("output_tokens") or 0)
    idet = raw.get("input_tokens_details") or {}
    odet = raw.get("output_tokens_details") or {}
    return Usage(prompt_tokens=prompt, completion_tokens=completion,
                 total_tokens=int(raw.get("total_tokens") or (prompt + completion)),
                 cached_tokens=int(idet.get("cached_tokens") or 0),
                 reasoning_tokens=int(odet.get("reasoning_tokens") or 0))


def parse_responses(data: dict[str, Any]) -> tuple[Message, str]:
    """Assemble a Message and finish_reason from a Responses API object."""
    texts: list[str] = []
    reasoning: list[str] = []
    calls: list[ToolCall] = []
    for item in data.get("output") or []:
        kind = item.get("type")
        if kind == "message":
            for part in item.get("content") or []:
                if part.get("type") in ("output_text", "text") and part.get("text"):
                    texts.append(part["text"])
        elif kind == "reasoning":
            for part in item.get("content") or []:
                if part.get("type") in ("reasoning_text", "text") and part.get("text"):
                    reasoning.append(part["text"])
            for part in item.get("summary") or []:
                if part.get("text"):
                    reasoning.append(part["text"])
        elif kind == "function_call":
            calls.append(ToolCall(id=item.get("call_id") or item.get("id") or "",
                                  name=item.get("name", ""),
                                  arguments=item.get("arguments") or "{}"))
    msg = Message(role="assistant", content="".join(texts) or None,
                  tool_calls=calls, reasoning="".join(reasoning) or None)
    status = data.get("status") or "completed"
    if status == "incomplete" or data.get("incomplete_details"):
        finish = "length"
    elif calls:
        finish = "tool_calls"
    else:
        finish = "stop"
    return msg, finish


class LLMClient:
    def __init__(self, cfg: ArgoConfig, client: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self._client = client
        self._owns = client is None
        self._connections: dict[str, LLMClient] = {}

    async def __aenter__(self) -> "LLMClient":
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=30.0))
        return self

    async def __aexit__(self, *exc: Any) -> None:
        for connection in self._connections.values():
            await connection.__aexit__(*exc)
        self._connections.clear()
        if self._owns and self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=30.0))
            self._owns = True
        return self._client

    def _headers(self) -> dict[str, str]:
        return self.cfg.provider.headers

    def _resolve_chat(self, kwargs: dict[str, Any]) -> tuple["LLMClient", str | None]:
        """Select a connection without changing the default used by concurrent requests."""
        selector = kwargs.get("model") or self.cfg.provider.model
        if not selector.startswith("provider://"):
            return self, None
        name, _, model = selector.removeprefix("provider://").partition("/")
        if name not in self.cfg.providers or not model.strip():
            raise LLMError("Expected provider://NAME/MODEL with a configured provider")
        if name not in self._connections:
            connection = self.cfg.providers[name]
            key = os.getenv(connection.env_key, "") if connection.env_key else connection.api_key
            if connection.env_key and not key.strip():
                raise LLMError(f"Missing credential for provider {name}")
            config = replace(self.cfg, provider=replace(connection, api_key=key))
            # A caller-supplied default client may have its own auth, cookies or proxy settings.
            self._connections[name] = LLMClient(config)
        kwargs["model"] = model
        return self._connections[name], selector

    @staticmethod
    async def _cooldown(ticket: Reservation, response: httpx.Response) -> None:
        value = response.headers.get("retry-after", "60")
        try:
            if value.replace(".", "", 1).isdigit():
                delay = float(value)
            else:
                delay = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, OverflowError, TypeError):
            delay = 60.0
        await asyncio.to_thread(ticket.cooldown, max(1.0, delay))

    async def _pace(self) -> None:
        delay = float(getattr(self.cfg, "low_priority_pacing", 0.0) or 0.0)
        if delay > 0:
            await asyncio.sleep(delay)

    def _observe_limits(self, response: httpx.Response) -> None:
        snapshot = self.cfg.provider.rate_snapshot
        if snapshot is None:
            return
        values = {}
        for unit in ("tokens", "requests"):
            raw = response.headers.get("x-ratelimit-remaining-" + unit, "")
            if not raw and self.cfg.provider.wire_api == "anthropic":
                raw = response.headers.get(f"anthropic-ratelimit-{unit}-remaining", "")
            if raw.isascii() and raw.isdigit() and len(raw) <= 18:
                values[unit] = int(raw)
        for field in ("tokens", "requests", "observed_at"):
            snapshot.pop(field, None)
        if values:
            snapshot.update(values, observed_at=time.time())

    async def _post(self, path: str, payload: dict[str, Any], retries: int = 6, *,
                    ticket: Reservation | None = None) -> dict[str, Any]:
        if ticket:
            retries = 1
        await self._pace()
        url = f"{self.cfg.provider.base_url}{path}"
        last: Exception | None = None
        for attempt in range(retries):
            try:
                async with _limiter(self.cfg.provider):
                    if ticket:
                        await asyncio.to_thread(ticket.acquire)
                    resp = await self.client.post(url, headers=self._headers(), json=payload)
                    self._observe_limits(resp)
                    if ticket and resp.status_code == 429:
                        await self._cooldown(ticket, resp)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    await asyncio.sleep(backoff_delay(attempt, resp.headers.get("retry-after")))
                    continue
                if resp.status_code >= 400:
                    raise LLMError(f"{resp.status_code} from {url}", resp.status_code, resp.text[:2000])
                data = resp.json()
                if isinstance(data, dict) and data.get("error"):
                    raise LLMError(f"Provider reported an error from {url}", body=json.dumps(data["error"]))
                return data
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = exc
                if attempt < retries - 1:
                    await asyncio.sleep(min(2 ** attempt, 15))
                    continue
                raise LLMError(f"transport error: {exc}") from exc
        raise LLMError(f"request failed: {last}")

    def _base_payload(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                      **kwargs: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": kwargs.get("model") or self.cfg.provider.model,
            "messages": [m.to_openai() for m in messages if not m.internal],
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = kwargs.get("tool_choice", "auto")
        temp = kwargs.get("temperature", self.cfg.models.temperature)
        if temp is not None:
            payload["temperature"] = temp
        if kwargs.get("max_tokens") or self.cfg.models.max_output_tokens:
            payload["max_tokens"] = kwargs.get("max_tokens") or self.cfg.models.max_output_tokens
        for key in ("top_p", "stop", "seed", "presence_penalty", "frequency_penalty", "response_format"):
            if kwargs.get(key) is not None:
                payload[key] = kwargs[key]
        effort = kwargs.get("reasoning_effort") or self.cfg.models.reasoning_effort
        if effort:
            payload["reasoning_effort"] = effort
        return payload

    async def chat(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None = None,
                   **kwargs: Any) -> LLMResponse:
        async with aclosing(self._route(messages, tools, kwargs, streaming=False)) as results:
            async for delta in results:
                if delta.final is not None:
                    return delta.final
        raise LLMError("No model response")

    async def _route(self, messages, tools, kwargs, *, streaming: bool) -> AsyncIterator[StreamDelta]:
        role = kwargs.pop("role", None)
        events = kwargs.pop("route_events", None)
        choices = self.cfg.roles.get(role) or [kwargs.get("model") or self.cfg.provider.model]
        required = set()
        if tools:
            required.add("tools")
        if streaming:
            required.add("stream")
        if any(message.images for message in messages if not message.internal):
            required.add("images")

        last = None
        for choice in choices:
            options = dict(kwargs, model=choice)
            connection, selector = self._resolve_chat(options)
            provider = connection.cfg.provider
            if not required.issubset(provider.capabilities):
                if self.cfg.rate_only_fallback:
                    raise LLMError("Provider lacks required capabilities")
                last = LLMError("Provider lacks required capabilities")
                if events:
                    events.emit("model_route", role=role, model=choice, reason="missing capability")
                continue
            ticket = None
            if provider.rpm or provider.tpm or self.cfg.roles or provider.rate_snapshot is not None:
                estimate = estimate_payload([m for m in messages if not m.internal], tools)
                estimate += options.get("max_tokens") or self.cfg.models.max_output_tokens
                ticket = Reservation(self.cfg.data_dir, provider, estimate, role in ("coordinator", "engineer"))
                options["ticket"] = ticket
            delivered = False
            try:
                with admission(provider.rate_snapshot, ticket.tokens if ticket else 0):
                    if events:
                        events.emit("model_route", role=role, model=choice, reason="attempt")
                    if streaming:
                        async with aclosing(connection._stream_chat(messages, tools, **options)) as stream:
                            async for delta in stream:
                                delivered = True
                                if delta.final is not None:
                                    await self._account(delta.final, selector, ticket, provider.usage_label)
                                    succeeded(provider.rate_snapshot)
                                yield delta
                    else:
                        result = await connection._chat(messages, tools, **options)
                        await self._account(result, selector, ticket, provider.usage_label)
                        succeeded(provider.rate_snapshot)
                        done = StreamDelta(done=True)
                        done.final = result
                        yield done
                    return
            except CapacityExceeded as exc:
                last = LLMError(str(exc), 429)
                if events:
                    events.emit("model_route", role=role, model=choice, reason=str(exc), status=429)
                continue
            except LLMError as exc:
                if self.cfg.rate_only_fallback and exc.status != 429:
                    raise
                if delivered or (exc.status not in (429, 500, 502, 503, 504)
                                 and not isinstance(exc.__cause__, httpx.TransportError)):
                    raise
                last = exc
            if events:
                events.emit("model_route", role=role, model=choice, reason="unavailable", status=last.status)
        raise last or LLMError("No eligible model")

    @staticmethod
    async def _account(result: LLMResponse, selector: str | None, ticket: Reservation | None,
                       label: str = "") -> None:
        result.provider_label = label or (selector.removeprefix("provider://").partition("/")[0] if selector else "Default route")
        if selector:
            result.model = selector
        if ticket:
            usage = result.usage
            await asyncio.to_thread(ticket.reconcile, usage.total_tokens or usage.prompt_tokens + usage.completion_tokens)

    async def _chat(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                    **kwargs: Any) -> LLMResponse:
        if self.cfg.provider.wire_api == "responses":
            return await self._chat_responses(messages, tools, **kwargs)
        if self.cfg.provider.wire_api == "anthropic":
            return await self._chat_anthropic(messages, tools, **kwargs)
        payload = self._base_payload(messages, tools, **kwargs)
        started = time.monotonic()
        data = await self._post("/chat/completions", payload, ticket=kwargs.get("ticket"))
        choice = (data.get("choices") or [{}])[0]
        msg = Message.from_openai(choice.get("message") or {})
        return LLMResponse(
            message=msg,
            usage=Usage.from_openai(data.get("usage")),
            finish_reason=choice.get("finish_reason") or "stop",
            raw=data,
            latency_s=time.monotonic() - started,
            model=data.get("model", payload["model"]),
        )

    def _responses_payload(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                           **kwargs: Any) -> dict[str, Any]:
        instructions, items = messages_to_responses(messages)
        payload: dict[str, Any] = {
            "model": kwargs.get("model") or self.cfg.provider.model,
            "input": items,
        }
        if instructions:
            payload["instructions"] = instructions
        converted = responses_tools(tools)
        if converted:
            payload["tools"] = converted
            payload["tool_choice"] = kwargs.get("tool_choice", "auto")
        temp = kwargs.get("temperature", self.cfg.models.temperature)
        if temp is not None:
            payload["temperature"] = temp
        max_out = kwargs.get("max_tokens") or self.cfg.models.max_output_tokens
        if max_out:
            payload["max_output_tokens"] = max_out
        if kwargs.get("top_p") is not None:
            payload["top_p"] = kwargs["top_p"]
        effort = kwargs.get("reasoning_effort") or self.cfg.models.reasoning_effort
        if effort:
            payload["reasoning"] = {"effort": effort}
        if kwargs.get("response_format") is not None:
            payload["text"] = {"format": kwargs["response_format"]}
        return payload

    async def _chat_responses(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                              **kwargs: Any) -> LLMResponse:
        payload = self._responses_payload(messages, tools, **kwargs)
        started = time.monotonic()
        data = await self._post("/responses", payload, ticket=kwargs.get("ticket"))
        msg, finish = parse_responses(data)
        return LLMResponse(message=msg, usage=usage_from_responses(data.get("usage")),
                           finish_reason=finish, raw=data, latency_s=time.monotonic() - started,
                           model=data.get("model", payload["model"]))

    async def _stream_frames(self, path: str, payload: dict[str, Any],
                             ticket: Reservation | None = None) -> AsyncIterator[dict[str, Any]]:
        url = f"{self.cfg.provider.base_url}{path}"
        received_data = False
        attempts = 1 if ticket else 6
        for attempt in range(attempts):
            try:
                async with _limiter(self.cfg.provider):
                    if ticket:
                        await asyncio.to_thread(ticket.acquire)
                    async with self.client.stream("POST", url, headers=self._headers(), json=payload) as resp:
                        self._observe_limits(resp)
                        if ticket and resp.status_code == 429:
                            await self._cooldown(ticket, resp)
                        if resp.status_code >= 400:
                            body = (await resp.aread()).decode("utf-8", "replace")[:2000]
                            if resp.status_code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                                raise LLMError(f"{resp.status_code} from {url}", resp.status_code, body)
                            retry_after = resp.headers.get("retry-after")
                        else:
                            async for line in resp.aiter_lines():
                                if not line.startswith("data:"):
                                    continue
                                chunk = line[5:].strip()
                                if chunk == "[DONE]":
                                    return
                                try:
                                    frame = json.loads(chunk)
                                except json.JSONDecodeError:
                                    if path == "/messages":
                                        raise LLMError("Malformed Anthropic stream event") from None
                                    continue
                                if isinstance(frame, dict):
                                    received_data = True
                                    yield frame
                            return
                await asyncio.sleep(backoff_delay(attempt, retry_after))
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if received_data or attempt == attempts - 1:
                    raise LLMError(f"transport error: {exc}") from exc
                await asyncio.sleep(backoff_delay(attempt))

    async def _stream_responses(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                                **kwargs: Any) -> AsyncIterator[StreamDelta]:
        payload = self._responses_payload(messages, tools, **kwargs)
        payload["stream"] = True
        started = time.monotonic()
        calls: dict[int, dict[str, str]] = {}
        completed: dict[str, Any] | None = None
        model = payload["model"]

        async with aclosing(self._stream_frames("/responses", payload, kwargs.get("ticket"))) as frames:
            async for event in frames:
                kind = event.get("type", "")
                if kind == "response.reasoning_text.delta" and event.get("delta"):
                    yield StreamDelta(reasoning=event["delta"])
                elif kind == "response.output_text.delta" and event.get("delta"):
                    yield StreamDelta(text=event["delta"])
                elif kind == "response.output_item.added":
                    item = event.get("item") or {}
                    if item.get("type") == "function_call":
                        idx = int(event.get("output_index", len(calls)))
                        calls[idx] = {"id": item.get("call_id") or item.get("id") or "",
                                      "name": item.get("name", ""), "arguments": item.get("arguments") or ""}
                        yield StreamDelta(tool_call={"index": idx, **calls[idx]})
                elif kind == "response.function_call_arguments.delta":
                    idx = int(event.get("output_index", 0))
                    slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    slot["arguments"] += event.get("delta") or ""
                    yield StreamDelta(tool_call={"index": idx, **slot})
                elif kind == "response.output_item.done":
                    item = event.get("item") or {}
                    if item.get("type") == "function_call":
                        idx = int(event.get("output_index", 0))
                        slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        slot.update({"id": item.get("call_id") or item.get("id") or slot["id"],
                                     "name": item.get("name") or slot["name"],
                                     "arguments": item.get("arguments") or slot["arguments"]})
                elif kind in ("response.completed", "response.incomplete"):
                    completed = event.get("response")
                    break
                elif kind in ("response.failed", "error"):
                    response = event.get("response")
                    error = response.get("error") if isinstance(response, dict) else event.get("error", event)
                    raise LLMError("provider reported a failed Responses stream", body=json.dumps(error))

        if not isinstance(completed, dict) or not completed:
            raise LLMError("Responses stream ended without a terminal response")
        msg, finish = parse_responses(completed)
        usage = usage_from_responses(completed.get("usage"))
        usage.total_tokens = usage.total_tokens or (usage.prompt_tokens + usage.completion_tokens)
        final = LLMResponse(message=msg, usage=usage, finish_reason=finish, raw=completed,
                            latency_s=time.monotonic() - started, model=completed.get("model") or model)
        done = StreamDelta(done=True)
        done.final = final  # type: ignore[attr-defined]
        yield done

    def _anthropic_payload(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                           **kwargs: Any) -> dict[str, Any]:
        system_prompt, items = messages_to_anthropic(messages)
        max_out = int(kwargs.get("max_tokens") or self.cfg.models.max_output_tokens or 4096)
        payload: dict[str, Any] = {
            "model": kwargs.get("model") or self.cfg.provider.model,
            "messages": items,
            "max_tokens": max_out,
        }
        if system_prompt:
            payload["system"] = system_prompt
        converted = anthropic_tools(tools)
        if converted:
            payload["tools"] = converted
            choice = anthropic_tool_choice(kwargs.get("tool_choice", "auto"))
            if choice is not None:
                payload["tool_choice"] = choice
        temp = kwargs.get("temperature", self.cfg.models.temperature)
        if temp is not None and kwargs.get("top_p") is None:
            payload["temperature"] = temp
        if kwargs.get("top_p") is not None:
            payload["top_p"] = kwargs["top_p"]
        if kwargs.get("stop") is not None:
            stop = kwargs["stop"]
            payload["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
        return payload

    async def _chat_anthropic(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                              **kwargs: Any) -> LLMResponse:
        payload = self._anthropic_payload(messages, tools, **kwargs)
        started = time.monotonic()
        data = await self._post("/messages", payload, ticket=kwargs.get("ticket"))
        try:
            msg, finish = parse_anthropic(data)
        except ValueError:
            raise LLMError("Invalid Anthropic response") from None
        return LLMResponse(
            message=msg,
            usage=usage_from_anthropic(data.get("usage")),
            finish_reason=finish,
            raw=data,
            latency_s=time.monotonic() - started,
            model=data.get("model", payload["model"]),
        )

    async def _stream_anthropic(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                                **kwargs: Any) -> AsyncIterator[StreamDelta]:
        payload = self._anthropic_payload(messages, tools, **kwargs)
        payload["stream"] = True
        started = time.monotonic()
        text_parts: list[str] = []
        reason_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage = Usage()
        finish: str | None = None
        model = payload["model"]
        stopped = False

        async with aclosing(self._stream_frames("/messages", payload, kwargs.get("ticket"))) as frames:
            async for event in frames:
                kind = event.get("type", "")
                if kind == "error":
                    raise LLMError("provider reported a failed Anthropic stream",
                                   body=json.dumps(event.get("error", event)))
                elif kind == "message_start":
                    msg_obj = event.get("message") or {}
                    model = msg_obj.get("model") or model
                    if msg_obj.get("usage"):
                        usage = usage_from_anthropic(msg_obj["usage"])
                elif kind == "content_block_start":
                    block = event.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        idx = int(event.get("index", len(calls)))
                        if idx in calls or not block.get("id") or not block.get("name"):
                            raise LLMError("Invalid Anthropic tool start")
                        initial = block.get("input")
                        args = "" if not initial else json.dumps(initial)
                        calls[idx] = {
                            "id": block["id"],
                            "name": block.get("name") or "",
                            "arguments": args,
                        }
                        yield StreamDelta(tool_call={"index": idx, **calls[idx]})
                elif kind == "content_block_delta":
                    delta = event.get("delta") or {}
                    dtype = delta.get("type")
                    if dtype == "text_delta" and delta.get("text"):
                        text_parts.append(delta["text"])
                        yield StreamDelta(text=delta["text"])
                    elif dtype == "thinking_delta" and delta.get("thinking"):
                        reason_parts.append(delta["thinking"])
                        yield StreamDelta(reasoning=delta["thinking"])
                    elif dtype == "input_json_delta" and delta.get("partial_json") is not None:
                        idx = int(event.get("index", 0))
                        if idx not in calls:
                            raise LLMError("Anthropic tool arguments without a tool start")
                        slot = calls[idx]
                        slot["arguments"] += delta["partial_json"]
                        yield StreamDelta(tool_call={"index": idx, **slot})
                elif kind == "message_delta":
                    delta = event.get("delta") or {}
                    if delta.get("stop_reason") is not None:
                        finish = map_stop_reason(delta["stop_reason"])
                    if event.get("usage"):
                        out_tokens = int(event["usage"].get("output_tokens") or 0)
                        usage.completion_tokens = max(usage.completion_tokens, out_tokens)
                        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
                elif kind == "message_stop":
                    stopped = True
                    break

        if not stopped or not finish:
            raise LLMError("Anthropic stream ended without a terminal event")
        tool_calls = [
            ToolCall(id=c["id"], name=c["name"],
                     arguments=c["arguments"] or "{}")
            for _, c in sorted(calls.items())
        ]
        if bool(tool_calls) != (finish == "tool_calls"):
            raise LLMError("Incomplete Anthropic tool response")
        for call in tool_calls:
            try:
                arguments = json.loads(call.arguments)
            except json.JSONDecodeError:
                raise LLMError("Incomplete Anthropic tool input") from None
            if not isinstance(arguments, dict):
                raise LLMError("Invalid Anthropic tool input")
        msg = Message(role="assistant", content="".join(text_parts) or None,
                      tool_calls=tool_calls, reasoning="".join(reason_parts) or None)
        usage.total_tokens = usage.total_tokens or (usage.prompt_tokens + usage.completion_tokens)
        final = LLMResponse(message=msg, usage=usage, finish_reason=finish, raw={},
                            latency_s=time.monotonic() - started, model=model)
        done = StreamDelta(done=True)
        done.final = final  # type: ignore[attr-defined]
        yield done

    async def stream_chat(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None = None,
                          **kwargs: Any) -> AsyncIterator[StreamDelta]:
        """Yield text/reasoning deltas, then a final delta with .done and assembled response.

        The done delta carries the assembled response in `final`.
        """
        async with aclosing(self._route(messages, tools, kwargs, streaming=True)) as stream:
            async for delta in stream:
                yield delta

    async def _stream_chat(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None,
                           **kwargs: Any) -> AsyncIterator[StreamDelta]:
        await self._pace()
        if self.cfg.provider.wire_api == "responses":
            async with aclosing(self._stream_responses(messages, tools, **kwargs)) as stream:
                async for delta in stream:
                    yield delta
            return
        if self.cfg.provider.wire_api == "anthropic":
            async with aclosing(self._stream_anthropic(messages, tools, **kwargs)) as stream:
                async for delta in stream:
                    yield delta
            return
        payload = self._base_payload(messages, tools, **kwargs)
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        started = time.monotonic()

        text_parts: list[str] = []
        reason_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage = Usage()
        finish = None
        model = payload["model"]

        async with aclosing(self._stream_frames("/chat/completions", payload, kwargs.get("ticket"))) as frames:
            async for data in frames:
                if data.get("error"):
                    raise LLMError("provider reported a failed chat stream", body=json.dumps(data["error"]))
                if data.get("usage"):
                    usage = Usage.from_openai(data["usage"])
                model = data.get("model", model)
                for choice in data.get("choices") or []:
                    finish = choice.get("finish_reason") or finish
                    delta = choice.get("delta") or {}
                    if delta.get("reasoning") or delta.get("reasoning_content"):
                        piece = delta.get("reasoning") or delta.get("reasoning_content") or ""
                        reason_parts.append(piece)
                        yield StreamDelta(reasoning=piece)
                    if delta.get("content"):
                        piece = delta["content"]
                        text_parts.append(piece)
                        yield StreamDelta(text=piece)
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", 0))
                        slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
                        yield StreamDelta(tool_call={"index": idx, **slot})

        if finish is None:
            raise LLMError("Chat stream ended without a finish reason")
        tool_calls = [
            ToolCall(id=c["id"] or f"call_{uuid.uuid4().hex[:8]}", name=c["name"], arguments=c["arguments"] or "{}")
            for _, c in sorted(calls.items())
        ]
        msg = Message(role="assistant", content="".join(text_parts) or None,
                      tool_calls=tool_calls, reasoning="".join(reason_parts) or None)
        usage.total_tokens = usage.total_tokens or (usage.prompt_tokens + usage.completion_tokens)
        final = LLMResponse(message=msg, usage=usage, finish_reason=finish, raw={},
                            latency_s=time.monotonic() - started, model=model)
        done = StreamDelta(done=True)
        done.final = final  # type: ignore[attr-defined]
        yield done

    async def collect_stream(self, messages: Sequence[Message], tools: list[dict[str, Any]] | None = None,
                             on_delta=None, **kwargs: Any) -> LLMResponse:
        final: LLMResponse | None = None
        async with aclosing(self.stream_chat(messages, tools, **kwargs)) as stream:
            async for delta in stream:
                if delta.done:
                    final = delta.final
                elif on_delta:
                    await on_delta(delta)
        if final is None:
            raise LLMError("stream ended without completion")
        return final

    async def embed(self, texts: Sequence[str], model: str | None = None, batch: int = 32) -> list[list[float]]:
        model = model or self.cfg.models.embedding_model
        if not model or not texts:
            return []
        out: list[list[float]] = []
        for i in range(0, len(texts), batch):
            chunk = list(texts[i:i + batch])
            data = await self._post("/embeddings", {"model": model, "input": chunk})
            rows = sorted(data.get("data", []), key=lambda r: r.get("index", 0))
            out.extend(r["embedding"] for r in rows)
        if out and not self.cfg.models.embedding_dim:
            self.cfg.models.embedding_dim = len(out[0])
        return out

    async def rerank(self, query: str, documents: Sequence[str], model: str | None = None,
                     top_n: int | None = None) -> list[tuple[int, float]]:
        model = model or self.cfg.models.rerank_model
        if not model or not documents:
            return []
        payload: dict[str, Any] = {"model": model, "query": query, "documents": list(documents)}
        if top_n:
            payload["top_n"] = top_n
        data = await self._post("/rerank", payload)
        results = data.get("results") or []
        return [(int(r.get("index", 0)), float(r.get("relevance_score", 0.0))) for r in results]

    async def models(self) -> list[dict[str, Any]]:
        resp = await self.client.get(f"{self.cfg.provider.base_url}/models", headers=self._headers())
        resp.raise_for_status()
        return resp.json().get("data", [])
