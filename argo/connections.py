"""Explicit local-operator routes. The browser never selects a secret or its destination."""
from __future__ import annotations

import os
import re
from dataclasses import replace

from fastapi import HTTPException

from .config import ArgoConfig, ProviderConfig
from .llm.chatgpt_plan import profiles


# Provider presets use the compatible HTTP protocols implemented by LLMClient.
PRESETS = {
    "OpenAI": ("https://api.openai.com/v1", "OPENAI_API_KEY", "responses"),
    "DeepSeek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", "chat"),
    "OpenRouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "chat"),
}


def routes(cfg: ArgoConfig) -> dict[str, ProviderConfig]:
    choices = {name: ProviderConfig(base_url=url, env_key=env, wire_api=wire, capacity_group="preset:" + name)
               for name, (url, env, wire) in PRESETS.items()}
    choices.update({"custom:" + name: provider for name, provider in cfg.providers.items()})
    return choices


def inventory(cfg: ArgoConfig) -> dict:
    return {"providers": [
        {"name": name, "protocol": provider.wire_api,
         "ready": not provider.env_key or bool(os.getenv(provider.env_key, "").strip())}
        for name, provider in routes(cfg).items()
    ], "profiles": profiles()}


def select(cfg: ArgoConfig, selection: dict) -> ArgoConfig:
    if not isinstance(selection, dict) or set(selection) != {"name", "model"}:
        raise HTTPException(400, "Expected a connection and model")
    name, model = selection["name"], selection["model"]
    provider = routes(cfg).get(name) if isinstance(name, str) else None
    if (not provider or not isinstance(model, str) or "://" in model
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:+@-]{0,199}", model)):
        raise HTTPException(400, "Invalid connection or model")
    key = os.getenv(provider.env_key, "") if provider.env_key else provider.api_key
    if provider.env_key and not key.strip():
        raise HTTPException(409, "Connection requires a server credential")
    if cfg.max_run_cost_usd and not any(k and k.lower() in model.lower() for k in cfg.model_prices):
        raise HTTPException(409, "Configure pricing before using a cost-capped model")
    # A one-provider turn has no role fallback or implicit use of the default's
    # embedding/rerank models. Preserve the shared usage ledger and named limits.
    return replace(cfg, provider=replace(provider, api_key=key, model=model),
                   providers={}, roles={}, router_policy="off", cheap_model="",
                   models=replace(cfg.models, embedding_model="", rerank_model="", embedding_dim=0))


def managed_turn(cfg, choice, observations):
    """Only an explicitly named alternate can receive a pre-output rate-limit retry."""
    if not isinstance(choice, dict):
        raise HTTPException(400, "Invalid selection")
    primary = dict(choice)
    alternate = primary.pop("fallback", None)

    def resolve(item):
        selected = select(cfg, item)
        key = (item["name"], item["model"])
        selected.provider.rate_snapshot = observations.setdefault(key, {})
        return selected

    active = resolve(primary)
    if alternate is None:
        return active
    if primary == alternate:
        raise HTTPException(400, "Duplicate fallback")
    other = resolve(alternate)
    active.providers = {"alternate": other.provider}
    models = [primary["model"], "provider://alternate/" + alternate["model"]]
    active.roles = {role: models for role in ("coordinator", "engineer", "researcher", "reviewer", "utility")}
    active.rate_only_fallback = True
    return active
