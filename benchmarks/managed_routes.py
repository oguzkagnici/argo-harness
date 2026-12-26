"""Compare explicit policy selections and dispatch counts with a fixed primary."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm.client import LLMClient
from .provider_sim import ProviderSim


async def dispatch(cfg, rule, task, observations, sim):
    active = managed_turn(cfg, rule, observations, task)
    async with sim.client() as transport, LLMClient(active, client=transport) as client:
        for name, provider in active.providers.items():
            connection, _ = client._resolve_chat({"model": f"provider://{name}/{provider.model}"})
            connection._client = transport
            connection._owns = False
        return (await client.chat([Message("user", task)], role="coordinator")).message.content


async def compare():
    tasks = [("Review changes", "reviewer"), ("Audit access", "reviewer"),
             ("Implement search", "main"), ("Summarize notes", "main"),
             ("Inspect logs", "reviewer"), ("Explain review", "main")]
    with TemporaryDirectory() as root:
        cfg = ArgoConfig(data_dir=Path(root), providers={"demo": ProviderConfig()})
        fixed = dict(name="custom:demo", model="main")
        routed = dict(fixed, prefer_for="review", fallback=dict(fixed, model="reviewer"))
        scores = {}
        for label, rule in [("fixed", fixed), ("routed", routed)]:
            sim = ProviderSim(*["unknown"] * len(tasks))
            state = {}
            answers = [await dispatch(cfg, rule, text, state, sim) for text, _ in tasks]
            scores[label] = {"matched": sum(a == b for a, (_, b) in zip(answers, tasks)), "calls": len(sim.calls)}
        return scores


if __name__ == "__main__":
    print(json.dumps(asyncio.run(compare())))
