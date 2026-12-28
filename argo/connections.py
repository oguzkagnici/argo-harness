"""Explicit local-operator routes. The browser never selects a secret or its destination."""
from __future__ import annotations

import asyncio
import os
import re
import shutil
from dataclasses import replace

import httpx
from fastapi import HTTPException

from .config import ArgoConfig, ProviderConfig
from .llm import accounts as local_accounts
from .llm.chatgpt_plan import profiles


# Provider presets use the compatible HTTP protocols implemented by LLMClient.
# Entries with empty env_key are keyless local runtimes.
PRESETS = {
    "OpenAI": ("https://api.openai.com/v1", "OPENAI_API_KEY", "responses"),
    "Anthropic": ("https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", "anthropic"),
    "DeepSeek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", "chat"),
    "OpenRouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "chat"),
    "Kilo": ("https://api.kilo.ai/api/gateway", "KILO_API_KEY", "chat"),
    "Gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "chat"),
    "Groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "chat"),
    "xAI": ("https://api.x.ai/v1", "XAI_API_KEY", "chat"),
    "Mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "chat"),
    "Together": ("https://api.together.xyz/v1", "TOGETHER_API_KEY", "chat"),
    "Fireworks": ("https://api.fireworks.ai/inference/v1", "FIREWORKS_API_KEY", "chat"),
    "Cerebras": ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", "chat"),
    "DeepInfra": ("https://api.deepinfra.com/v1/openai", "DEEPINFRA_API_KEY", "chat"),
    "HuggingFace": ("https://router.huggingface.co/v1", "HF_TOKEN", "chat"),
    "Ollama": ("http://127.0.0.1:11434/v1", "", "chat"),
    "LM Studio": ("http://127.0.0.1:1234/v1", "", "chat"),
    "llama.cpp": ("http://127.0.0.1:8080/v1", "", "chat"),
}


def routes(cfg: ArgoConfig) -> dict[str, ProviderConfig]:
    choices = {name: ProviderConfig(base_url=url, env_key=env, wire_api=wire, capacity_group="preset:" + name)
               for name, (url, env, wire) in PRESETS.items()}
    choices.update({"custom:" + name: provider for name, provider in cfg.providers.items()})
    return choices


def _credential(name: str, provider: ProviderConfig) -> str:
    """Resolve explicit env var first, then a saved local login for that preset only."""
    if not provider.env_key:
        return provider.api_key
    key = os.getenv(provider.env_key, "")
    if key.strip():
        return key
    account_provider = local_accounts.PRESET_TO_PROVIDER.get(name)
    if account_provider:
        saved = local_accounts.load_key(account_provider)
        if saved:
            return saved
    return ""


def inventory(cfg: ArgoConfig) -> dict:
    providers = [
        {"name": name, "protocol": provider.wire_api, "capabilities": provider.capabilities,
         "ready": not provider.env_key or bool(_credential(name, provider).strip())}
        for name, provider in routes(cfg).items()
    ]
    registrations = profiles()
    saved_accounts = local_accounts.profiles()
    accounts = [dict(row, kind="endpoint") for row in providers]
    accounts.extend({"name": row["profile"], "kind": "ChatGPT registration",
                     "enabled": row["enabled"]} for row in registrations)
    accounts.extend({"name": row["profile"], "kind": f"{row['provider']} login",
                     "enabled": not row["expired"]} for row in saved_accounts)
    accounts.extend({"name": name, "kind": "external CLI", "installed": bool(shutil.which(name))}
                    for name in ("claude", "codex"))
    return {"providers": providers, "profiles": registrations, "accounts": accounts}


