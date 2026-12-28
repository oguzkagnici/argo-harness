# Local connection management

Start Argo on the same desktop as your browser. Set a dedicated server bearer
key and the provider variables you want to use in your shell or secret manager.

```sh
argo serve --host 127.0.0.1 --port 3000 --api-key "$ARGO_OPERATOR_KEY" --manage-connections
```

Open `/ui`, unlock with the server key, then open **Settings → Connections**.
Management requires an explicit opt-in, a loopback IP and one operator key.
Keep this interface off shared proxies and tunnels. Anyone with operator access
can run tools and spend against configured accounts. Ordinary server mode retains
the read-only inventory. The page never requests model API keys.

## Choose a provider

| Selection | Server credential | Protocol |
|---|---|---|
| Server default | Existing server configuration | Existing routing policy |
| OpenAI | `OPENAI_API_KEY` | Responses |
| Anthropic | `ANTHROPIC_API_KEY` | Anthropic Messages |
| DeepSeek | `DEEPSEEK_API_KEY` | Chat Completions |
| OpenRouter | `OPENROUTER_API_KEY` (or `argo subscription login openrouter`) | Chat Completions |
| Kilo | `KILO_API_KEY` (or `argo subscription login kilo`) | Chat Completions |
| Gemini | `GEMINI_API_KEY` | Chat Completions |
| Groq | `GROQ_API_KEY` | Chat Completions |
| xAI | `XAI_API_KEY` | Chat Completions |
| Mistral | `MISTRAL_API_KEY` | Chat Completions |
| Together | `TOGETHER_API_KEY` | Chat Completions |
| Fireworks | `FIREWORKS_API_KEY` | Chat Completions |
| Cerebras | `CEREBRAS_API_KEY` | Chat Completions |
| DeepInfra | `DEEPINFRA_API_KEY` | Chat Completions |
| HuggingFace | `HF_TOKEN` | Chat Completions |
| Ollama | Keyless (`127.0.0.1:11434/v1`) | Chat Completions |
| LM Studio | Keyless (`127.0.0.1:1234/v1`) | Chat Completions |
| llama.cpp | Keyless (`127.0.0.1:8080/v1`) | Chat Completions |
| `custom:NAME` | The variable bound to `[providers.NAME]`, or keyless | Configured Chat Completions, Responses, or Anthropic Messages |

Choose a provider, enter a model ID and apply. The label above the composer
shows the selection for the next message. Selection applies to this project's
chats in this tab. Switching projects restores the tab's previous choice for
that project. Use **Save as project preference** in a named project
to restore a selection on future opens. Save Server default to clear it.
The server stores names and models in its workspace settings. Already open
tabs retain their choice until lock or reload. This applies to the managed
UI only. A CLI or API client must choose a route explicitly. Existing runs continue
on their original route. A follow-up can send prior conversation context and
tool results to the newly selected provider.

Presets use Argo's existing compatible transports. Credential presence does
not verify a model, plan, credit balance or quota. Choose a model supporting
streaming and tool calls with suitable server context and output limits.
Explicit selection bypasses default role fallback and cheap-model substitution.
A managed selection can include a primary, an alternate and a final reserve.
All three must be approved to receive the conversation and incur charges.
By default Argo tries the primary first. Optionally prefer the alternate for
one task class. Argo matches the first whitespace-delimited word of the new
message, ignoring case, against the verbs shown in Settings. For example,
“Review this patch” swaps the first two choices for this turn. “Please review”
keeps their original order. This deterministic policy is opt-in.

Each managed chat request attempts a given route at most once. A local capacity
refusal, open circuit or HTTP 429 before output allows the next route.
Authentication errors, transport errors, 5xx responses and partial streams stop
the current request. The circuit opens on three transient server or transport
failures since the last successful completion. After 30 seconds one caller
can probe recovery. A successful response clears the failure count.
The local operator view shares health per connection and model across projects.
Restarting the process resets health. SQLite capacity budgets remain separate.

Explicit selection disables embedding and reranking calls for the turn. Existing budgets
still apply. Cost-capped runs require a matching pricing entry. For rate
limits and capacity groups use a named connection. The default retains its
existing routing, memory and billing behavior.

## Catalog and accounts

Settings shows compatible endpoints, ChatGPT profile labels and locally
installed external CLIs together. Only endpoints can join a managed chat
chain. A CLI installation says nothing about login or billing. For separate
authorized accounts create distinct named connections and environment variables.
Use a shared capacity group for accounts that share a provider limit.

**Check connection & list models** makes one explicit GET to the selected
endpoint's `/models` path. Argo accepts at most the first 1,000 entries and
shows compatible IDs. Tool and image hints come from provider metadata.
Missing fields stay unknown. Configuration controls which capabilities the
runtime allows. A successful catalog read does not verify inference.
The operator can still enter a model ID manually.

## Usage indicators

