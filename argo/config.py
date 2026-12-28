"""Configuration for Argo: BYOK, OpenAI-compatible endpoints, workspace + data dirs."""
from __future__ import annotations

import hashlib
import os
import re
import tomllib
from urllib.parse import urlsplit
from dataclasses import dataclass, field, asdict, replace
from pathlib import Path
from typing import Any


DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _codex_defaults() -> dict[str, Any]:
    """Inherit provider settings from Codex config when Argo has none of its own."""
    cfg = _read_toml(Path.home() / ".codex" / "config.toml")
    if not cfg:
        return {}
    provider_name = cfg.get("model_provider")
    providers = cfg.get("model_providers", {})
    provider = providers.get(provider_name, {}) if provider_name else {}
    out: dict[str, Any] = {}
    if cfg.get("model"):
        out["model"] = cfg["model"]
    if provider.get("base_url"):
        out["base_url"] = provider["base_url"]
    if provider.get("wire_api"):
        out["wire_api"] = provider["wire_api"]
    if provider.get("env_key"):
        out["env_key"] = provider["env_key"]
    return out


def _env(name: str) -> str | None:
    val = os.environ.get(name)
    return val if val else None


@dataclass(slots=True)
class ProviderConfig:
    usage_label: str = field(default="", kw_only=True, repr=False, compare=False)
    rate_snapshot: dict | None = field(default=None, kw_only=True, repr=False, compare=False)
    base_url: str = DEFAULT_BASE_URL
    api_key: str = field(default="", repr=False)
    model: str = DEFAULT_MODEL
    wire_api: str = "chat"          # "chat" (OpenAI-compatible), "responses", or "anthropic"
    env_key: str = ""
    capacity_group: str = ""
    max_concurrency: int | None = None
    rpm: int = 0
    tpm: int = 0
    reserve_rpm: int = 0
    capabilities: tuple[str, ...] = ("tools", "images", "stream")

    @property
    def headers(self) -> dict[str, str]:
        if self.wire_api == "anthropic":
            from .llm.anthropic import anthropic_headers
            return anthropic_headers(self.api_key)
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h


def _connection_limit(raw: dict[str, Any]) -> int | None:
    limit = raw.get("max_concurrency")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("max_concurrency must be a positive integer")
    return limit


def _limits(raw: dict[str, Any]) -> dict[str, Any]:
    limits = {key: raw.get(key, 0) for key in ("rpm", "tpm", "reserve_rpm")}
    if any(type(n) is not int or n < 0 for n in limits.values()) or limits["reserve_rpm"] > limits["rpm"]:
        raise ValueError("Expected nonnegative integer provider limits and reserve_rpm <= rpm")
    caps = raw.get("capabilities", ["tools", "images", "stream"])
    if not isinstance(caps, list) or any(cap not in ("tools", "images", "stream") for cap in caps):
        raise ValueError("Invalid provider capabilities")
    return dict(limits, max_concurrency=_connection_limit(raw), capabilities=tuple(caps))


def _roles(raw: dict[str, Any], providers: dict[str, ProviderConfig]) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        raise ValueError("Expected a [roles] table")
    for role, choices in raw.items():
        if role not in ("coordinator", "engineer", "researcher", "reviewer", "utility"):
            raise ValueError(f"Unknown model role {role}")
        if not isinstance(choices, list) or not choices:
            raise ValueError(f"Expected ordered model list for {role}")
        for choice in choices:
            if not isinstance(choice, str) or not choice.strip():
                raise ValueError(f"Invalid model for {role}")
            if choice.startswith("provider://"):
                name, _, model = choice.removeprefix("provider://").partition("/")
                if name not in providers or not model.strip():
                    raise ValueError(f"Invalid provider selector for {role}")
        if len(set(choices)) != len(choices):
            raise ValueError(f"Duplicate model for {role}")
    return raw