async def discover(cfg, name):
    """Explicit metadata query. Never accept a destination or credentials from the browser."""
    from .llm.client import LLMClient
    provider = routes(cfg).get(name) if isinstance(name, str) else None
    if not provider:
        raise HTTPException(400, "Unknown provider")
    key = _credential(name, provider)
    if provider.env_key and not key.strip():
        raise HTTPException(409, "Missing credential")
    try:
        async with asyncio.timeout(8), LLMClient(replace(cfg, provider=replace(provider, api_key=key))) as client:
            rows = await client.models()
        if not isinstance(rows, list):
            raise ValueError
    except (TimeoutError, httpx.HTTPError, ValueError, AttributeError):
        raise HTTPException(502, "Model catalog unavailable") from None
    result = []
    for row in rows[:1000]:
        model = row.get("id") if isinstance(row, dict) else None
        if not isinstance(model, str) or "://" in model or not MODEL.fullmatch(model):
            continue
        params = row.get("supported_parameters")
        arch = row.get("architecture")
        inputs = arch.get("input_modalities") if isinstance(arch, dict) else None
        result.append({"id": model, "tools": "tools" in params if isinstance(params, list) else None,
                       "images": "image" in inputs if isinstance(inputs, list) else None})
    return result


MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:+@-]{0,199}")
TASKS = {"review": ("review", "audit", "inspect"), "code": ("implement", "fix", "refactor"),
         "research": ("research", "compare", "investigate"), "summary": ("summarize", "summarise")}


def classify(task):
    first = task.lower().split(maxsplit=1)
    return next((kind for kind, verbs in TASKS.items() if first and first[0] in verbs), "general")


def select(cfg: ArgoConfig, selection: dict) -> ArgoConfig:
    if not isinstance(selection, dict) or set(selection) != {"name", "model"}:
        raise HTTPException(400, "Expected a connection and model")
    name, model = selection["name"], selection["model"]
    provider = routes(cfg).get(name) if isinstance(name, str) else None
    if (not provider or not isinstance(model, str) or "://" in model
            or not MODEL.fullmatch(model)):
        raise HTTPException(400, "Invalid connection or model")
    key = _credential(name, provider)
    if provider.env_key and not key.strip():
        raise HTTPException(409, "Connection requires a server credential")
    if cfg.max_run_cost_usd and not any(k and k.lower() in model.lower() for k in cfg.model_prices):
        raise HTTPException(409, "Configure pricing before using a cost-capped model")
    # A one-provider turn has no role fallback or implicit use of the default's
    # embedding/rerank models. Preserve the shared usage ledger and named limits.
    return replace(cfg, provider=replace(provider, api_key=key, model=model, env_key="", usage_label=name),
                   providers={}, roles={}, router_policy="off", cheap_model="",
                   models=replace(cfg.models, embedding_model="", rerank_model="", embedding_dim=0))


def managed_turn(cfg, choice, observations, task=""):
    """Resolve and validate the entire operator-approved chain before dispatch."""
    if not isinstance(choice, dict):
        raise HTTPException(400, "Invalid selection")
    primary = dict(choice)
    alternate = primary.pop("fallback", None)

    preference = primary.pop("prefer_for", None)
    reserve = primary.pop("reserve", None)
    if preference is not None and (not alternate or not isinstance(preference, str) or preference not in TASKS):
        raise HTTPException(400, "Invalid task preference")
    if reserve is not None and not alternate:
        raise HTTPException(400, "Missing alternate")

    def resolve(item):
        selected = select(cfg, item)
        key = (item["name"], item["model"])
        selected.provider.rate_snapshot = observations.setdefault(key, {})
        return selected

    chain = [primary]
    if alternate is not None:
        chain.append(alternate)
    if reserve is not None:
        chain.append(reserve)
    if preference == classify(task):
        chain[0], chain[1] = chain[1], chain[0]
    active = resolve(chain[0])
    active.rate_only_fallback = True
    if len(chain) == 1:
        return active
    models = [active.provider.model]
    for index, item in enumerate(chain[1:], 1):
        if item in chain[:index]:
            raise HTTPException(400, "Duplicate fallback")
        name = "alternate" if index == 1 else "reserve"
        active.providers[name] = resolve(item).provider
        models.append("provider://" + name + "/" + item["model"])
    active.roles = {role: models for role in ("coordinator", "engineer", "researcher", "reviewer", "utility")}
    return active