For a selected route, Settings matches the model ID against configured
prices per million input and output tokens. Run details shows recorded
usage and estimated cost. The provider panel reads only numeric
`x-ratelimit-remaining-requests` and `x-ratelimit-remaining-tokens` from
managed turns in this server process. Missing values are unknown. A zero
is a real observation. For 60 seconds, managed routing compares fresh hints
with active calls and estimated input plus the output allowance. A provider
that omits headers on the next response clears the previous reading. After 60 seconds the UI marks the sample stale.
The sample is shared by route and model across projects and disappears
on restart. These short-window values cannot establish subscription balance,
credit, reset time or Argo server-key quota.

## Custom endpoints

**Set up a custom endpoint** generates a TOML block. Review the destination,
append the block to `~/.argo/config.toml`, set the chosen variable in the server
environment and restart. Only bind credentials intended for that exact server.
Leave the variable blank for a keyless endpoint. The form accepts HTTPS and
loopback HTTP. Credentials, URL parameters and fragments are excluded.

```toml
[providers.evren]
base_url = "https://evren-llmapi.ssyz.org.tr/v1"
env_key = "LLM_API_KEY"
wire_api = "chat"
```

Select `custom:evren` and type `deepseek-v4.1-flash` if available to your
account. The native equivalent is a `connection` object in the `/v1/agent`
request with `{"name":"custom:evren","model":"deepseek-v4.1-flash"}`.
The server resolves the name against its own configuration. The request
cannot override the endpoint, pass credentials or name an environment variable.
The default, daemon and other clients retain their configuration.

## Anthropic Messages

Select **Anthropic** in Settings or configure the default client in
`~/.argo/config.toml` with an available model ID.

```toml
[provider]
wire_api = "anthropic"
base_url = "https://api.anthropic.com/v1"
model = "claude-sonnet-4-6"
```

Set `ANTHROPIC_API_KEY` in the environment. This uses the
[Messages API](https://platform.claude.com/docs/en/api/messages) and its API
billing. Claude subscription tokens are unsupported. The default Messages
client disables embedding and reranking calls. It ignores inferred Codex
settings and generic API key variables. For a compatible gateway, configure
its own URL and dedicated `env_key` together. Token counts include cache reads
and writes. Simple input/output price estimates do not account for distinct
cache rates.

## Subscription accounts

**ChatGPT registrations** opens the server's default browser for sign-in
and requests the model catalog. Argo attempts to revoke the renewable session
after checking it. The web client receives the count and local registration
labels. Past consent does not establish active access. Finish or decline the
browser prompt before locking. Closing the UI alone can leave the local
sign-in waiting for the callback. Review access in [ChatGPT settings](https://chatgpt.com/settings/usage).

Use **Rename registration** to change a label without replacing another
registration. CLI equivalents and the text-only chat command follow.

```sh
argo subscription connect --profile work
argo subscription login openrouter
argo subscription login kilo
argo subscription list
argo subscription rename work office
argo subscription logout openrouter
argo subscription chat --profile office
```

`openrouter` (public PKCE browser sign-in) and `kilo` (device-code flow) save
minted API keys privately under `~/.config/argo/accounts/` (`0700` dir, `0600`
files). These are plaintext files restricted by OS permissions. Only the
`default` profile is resolved for a preset. Its environment variable takes
precedence, including on explicitly selected fallback routes. Logout removes
the local file. Revoke the credential separately at the provider. ChatGPT
registrations remain separate: sign in again to chat, and no ChatGPT
subscription is used for the GUI composer, tools or background workers. See
[plan eligibility and alternatives](SUBSCRIPTIONS.md).
The [route tests](../tests/test_connections.py), [browser checks](../tests/test_live_workspace.py),
[account tests](../tests/test_accounts.py), [Anthropic wire tests](../tests/test_anthropic_wire.py)
and [identity tests](../tests/test_chatgpt_plan.py) use fixtures. Live model
quality, account eligibility and quota remain unmeasured.

## Web search

DuckDuckGo is the default. Choose a search backend with `ARGO_SEARCH_PROVIDER`
or `[search].provider`. An explicit tool argument can override it. Search
providers are independent of chat connections. Failed or empty searches can
send the same query to DuckDuckGo and Bing. There is no automatic rotation
between paid search accounts.

| Selection | Credential | Published free allowance at review |
|---|---|---|
| `tavily` | `TAVILY_API_KEY` | [1,000 monthly credits](https://tavily.com/pricing). Argo uses [advanced search](https://docs.tavily.com/documentation/api-credits) at two credits per request, about 500 searches if used solely for that purpose. |
| `exa` | `EXA_API_KEY` | [Exa Starter](https://exa.ai/pricing) lists $10 per month, about 2,500 [Lite searches](https://exa.ai/docs/reference/search). Argo requests highlights and marks results untrusted. |

Allowances may change. Argo does not enforce free-tier caps. Before changing
the default, compare both against keyless search on the same dated queries.
Record top-five source recall, citation correctness, actual responding provider,
errors, p95 latency and credits per supported answer. Separate fallback wins.