def _connections(raw: dict[str, Any], primary: ProviderConfig) -> dict[str, ProviderConfig]:
    connections = {}
    groups = {primary.capacity_group: primary}
    for name, settings in raw.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not isinstance(settings, dict):
            raise ValueError("Expected a named [providers.NAME] table")
        endpoint = settings.get("base_url", "")
        url = urlsplit(endpoint)
        if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or url.query or url.fragment:
            raise ValueError(f"Invalid base_url for provider {name}")
        wire = settings.get("wire_api", "chat")
        if wire not in ("chat", "responses", "anthropic"):
            raise ValueError(f"Invalid wire_api for provider {name}")
        if "api_key" in settings:
            raise ValueError(f"Use env_key for provider {name}")
        env_key = settings.get("env_key", "")
        if "env_key" in settings and (not isinstance(env_key, str) or not env_key.strip()):
            raise ValueError(f"Invalid env_key for provider {name}")
        group = settings.get("capacity_group", name)
        if not isinstance(group, str) or not group.strip():
            raise ValueError(f"Invalid capacity_group for provider {name}")
        connections[name] = ProviderConfig(base_url=endpoint.rstrip("/"), wire_api=wire, env_key=env_key,
                                           capacity_group=group, **_limits(settings))
        first = groups.setdefault(group, connections[name])
        for key in ("max_concurrency", "rpm", "tpm", "reserve_rpm"):
            if getattr(first, key) != getattr(connections[name], key):
                raise ValueError(f"Inconsistent {key} for capacity group {group}")
    return connections


@dataclass(slots=True)
class ModelConfig:
    context_window: int = 128_000
    max_output_tokens: int = 8_192
    temperature: float = 0.2
    reasoning_effort: str | None = None
    embedding_model: str = ""
    rerank_model: str = ""
    embedding_dim: int = 0


@dataclass(slots=True)
class SearchConfig:
    provider: str = "duckduckgo"      # duckduckgo | tavily | exa | brave | searxng
    exa_api_key: str = field(default="", kw_only=True)
    tavily_api_key: str = ""
    brave_api_key: str = ""
    searxng_url: str = ""
    max_results: int = 8
    timeout: float = 20.0


@dataclass(slots=True)
class PolicyConfig:
    # ask | auto | deny  — "ask" pauses for approval in interactive mode / daemon queue
    shell: str = "auto"
    write_outside_workspace: str = "ask"
    read_outside_workspace: str = "auto"   # auto = allow (workspace-relative paths resolve); deny = confine reads
    network: str = "auto"
    max_shell_timeout: int = 300


@dataclass(slots=True)
class MCPServerConfig:
    name: str = "server"
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    transport: str = "stdio"     # "stdio" | "http" (streamable HTTP) | "sse"
    url: str = ""
    read_only: bool = False      # unknown side effects -> treat as mutating (approval applies)
    # Per-tool override of ``read_only`` keyed by the server's own tool name
    # (e.g. {"search": true, "delete": false}); unlisted tools use ``read_only``.
    read_only_tools: dict[str, bool] = field(default_factory=dict)
    timeout: float = 120.0


@dataclass(slots=True)
class OutboxConfig:
    webhook_url: str = ""              # POST JSON {"text","message","goal_id","message_id"} to this URL
    webhook_timeout: float = 10.0
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    smtp_starttls: bool = True
    default_channel: str = "user"      # channel for goal results/approvals: user | webhook | email
    max_attempts: int = 3              # then the message is dead-lettered
    backoff_seconds: float = 2.0       # exponential: 2,4,8,…


@dataclass(slots=True)
class SecurityConfig:
    wrap_untrusted: bool = True
    prompt_injection_guard: bool = True
    block_secret_egress: bool = True
    allow_private_urls: bool = False  # fetch_url may reach loopback/private/link-local (local dev & benchmarks)


@dataclass(frozen=True, slots=True)
class Specialist:
    instructions: str
    group: str = ""


