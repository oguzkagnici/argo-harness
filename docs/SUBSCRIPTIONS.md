# Subscription access and external agents

## Local ChatGPT preview

Run `argo subscription chat` in a local interactive terminal with a desktop browser.
Choose **Continue with ChatGPT**, review the consent screen and select a model
from the signed-in account's list. Type a message on one line. Use `/exit`
to end the session. Use `argo subscription chat --profile work` to register
a separate account or workspace. Reuse that label for later sign-ins.

This command is for an eligible locally hosted installation using OpenAI's
[ChatGPT plan usage preview](https://developers.openai.com/siwc/token-sharing-open-source).
Requests can consume plan allowance or credits. [Manage usage and disconnect apps](https://chatgpt.com/settings/usage).
Availability depends on the account, workspace and current provider policy.
A displayed model is only a choice. A completed request verifies access for that turn.
Hosted or paid distribution requires a separate eligibility review.

- The browser and CLI must run on the same machine. No token pasting or API key is needed.
- Chat is text only. It sends the current conversation to OpenAI on each turn.
  It has no tools, agent delegation, memory retrieval, daemon jobs, server API or GUI.
  Argo keeps this chat in process memory. OpenAI's own data policies still apply.
- The command ignores API provider configuration. It stops on missing consent,
  expiry, denied access, exhausted quota or an incomplete response. It never retries
  inference on an API key or another account. Start a fresh session to reauthorize.
- A stable opaque host ID, issued client ID, digest of the verified account subject
  and consent flag live under `~/.config/argo/chatgpt/`. Keep that directory private
  and do not copy it to other machines. Argo does not save access, ID or refresh tokens.
  On normal exit Argo attempts to revoke the renewable session, keeping the
  registration for later sign-in. After a crash or failed revocation, review access
  in ChatGPT settings. Closing this chat does not log you out of ChatGPT in the browser.

[Implementation](../argo/llm/chatgpt_plan.py) · [Offline protocol tests](../tests/test_chatgpt_plan.py)

The preview uses a loopback listener on 127.0.0.1, state, nonce, PKCE and
a dynamic client registration. It verifies signed identity claims against
the issuer's keys and checks plan scopes separately. Requests use a fixed
public origin with redirects disabled. Responses carry the full text history
with `store=false` and `stream=true`. Argo displays the answer only after
a successful completion event. The test provider signs fixture identities and
sends real loopback callbacks. Live account authorization and inference remain
unverified. The tests do not establish subscription eligibility or performance.

Protocol sources · [Sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) ·
[Account lifecycle](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) ·
[Model selection and requests](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) ·
[Preview limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations) ·
[Error handling](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)

## Which plans could work?

| Provider | Integration path | Argo decision |
|---|---|---|
| ChatGPT | Direct, user-authorized Responses requests through Sign in with ChatGPT. [Codex app-server](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server) is a separate external-agent path. | Local text preview now. Verify a consenting account before promoting support. Never import Codex credentials. |
| GitHub Copilot | The [SDK authentication guide](https://github.com/github/copilot-sdk/blob/main/docs/auth/authenticate.md) documents signed-in CLI users and OAuth apps with a Copilot subscription. | Next Stage 8 adapter candidate. Explicitly select user billing, check organization policy and isolate the SDK's own tool execution. |
| Claude | [Anthropic's SDK guidance](https://code.claude.com/docs/en/agent-sdk/overview) requires prior approval to offer Claude.ai login or rate limits to third-party users. | Keep supported API access. No Claude subscription login planned without permission. |
| GLM Coding Plan | [Z.ai](https://docs.z.ai/devpack/tool/others) limits plan benefits to supported tools and environments. | A compatible wire protocol alone does not grant access. Defer until Argo is supported. |

## Capy and Claude subscriptions

[Capy documents Claude Pro and Max](https://docs.capy.ai/models-and-pricing#subscriptions)
through the Claude Agent SDK using a user-provided Claude setup token.
Eligible model usage counts against the plan. Cloud machine time remains
separately billable. Capy also lists Codex, GitHub Copilot and SuperGrok
subscriptions, and distinguishes them from coding plans and custom endpoints.

[Anthropic's SDK guidance](https://code.claude.com/docs/en/agent-sdk/overview)
explicitly includes SDK agents in its prior approval requirement for offering
Claude.ai login or rate limits. Capy's public setup instructions do not establish
its approval status or confer permission on Argo. Keep Claude API access separate.
If approved, evaluate a Stage 8 SDK adapter with account isolation, cancellation,
tool approvals and a quota exhaustion test that verifies zero paid retries.

## What T3 Code and Oh My Pi contribute

[T3 Code](https://github.com/pingdotgg/t3code/tree/5af8b66ed9dac8aebff33296b86fed2af09971b7)
is a control plane for coding agents. These findings come from a targeted source review.

| Mechanism | Proposed Argo use | Test |
|---|---|---|
| [Provider adapter registry](https://github.com/pingdotgg/t3code/blob/5af8b66ed9dac8aebff33296b86fed2af09971b7/apps/server/src/orchestration-v2/ProviderAdapterRegistry.ts) and [Codex CLI authentication](https://github.com/pingdotgg/t3code/blob/5af8b66ed9dac8aebff33296b86fed2af09971b7/apps/server/src/provider/CodexCliAuth.ts) | Keep the external runtime, account identity and model selection distinct. T3's CLI path lets app-server own sign-in. Use a capability check before choosing an adapter. | Run two instances of the same provider. Log one out while the other is streaming. No cross-account delivery or fallback. |
| [Turn usage checkpoints](https://github.com/pingdotgg/t3code/blob/5af8b66ed9dac8aebff33296b86fed2af09971b7/apps/server/src/orchestration-v2/turnUsageCheckpoints.ts) and [Codex usage](https://github.com/pingdotgg/t3code/blob/5af8b66ed9dac8aebff33296b86fed2af09971b7/apps/server/src/provider/Drivers/codexUsage.ts) | Track the root attempt separately from independent children. Treat stale snapshots and counter rewinds explicitly. | Replay duplicated, out-of-order and interrupted usage snapshots. Count known attempts once and keep gaps visible. |
| [Restore safety](https://github.com/pingdotgg/t3code/blob/5af8b66ed9dac8aebff33296b86fed2af09971b7/apps/server/src/orchestration-v2/CheckpointRestoreSafety.ts) | Check worktree isolation at admission and again immediately before restoring files. Offer conversation-only rewind when another thread may have changed the checkout. | Start a second writer after admission. Refuse file restoration and preserve the unrelated changes. |

[Oh My Pi's provider catalog](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/README.md)
distinguishes OAuth login, coding-plan endpoints, developer keys and local models.
Its [credential affinity](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/packages/ai/src/auth/affinity.ts)
associates sessions with credential identities. Its [broker and gateway](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/docs/auth-broker-gateway.md)
separate refresh ownership from request forwarding. For Argo, pin each conversation to the
chosen registration. If persistent sign-in is added, serialize renewal and give workers
a request interface without distributing credentials. Do not infer third-party permission
from a provider appearing in another application's catalog.

## Delivery gates

1. **Stages 1–3, local preview.** Verify login, account-specific model discovery,
   one completed text turn and sign-out with a consenting user. Record only redacted
   success states. Login alone does not establish usable quota.
2. **Stage 4, native harness.** Map Argo tools to the supported Responses namespace
   format. Validate streamed arguments, full-history continuation and approval parity
   on fixed BFCL traces. Reject incompatible output caps or tools ahead of dispatch.
   Keep existing API-key providers unchanged. Never silently discard a budget.
3. **GUI Phase 3.** Show active account label, billing source, usage link and
   last known provider limits. Keep unknown quota distinct from zero. Test account
   switches, expired grants, two tabs and cancellation. Make pay-as-you-go fallback
   a separate explicit choice.
4. **Stage 8.** Compare Copilot SDK and Codex app-server adapters. Preserve the
   provider's own session and tool boundaries. Test duplicate delivery, permission
   prompts, child usage and worktree rollback before enabling delegated tasks.

## Claude Code as an external runtime

Public integration code cannot establish another developer's private approval
status. [Oh My Pi](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/README.md)
lists Anthropic OAuth. Capy documents a setup token and SDK.
[T3 Code's authentication adapter](https://github.com/pingdotgg/t3code/blob/5af8b66ed9dac8aebff33296b86fed2af09971b7/apps/server/src/provider/ClaudeAuth.ts)
delegates login and status checks to the Claude CLI. None establishes a
general permission to reuse subscription credentials in Argo's model router.

[Anthropic's published conditions](https://code.claude.com/docs/en/legal-and-compliance#can-customers-offer-claude-code-in-their-products)
describe a separate route for running the unmodified Claude Code binary.
Review and accept the applicable commercial terms before distribution or
hosting. Keep every authentication method available, leave authentication to
Anthropic and require each end user to pay their own provider directly.
Do not collect session tokens, resell usage or intermediate billing. The
[Agent SDK restriction](https://code.claude.com/docs/en/agent-sdk/overview)
still applies to offering Claude.ai login or plan limits in our own harness.

**Stage 8 preview.** [TanneriteStuffedDog's comment](https://www.reddit.com/r/Anthropic/comments/1w9vpue/claude_in_other_harnesses/p8e87gj/)
(reviewed through a public archive) suggested delegating to print mode.
[Anthropic documents this interface](https://code.claude.com/docs/en/headless).
The [local adapter](OPERATIONS.md#external-turns) uses the installed binary,
stdin and JSON output. We did not adopt the comment's token management advice
or its interpretation that restrictions only cover resale. Argo leaves
[authentication precedence](https://code.claude.com/docs/en/authentication)
to the CLI. Interactive login and checking the account remain the user's
responsibility. Test sign-out, revoked access, cancellation, workspace
confinement and zero automatic paid retries. A smaller experiment can expose
read-only Argo project status to Claude Code through a user-configured
[local MCP server](https://code.claude.com/docs/en/mcp). That would put
Claude Code in charge of inference. The MCP experiment remains a proposal.

For the current ChatGPT registration controls see the
[operator guide](CONNECTIONS.md#subscription-accounts).

## Oh My Pi Claude source review

Reviewed upstream revision `2a0fec02ce591f3eb2bb69856051840082350a38`.
The [Pro/Max rule](https://github.com/can1357/oh-my-pi/blob/2a0fec02ce591f3eb2bb69856051840082350a38/packages/catalog/src/compat/rules/auth/anthropic.kdl)
and [account and organization lookup](https://github.com/can1357/oh-my-pi/blob/2a0fec02ce591f3eb2bb69856051840082350a38/packages/ai/src/registry/oauth/anthropic.ts)
implement a direct subscription login path. The
[provider headers](https://github.com/can1357/oh-my-pi/blob/2a0fec02ce591f3eb2bb69856051840082350a38/packages/ai/src/providers/anthropic-headers.ts)
use [Claude Code client identifiers](https://github.com/can1357/oh-my-pi/blob/2a0fec02ce591f3eb2bb69856051840082350a38/packages/ai/src/providers/claude-code-fingerprint.ts).
Source establishes implementation only. No entitlement, current success
or private approval status was independently confirmed.

[Anthropic's credential policy](https://code.claude.com/docs/en/legal-and-compliance)
restricts third-party Claude.ai login, token handling and routing plan usage
for users. Being noncommercial does not establish an exception. Argo leaves
sign-in and inference to the unmodified local Claude Code executable.
Useful independent patterns include [keeping a session on one account](https://github.com/can1357/oh-my-pi/blob/2a0fec02ce591f3eb2bb69856051840082350a38/packages/ai/src/auth/affinity.ts)
and [backing off when refreshing usage windows](https://github.com/can1357/oh-my-pi/blob/2a0fec02ce591f3eb2bb69856051840082350a38/packages/ai/src/usage/claude.ts).

```sh
argo claude-status
argo external claude "Summarize this short question." --require-claude-login
```

The first command runs [claude auth status](https://code.claude.com/docs/en/cli-reference)
without a prompt. Argo prints only the recognized authentication method
and an unknown allowance. The second checks for `claude.ai` immediately
before launching print mode. It stops on an API key, another method or an
unverifiable result. The check cannot guarantee a plan balance or rule out
extra usage charges. Check provider settings before use. Local integration check on 2026-12-26 used the official
Claude Code 2.1.358 Linux x64 executable in an empty HOME with an isolated
workspace. With no credentials, Argo reported `none`. With a synthetic
ANTHROPIC_API_KEY it reported `api_key`. Both returned a null allowance and
the guarded external command exited 1 before sending the synthetic prompt.
The positive `claude.ai` path remains fixture-only. No signed-in subscription
or real balance was tested.

### Read-only usage preview

Run `argo claude-status --usage` to request current overall usage windows.
The default command still performs only the authentication preflight.
For `claude.ai` only, the preview starts a separate nonpersistent Claude
Code process in an empty directory, restricts settings and MCP configuration,
and sends initialize and get_usage control requests. The installed CLI
owns authentication and may contact its service. Argo sends no user prompt
and does not store the control responses.

A supported window contains `used_percent` and `resets_at` under
`allowance.five_hour` or `allowance.weekly`. A missing window or null
allowance means unknown. An unavailable authentication preflight still
exits with an error. No model-specific windows, plan identity or extra
spending are exposed. Do not infer guaranteed capacity or billing from
these observations. They do not affect routing.

The control protocol is version-sensitive. See the [Moonship source
review](MOONSHIP.md#claude-connection) and [scripted checks](../tests/test_claude_usage.py).
Signed-in usage has not been tested.

## Oh My Pi account integration inventory

Audit of `can1357/oh-my-pi` `packages/catalog/src/compat/rules/auth/` (119 rule
files excluding `_order.kdl`):

- **Implemented as public provider interfaces with offline fixture coverage**
  - `openrouter` — public PKCE browser sign-in returning a user-owned API key (`argo subscription login openrouter`).
  - `kilo` — Kilo Gateway device-code flow (`argo subscription login kilo`).
  - `anthropic` — official Messages API with `ANTHROPIC_API_KEY` (`x-api-key` + `anthropic-version`), separate from the unmodified local `claude` CLI runtime.
  - Major OpenAI-compatible presets and keyless local engines (`Gemini`, `Groq`, `xAI`, `Mistral`, `Together`, `Fireworks`, `Cerebras`, `DeepInfra`, `HuggingFace`, `Ollama`, `LM Studio`, `llama.cpp`).
- **Not copied (third-party OAuth client impersonation, client-identity spoofing, or disabled upstream):**
  - `anthropic` / `anthropic-long-lived` (Claude Pro/Max OAuth), `github-copilot` (uses OpenCode's OAuth client ID and mimics Copilot CLI headers), `openai-codex` / `openai-codex-device`, `google-ai-ultra` (disabled upstream), `antigravity-cli`, `cursor`, `perplexity`, `zai-coding-plan`, `kimi-code` / `kimi-code-global`, `xai-oauth`, `muse-code`, `devin-cli` / `devin-windsurf`.
  - Argo keeps ChatGPT plan access on OpenAI's documented [Sign in with ChatGPT open-source preview](https://developers.openai.com/siwc/token-sharing-open-source) and Claude Code on the unmodified local `claude` CLI.
