"""Offline matched routing comparison. See matched_routes_protocol.md."""
import asyncio
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError

TASKS = (
    ("Review the patch for regressions", "reviewer"),
    ("Implement the parser", "general"),
    ("Audit the permission change", "reviewer"),
    ("Summarize yesterday's review", "general"),
    ("Please check the diff for defects", "reviewer"),
    ("Review the notes and draft a summary", "general"),
    ("Inspect the patch for missing tests", "reviewer"),
    ("Explain the merge process", "general"),
)
GENERAL = dict(name="custom:general", model="writer")
REVIEWER = dict(name="custom:reviewer", model="critic")
RULES = {
    "general_first": dict(GENERAL, fallback=REVIEWER),
    "reviewer_first": dict(REVIEWER, fallback=GENERAL),
    "preference": dict(GENERAL, fallback=REVIEWER, prefer_for="review"),
}


async def trial(tasks, rule):
    models = {"general": "writer", "reviewer": "critic"}
    used = dict.fromkeys(models, 0)
    attempts, observations, routes = [], {}, []

    async def send(request):
        name = request.url.host.split(".")[0]
        if request.url.host != name + ".invalid" or json.loads(request.content)["model"] != models[name]:
            raise AssertionError("Wrong model or endpoint")
        if len(attempts) >= 9:
            raise AssertionError("HTTP budget exceeded")
        attempts.append(name)
        if used[name] >= 4:
            return httpx.Response(429, headers={"retry-after": "600"}, request=request)
        used[name] += 1
        return httpx.Response(200, request=request, json={
            "model": models[name], "usage": {"prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13},
            "choices": [{"message": {"role": "assistant", "content": name}, "finish_reason": "stop"}]})

    transport = partial(httpx.AsyncClient, transport=httpx.MockTransport(send))
    with TemporaryDirectory() as folder, patch.object(httpx, "AsyncClient", transport):
        cfg = ArgoConfig(data_dir=Path(folder), providers={
            name: ProviderConfig(base_url=f"https://{name}.invalid/v1", capacity_group=name)
            for name in models})
        for task, _ in tasks:
            active = managed_turn(cfg, rule, observations, task)
            try:
                async with LLMClient(active) as client:
                    response = await client.chat([Message("user", task)], role="coordinator", max_tokens=8)
                    routes.append(response.message.content)
            except LLMError as exc:
                if exc.status != 429:
                    raise
                routes.append(None)

    completed = sum(used.values())
    return dict(routes=routes, attempts=len(attempts), rejected=len(attempts) - completed,
                completed=completed, used=used,
                matches=sum(route == target for route, (_, target) in zip(routes, tasks, strict=True)))


async def compare():
    result = {}
    for order, tasks in [("forward", TASKS), ("reverse", TASKS[::-1])]:
        result[order] = {label: await trial(tasks, rule) for label, rule in RULES.items()}
    return result


if __name__ == "__main__":
    print(json.dumps(asyncio.run(compare()), indent=2))