def _specialists(raw: Any) -> dict[str, Specialist]:
    if not isinstance(raw, dict):
        raise ValueError("Expected [specialists.NAME] tables")
    result = {}
    for name, settings in raw.items():
        if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name) or not isinstance(settings, dict)
                or set(settings) - {"instructions", "group"}):
            raise ValueError("Invalid specialist name or settings")
        instructions, group = settings.get("instructions"), settings.get("group", "")
        if not isinstance(instructions, str) or not instructions.strip():
            raise ValueError(f"Missing instructions for specialist {name}")
        if not isinstance(group, str) or (group and not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", group)):
            raise ValueError(f"Invalid sharing group for specialist {name}")
        result[name] = Specialist(instructions.strip(), group)
    return result


@dataclass(slots=True)
class ArgoConfig:
    rate_only_fallback: bool = field(default=False, kw_only=True)
    specialists: dict[str, Specialist] = field(default_factory=dict, kw_only=True)
    specialist: str = field(default="", kw_only=True)
    specialist_root: Path | None = field(default=None, kw_only=True)
    roles: dict[str, list[str]] = field(default_factory=dict, kw_only=True)
    providers: dict[str, ProviderConfig] = field(default_factory=dict, kw_only=True)
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    models: ModelConfig = field(default_factory=ModelConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    outbox: OutboxConfig = field(default_factory=OutboxConfig)
    mcp_servers: list[MCPServerConfig] = field(default_factory=list)
    workspace: Path = field(default_factory=Path.cwd)
    data_dir: Path = field(default_factory=lambda: Path.home() / ".argo")
    session_dir: Path = field(default_factory=lambda: Path.cwd() / ".argo" / "sessions")
    index_dir: Path = field(default_factory=lambda: Path.cwd() / ".argo" / "index")
    workflow_dir: Path = field(default_factory=lambda: Path.cwd() / ".argo" / "workflows")
    skill_dir: Path = field(default_factory=lambda: Path.cwd() / ".argo" / "skills")
    spool_dir: Path = field(default_factory=lambda: Path.cwd() / ".argo" / "spool")
    max_iterations: int = 60
    compaction_enabled: bool = True        # False = never summarize (use when the provider window is large)
    compaction_threshold: float = 0.75     # fraction of context window that triggers work
    reset_threshold: float = 0.92
    keep_recent_tokens: int = 12_000
    compact_reserve_tokens: int = 13_000   # headroom kept below the window (Claude Code AUTOCOMPACT_BUFFER_TOKENS)
    compact_max_failures: int = 3          # circuit breaker for failing compaction calls
    compact_min_head_messages: int = 3     # do not summarize a 1-2 message head (avoid churn)
    compact_min_growth_tokens: int = 1200  # hysteresis: re-compact only after this much new context
    compact_repeated_reads: bool = False
    compact_check_evidence: bool = False  # warn on specific summary contradictions
    compact_fact_ledger: bool = True       # keep verbatim key/value facts across compaction
    compact_reinject_question: bool = False # re-inject the verbatim user question into the compacted block
    time_based_microcompact: bool = True   # evict stale tool output once the server prompt cache has expired
    microcompact_gap_minutes: float = 60.0 # 1h server cache TTL, so a longer gap means the prefix is rewritten anyway
    microcompact_keep_recent: int = 5      # tool results preserved by cache-expiry eviction
    daily_token_budget: int = 0            # 0 = unlimited
    max_run_tokens: int = 0                # per-run token cap, 0 = unlimited
    max_run_wall_seconds: float = 0.0      # per-run wall-clock cap, 0 = unlimited
    max_run_tool_calls: int = 0            # per-run tool-call cap, 0 = unlimited
    max_run_cost_usd: float = 0.0          # per-run USD cap from [pricing], 0 = unlimited
    model_prices: dict = field(default_factory=dict)  # {model_substr: {"input": $/Mtok, "output": $/Mtok}}
    cheap_model: str = ""                  # optional cheaper model for compaction/handoff summaries
    router_policy: str = "off"             # off | explore | review | explore,review (cheap/strong routing)
    summary_prompt_variant: str = "default"  # default | identifiers | twopass (A/B for compaction quality)
    low_priority_pacing: float = 0.0       # seconds to sleep before each provider call (shared-quota politeness)
    memory_inject_chars: int = 6000        # always-loaded memory budget
    memory_note_index: bool = False       # opt-in: list note labels and load bodies on demand
    item_aware_retention: bool = False    # opt-in: preserve whole entries in supported tool results
    alert_thresholds: dict = field(default_factory=dict)  # [alerts] overrides for `argo metrics --alerts`
    no_progress_limit: int = 10            # stop a run stuck in verify-only loops
    plan_mode: bool = False                # read-only exploration until a plan is approved
    review_policy: str = "manual"          # manual | adaptive | always | off
    desktop_display: str = ""              # X11 DISPLAY for the desktop tool ("" -> $DISPLAY)
    sandbox: str = "off"                   # off | bwrap | docker (opt-in isolation for run_code/bash)
    sandbox_network: bool = False          # allow network inside the sandbox (bwrap: no --unshare-net)
    sandbox_image: str = ""                # docker image for sandbox="docker" (must have python/bash)
    dream_min_new_transcripts: int = 5     # daemon: skip a dream cycle unless this many new transcripts (0 = time only)
    review_risk_threshold: int = 4         # adaptive: minimum risk score to auto-review
    rrf_k: int = 60                        # RRF rank discount; SciFact ablation favoured 10
    rrf_lexical_weight: float = 0.8        # BM25 weight in fusion
    rrf_dense_weight: float = 1.2          # dense weight in fusion

    project_root: Path | None = None

    def for_specialist(self, name: str) -> "ArgoConfig":
        if name not in self.specialists or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name):
            raise ValueError(f"Unknown specialist {name!r}")
        workspace_id = hashlib.sha256(str(Path(self.workspace).resolve()).encode()).hexdigest()
        root = (self.project_root or self.data_dir) / "specialists" / workspace_id
        private = root / name
        return replace(self, specialist=name, specialist_root=root, session_dir=private / "sessions",
                       index_dir=private / "index", spool_dir=private / "spool")

    @property
    def specialist_scope(self) -> str:
        if not self.specialist:
            return ""
        profile = self.specialists[self.specialist]
        identity = f"{self.memory_root.parent.name}/{profile.group}/{profile.instructions}"
        return self.specialist + ":" + hashlib.sha256(identity.encode()).hexdigest()

    @property
    def memory_root(self) -> Path:
        if self.specialist:
            if self.specialist_root is None:
                raise ValueError("Select a configured specialist with for_specialist()")
            return self.specialist_root / self.specialist
        return self.project_root or self.data_dir

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.session_dir, self.index_dir,
                  self.workflow_dir, self.skill_dir, self.spool_dir):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def memory_db(self) -> Path:
        return self.memory_root / "memory.sqlite"

    @property
    def sessions_db(self) -> Path:
        return self.memory_root / "sessions.sqlite"

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["specialists"] = sorted(self.specialists)
        for name in ("exa_api_key", "tavily_api_key", "brave_api_key"):
            d["search"][name] = "***" if d["search"][name] else ""
        d["provider"]["api_key"] = "***" if self.provider.api_key else ""
        for connection in d["providers"].values():
            connection["api_key"] = "***" if connection["api_key"] else ""
        return {k: (str(v) if isinstance(v, Path) else v) for k, v in d.items()}


