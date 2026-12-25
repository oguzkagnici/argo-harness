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
| DeepSeek | `DEEPSEEK_API_KEY` | Chat Completions |
| OpenRouter | `OPENROUTER_API_KEY` | Chat Completions |
| `custom:NAME` | The variable bound to `[providers.NAME]`, or keyless | Configured Chat Completions or Responses |

Choose a provider, enter a model ID and apply. The label above the composer
shows the selection for the next message. Selection applies to this project's
chats in this tab. Switching projects restores the tab's previous choice for
that project. Lock or reload restores server defaults. Existing runs continue
on their original route. A follow-up can send prior conversation context and
tool results to the newly selected provider.

Presets use Argo's existing compatible transports. Credential presence does
not verify a model, plan, credit balance or quota. Choose a model supporting
streaming and tool calls with suitable server context and output limits.
Explicit selection bypasses role fallback and cheap-model substitution.
It disables embedding and reranking calls for the turn. Existing budgets
still apply. Cost-capped runs require a matching pricing entry. For rate
limits and capacity groups use a named connection. The default retains its
existing routing, memory and billing behavior.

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
argo subscription list
argo subscription rename work office
argo subscription chat --profile office
```

Sign in again to chat. No subscription is used for the GUI composer, tools
or background workers. See [plan eligibility and alternatives](SUBSCRIPTIONS.md).
The [route tests](../tests/test_connections.py), [browser checks](../tests/test_live_workspace.py)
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
