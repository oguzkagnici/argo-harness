"""Scripted OpenAI-compatible transport. No real credentials or network."""
from collections import deque
import asyncio
import json

import httpx


class ProviderSim:
    def __init__(self, *steps):
        self.steps = deque(steps)
        self.calls = []

    async def respond(self, request):
        model = json.loads(request.content)["model"]
        self.calls.append(model)
        step = self.steps.popleft()
        if step == "timeout":
            raise httpx.ReadTimeout("simulation", request=request)
        if step == "slow":
            await asyncio.sleep(.05)
        if step == "partial":
            return httpx.Response(200, stream=BrokenStream())
        if isinstance(step, int):
            return httpx.Response(step, headers={"Retry-After": "60"}, json={"error": "simulation"})
        headers = {} if step == "unknown" else {"x-ratelimit-remaining-requests": "0" if step == "empty" else "5"}
        return httpx.Response(200, headers=headers,
                              json={"choices": [{"message": {"content": model}, "finish_reason": "stop"}]})

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.respond))


class BrokenStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
        raise httpx.ReadError("stream interrupted")