MODEL_CONTEXT_HINTS = {
    "deepseek-v4.1-flash": 1_048_576,
    "glm-5.3": 524_288,
    "qwen3.8-flash-next": 262_144,
    "gemma-4-31b": 262_144,
}


def _mcp_servers(raw_servers: list[Any]) -> list[MCPServerConfig]:
    return [
        MCPServerConfig(
            name=str(raw.get("name") or f"server{idx}"),
            command=str(raw.get("command") or ""),
            args=[str(a) for a in raw.get("args", [])],
            env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
            cwd=raw.get("cwd"),
            transport=str(raw.get("transport") or "stdio"),
            url=str(raw.get("url") or ""),
            read_only=bool(raw.get("read_only", False)),
            read_only_tools={str(k): bool(v) for k, v in (raw.get("read_only_tools") or {}).items()},
            timeout=float(raw.get("timeout", 120.0)),
        )
        for idx, raw in enumerate(raw_servers) if raw.get("command") or raw.get("url")
    ]


def load_config(overrides: dict[str, Any] | None = None) -> ArgoConfig:
    overrides = overrides or {}
    user = _read_toml(Path.home() / ".argo" / "config.toml")
    inferred = _codex_defaults()

    provider_raw = user.get("provider", {})
    wire_api = overrides.get("wire_api") or provider_raw.get("wire_api") or inferred.get("wire_api") or "chat"
    native = wire_api == "anthropic"
    anthropic_url = "https://api.anthropic.com/v1"
    if native:
        # Never inherit a Codex destination or credentials for Messages requests.
        inferred = {}
    base_url = (overrides.get("base_url") or _env("ARGO_BASE_URL") or provider_raw.get("base_url")
                or inferred.get("base_url") or (anthropic_url if native else DEFAULT_BASE_URL))
    model = (overrides.get("model") or _env("ARGO_MODEL") or provider_raw.get("model")
             or inferred.get("model") or ("claude-sonnet-4-6" if native else DEFAULT_MODEL))
    env_key = provider_raw.get("env_key") or inferred.get("env_key") or ""
    if native:
        # Endpoint overrides cannot carry credentials from the configured host.
        configured_url = provider_raw.get("base_url") or anthropic_url
        same_endpoint = base_url.rstrip("/") == configured_url.rstrip("/")
        if not same_endpoint:
            env_key = ""
        if not env_key and base_url.rstrip("/") == anthropic_url:
            env_key = "ANTHROPIC_API_KEY"
        api_key = (overrides.get("api_key") or (_env(env_key) if env_key else None)
                   or (provider_raw.get("api_key", "") if same_endpoint else ""))
    else:
        api_key = (overrides.get("api_key") or _env("ARGO_API_KEY") or (_env(env_key) if env_key else None)
                   or _env("OPENAI_API_KEY") or _env("LLM_API_KEY") or provider_raw.get("api_key", ""))

    models_raw = user.get("models", {})
    ctx = (
        models_raw.get("context_window")
        or MODEL_CONTEXT_HINTS.get(model)
        or 128_000
    )
    models = ModelConfig(
        context_window=int(ctx),
        max_output_tokens=int(models_raw.get("max_output_tokens", 8192)),
        temperature=float(models_raw.get("temperature", 0.2)),
        reasoning_effort=models_raw.get("reasoning_effort"),
        embedding_model=models_raw.get("embedding_model", "qwen3-embedding-8b"),
        rerank_model=models_raw.get("rerank_model", "qwen3-reranker-8b"),
    )

    if native:
        models.embedding_model = models.rerank_model = ""
    search_raw = user.get("search", {})
    search = SearchConfig(
        provider=_env("ARGO_SEARCH_PROVIDER") or search_raw.get("provider", "duckduckgo"),
        exa_api_key=_env("EXA_API_KEY") or search_raw.get("exa_api_key", ""),
        tavily_api_key=_env("TAVILY_API_KEY") or search_raw.get("tavily_api_key", ""),
        brave_api_key=_env("BRAVE_API_KEY") or search_raw.get("brave_api_key", ""),
        searxng_url=_env("SEARXNG_URL") or search_raw.get("searxng_url", ""),
        max_results=int(search_raw.get("max_results", 8)),
    )

    policy_raw = user.get("policy", {})
    policy = PolicyConfig(**{k: v for k, v in policy_raw.items() if k in PolicyConfig.__dataclass_fields__})
    security_raw = user.get("security", {})
    security = SecurityConfig(**{k: v for k, v in security_raw.items() if k in SecurityConfig.__dataclass_fields__})
    outbox_raw = user.get("outbox", {})
    outbox = OutboxConfig(**{k: v for k, v in outbox_raw.items() if k in OutboxConfig.__dataclass_fields__})
    if _env("ARGO_SMTP_PASSWORD"):
        outbox.smtp_password = _env("ARGO_SMTP_PASSWORD") or outbox.smtp_password

    mcp_servers = _mcp_servers(user.get("mcp") or [])

    workspace = Path(overrides.get("workspace") or user.get("workspace") or Path.cwd()).resolve()
    data_dir = Path(overrides.get("data_dir") or _env("ARGO_HOME") or user.get("data_dir")
                    or (Path.home() / ".argo")).expanduser()
    project = workspace / ".argo"

    primary = ProviderConfig(
        base_url=base_url.rstrip("/"), api_key=api_key, model=model, env_key=env_key,
        wire_api=wire_api,
        capacity_group=provider_raw.get("capacity_group", ""),
        **_limits(provider_raw),
    )
    if not isinstance(primary.capacity_group, str) or (primary.capacity_group and not primary.capacity_group.strip()):
        raise ValueError("Invalid primary capacity_group")
    providers = _connections(user.get("providers", {}), primary)
    cfg = ArgoConfig(
        provider=primary,
        providers=providers,
        specialists=_specialists(user.get("specialists", {})),
        roles=_roles(user.get("roles", {}), providers),
        models=models,
        search=search,
        policy=policy,
        security=security,
        outbox=outbox,
        mcp_servers=mcp_servers,
        workspace=workspace,
        data_dir=data_dir,
        session_dir=project / "sessions",
        index_dir=project / "index",
        workflow_dir=project / "workflows",
        skill_dir=project / "skills",
        spool_dir=project / "spool",
        max_iterations=int(overrides.get("max_iterations") or user.get("max_iterations", 60)),
        compaction_enabled=bool(user.get("compaction_enabled", True)),
        compaction_threshold=float(user.get("compaction_threshold", 0.75)),
        compact_repeated_reads=user.get("compact_repeated_reads") is True,
        compact_check_evidence=user.get("compact_check_evidence") is True,
        compact_reinject_question=bool(user.get("compact_reinject_question", False)),
        memory_note_index=bool(overrides.get("memory_note_index", user.get("memory_note_index", False))),
        item_aware_retention=bool(overrides.get("item_aware_retention", user.get("item_aware_retention", False))),
        reset_threshold=float(user.get("reset_threshold", 0.92)),
        keep_recent_tokens=int(user.get("keep_recent_tokens", 12_000)),
        daily_token_budget=int(user.get("daily_token_budget", 0)),
        max_run_tokens=int(overrides.get("max_run_tokens") or user.get("max_run_tokens", 0)),
        max_run_wall_seconds=float(overrides.get("max_run_wall_seconds")
                                   or user.get("max_run_wall_seconds", 0.0)),
        max_run_tool_calls=int(overrides.get("max_run_tool_calls") or user.get("max_run_tool_calls", 0)),
        max_run_cost_usd=float(overrides.get("max_run_cost_usd") or user.get("max_run_cost_usd", 0.0)),
        model_prices=dict(user.get("pricing", {}) or {}),
        alert_thresholds=dict(user.get("alerts", {}) or {}),
        cheap_model=str(overrides.get("cheap_model") or models_raw.get("cheap") or ""),
        router_policy=str(overrides.get("router_policy") or models_raw.get("router") or "off"),
        summary_prompt_variant=str(overrides.get("summary_prompt_variant")
                                   or user.get("summary_prompt_variant", "default")),
        low_priority_pacing=float(overrides.get("low_priority_pacing")
                                  or user.get("low_priority_pacing", 0.0) or 0.0),
        plan_mode=bool(overrides.get("plan_mode", user.get("plan_mode", False))),
        review_policy=str(overrides.get("review_policy", user.get("review_policy", "manual"))),
        review_risk_threshold=int(overrides.get("review_risk_threshold", user.get("review_risk_threshold", 4))),
        rrf_k=int(overrides.get("rrf_k", user.get("rrf_k", 60))),
        rrf_lexical_weight=float(overrides.get("rrf_lexical_weight", user.get("rrf_lexical_weight", 0.8))),
        rrf_dense_weight=float(overrides.get("rrf_dense_weight", user.get("rrf_dense_weight", 1.2))),
        desktop_display=str(overrides.get("desktop_display") or user.get("desktop_display", "")),
        sandbox=str(overrides.get("sandbox") or user.get("sandbox", "off")).lower(),
        sandbox_network=bool(overrides.get("sandbox_network", user.get("sandbox_network", False))),
        sandbox_image=str(overrides.get("sandbox_image") or user.get("sandbox_image", "")),
    )
    cfg.ensure_dirs()
    return cfg
