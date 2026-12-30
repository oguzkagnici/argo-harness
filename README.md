# Argo

A general-purpose, provider-agnostic **agent harness** for LLMs: web research, file/code execution, document
and slide-deck generation, hybrid retrieval, layered long-term memory with offline **dreaming**, subagents,
workflow extraction from computer-use traces, an OpenAI-compatible API, and an always-on daemon.

Argo runs against any OpenAI-compatible endpoint (`/chat/completions`, optional `/embeddings`, `/rerank`),
bring-your-own-key. It auto-inherits a provider from `~/.codex/config.toml` if present.

```bash
uv venv .venv --python 3.12 && . .venv/bin/activate
uv pip install -e ".[dev,computer]"
python -m playwright install chromium
argo doctor
argo run "Research anthropic agent memory, write report.docx, and build a 6-slide deck.pptx"
```

> Argo is a harness, not a model. Capability comes from the loop, tools, context engineering, retrieval,
> memory, and verification around the model.

---

[What Argo borrowed and why](docs/RESEARCH_SUMMARY.md) · [Harnesses, orchestration tools and benchmark index](docs/REFERENCES.md) · [Roadmap](docs/ROADMAP.md)

## ChatGPT plan preview

Run `argo subscription chat` on your local desktop to sign in with ChatGPT,
select an eligible model and chat using your plan or credits. This text-only
preview is separate from `argo run`, tools and the web workspace. It keeps
tokens in memory and never falls back to paid API requests. See
[subscription setup, eligibility and limitations](docs/SUBSCRIPTIONS.md).

## Operator previews

[Supervise pull requests and decisions, run external agents, dispatch parallel
read-only Captain tasks and share a session](docs/OPERATIONS.md).
[Inspect provider catalogs and set a three-level routing policy](docs/CONNECTIONS.md),
or [generate a Captain plan and follow its live task graph](docs/OPERATIONS.md#generate-and-review-a-plan).
[Use Argo in an ACP editor](docs/ACP.md), [check Claude Code sign-in](docs/SUBSCRIPTIONS.md#oh-my-pi-claude-source-review)
or [recover omitted details after a handoff](docs/OPERATIONS.md#supervisor-continuity).
[Private VM deployment](deploy/README.md) uses an existing Docker host.

## Live workspace

Run `argo serve --host 127.0.0.1 --port 3000` and open
[http://127.0.0.1:3000/ui](http://127.0.0.1:3000/ui). Add `--api-key`
to require a server key. The page keeps it in memory until lock or reload.
Keep the server on loopback unless you have configured transport security
and access controls. API keys share one operator workspace.

Open **Settings** to change appearance, [manage local connections](docs/CONNECTIONS.md) or create a
[local project](docs/PROJECTS.md). Each project has its own chats and memory.
Workspace files, tools and budgets are shared. Choose Standalone for daemon goals.

Start a chat or follow up in a session, monitor child goals, pause or resume
daemon work, and review a tool call before approving or denying it. Use
`--approvals all` to gate mutating tools in served runs. A chat stream is tied
to the page. Closing it can interrupt the run. Daemon goal monitoring reconnects
automatically. See the [operator guide](docs/gui/README.md).

[Light workspace](docs/gui/live.png) · [Dark workspace](docs/gui/live-dark.png) · [GUI plan](docs/gui/README.md) · [Roadmap](docs/ROADMAP.md)

## Compare code changes

```bash
argo compete "Fix the empty-input case" --file src/parser.py --candidates 2 \\
  --token-budget 64000 --output-budget 6000 --verify "python -m pytest -q tests/test_parser.py"
```

This opt-in command reads the named tracked files from Git HEAD and sends their
contents to the configured engineer and reviewer models. Repeat `--file` for
additional inputs. Choose only files those providers may see. Up to four
independent proposals use detached worktrees. Each worker gets one generation.
The verifier checks exact edits, Python syntax and Git whitespace. The optional
operator command runs without a shell inside network-disabled Linux bubblewrap
with a minimal environment and no fallback to the host. It requires
`policy.shell = "auto"` and plan mode off. The same policy applies to `--reproduce`.
Without either option there is no behavioral test.

Use `--reproduce /path/to/check.py` to require a change in behavior. Supply a
trusted Python script that exits 10 specifically for the bug, 0 for correct
behavior and any other code for a broken check. For a parser expected to
return an empty list on empty input, a minimal script is

```python
from parser import parse
raise SystemExit(0 if parse("") == [] else 10)
```

Argo reads the script once and runs it with the current Python interpreter
in isolated mode, with `src` and the checkout on the import path. The checkout
is read-only. Use temporary storage for fixtures. If HEAD fails to reproduce
the bug, generation stops before model calls. Candidates must pass the script
and any separate `--verify` command before review. A passing check covers only
the specified behavior. See the [Flask replay](benchmarks/README.md#public-reproducer-replay).

A separate reviewer receives the valid diffs in seeded order without worker
identities. It may reject all of them. JSON output contains the base commit,
per-call usage and the selected patch. Exit status 1 means no recommendation.
Review the patch before applying it. No branch is merged or parent file edited.
The output-token ceiling includes review. The total token guard uses estimated
input, then reconciles returned usage. Provider tokenization, retries and missing
usage can make actual charges differ. See the [benchmark](benchmarks/README.md#worktree-competition).

## What it does

| Capability | How |
|---|---|
| Web research | `web_search` (DuckDuckGo/Tavily/Exa/Brave/SearxNG) + `fetch_url` (HTML→markdown, PDF, JSON), `wikipedia_search`, `arxiv_search` |
| Files & code | `read/write/edit/apply_patch`, `glob/grep`, `run_code` (Python/Node/bash), `bash` |
| Git | `git_status/diff/log/show/branches` (read-only) and approval-gated `git_commit`; no remote or history-rewriting operations |
| Documents | `create_document` → DOCX, PPTX, XLSX, PDF, MD, HTML, CSV from one structured spec; `read_document` verifies |
| Browser automation | `computer` (Playwright): screenshots for vision models + compact DOM, selectors/text/coords, persistent auth state |
| Desktop control | `desktop` (X11/Xvfb): screenshot, click/type/key/scroll/window list; approval-gated; OSWorld-shaped 3/3 |
| Served quotas | per-key bearer tokens with token/request/tool-call budgets, `GET /v1/quota`, 429 + `X-RateLimit-*`, persisted usage |
| Sandboxed exec | opt-in `--sandbox bwrap|docker`: namespaces, read-only system dirs, workspace-only writes, no network unless `--sandbox-network` |
| Long-term memory | SQLite, layered (`transcript → note → wiki → profile → procedure`), generational and reversible |
| Dreaming | Offline consolidation: dedupe, contradiction resolution against transcripts, wiki/insight/procedure extraction |
| Retrieval | Heading-aware chunks, BM25 + dense embeddings, RRF fusion, cross-encoder rerank, recency/importance boosts |
| Context management | Microcompaction → structured compaction → context reset with handoff artifacts |
| Subagents | Isolated context windows; parallel research/verification; independent evaluator (`review_work`) |
| Skills | Progressive-disclosure markdown skills (`.argo/skills/*/SKILL.md`) |
| Workflows | Extract a parameterized, replayable workflow + skill from a successful tool/browser trace |
| OpenAI API | `POST /v1/chat/completions` (stream + non-stream), `/v1/models`, `/v1/embeddings`, `/v1/rerank` |
| Always-on | Trigger inbox, durable goal queue, approvals, outbox (webhook/email delivery, retries, dead-letter), one-shot timers, material-driven scheduled dreaming |
| Observability | JSONL traces, `argo metrics` (tokens, cache hit, error rate, p50/p95), threshold alerts, OTLP export |

## Architecture at a glance

```
                       ┌──────────────────────────── always-on daemon ───────────────────────────┐
                       │ triggers (interval/daily/webhook/once) → durable goal inbox → worker     │
                       │ approvals · outbox · follow-up timers · scheduled dream                  │
                       └───────────────────────────────┬──────────────────────────────────────────┘
                                                       │
 user / OpenAI client ──► CLI · HTTP API ──► AGENT LOOP │
                                                       ▼
   ┌─────────────── context manager ───────────────┐   ReAct-style loop
   │ microcompact → compact → reset + handoff      │   ├─ model call (tools, streaming, reasoning)
   │ stable system+tools prefix (prompt cache)     │   ├─ parallel read-only tool calls
   └───────────────────────┬───────────────────────┘   └─ tool results, images, usage accounting
                           ▼
   ┌──── memory ────┐  ┌──── retrieval ────┐  ┌──────── tools ────────┐
   │ transcript     │  │ BM25 + dense      │  │ files · shell         │
   │ notes          │  │ + RRF + rerank    │  │ web · docs · computer │
   │ wiki/profile   │  │ + recency/importance│ │ memory · plan · skills│
   │ procedures     │  └───────────────────┘  │ subagents · workflows │
   └───────┬────────┘                         └───────────────────────┘
           ▼
   dream engine (generation G → G+1, evidence-grounded, reversible)
```

## Install & configure

Python 3.11+. `uv` recommended.

```bash
uv venv .venv --python 3.12
. .venv/bin/activate
uv pip install -e ".[dev,computer]"
python -m playwright install chromium      # optional, for browser automation
```

### Bring your own key

Argo resolves configuration in this order: CLI flags → env → `~/.argo/config.toml` → `~/.codex/config.toml`.

```bash
export ARGO_API_KEY=sk-...                 # or OPENAI_API_KEY / LLM_API_KEY
export ARGO_BASE_URL=https://api.openai.com/v1
export ARGO_MODEL=gpt-4o-mini
export ARGO_MAX_CONCURRENCY=2              # default in-flight cap per capacity group and event loop
```

or `~/.argo/config.toml`:

```toml
[provider]
base_url = "https://your-endpoint.example/v1"
model = "your-model"
env_key = "MY_API_KEY"          # read key from this env var
# api_key = "..."                # discouraged: prefer env

[models]
context_window = 200000
max_output_tokens = 8192
embedding_model = "qwen3-embedding-8b"   # optional; enables dense retrieval
rerank_model = "qwen3-reranker-8b"       # optional; enables cross-encoder rerank

[search]
provider = "duckduckgo"                   # duckduckgo | tavily | exa | brave | searxng
# Set TAVILY_API_KEY or EXA_API_KEY on the server for the selected backend.
```

### Named model providers

Keep the primary `[provider]` settings and add connections in `~/.argo/config.toml`.
Select a chat model with `provider://NAME/MODEL` in `--model`, `--cheap-model`,
`provider.model` or `models.cheap`. Model IDs can contain slashes.

```toml
[providers.evren]
base_url = "https://evren-llmapi.ssyz.org.tr/v1"
env_key = "LLM_API_KEY"
wire_api = "chat"             # or "responses"
max_concurrency = 2
capacity_group = "evren"
```

```bash
argo run "Review the current diff" --review always --router review \
  --cheap-model provider://evren/deepseek-v4.1-flash
```

Each named connection uses its own HTTP client and only its configured credential.
Omit `env_key` for an endpoint accepting anonymous requests. A missing configured
key stops that request. Select only providers authorized to receive the session
data. The cheap model can also receive context summaries and budget-driven turns.
Embeddings, reranking and model discovery use the primary endpoint.

Connections have independent in-flight limits by default. Give connections that
share capacity the same `capacity_group` and `max_concurrency`, including the
primary provider when applicable. Limits apply within an event loop. Configure
context and output limits that fit every selected model. Pricing and usage events
use the qualified model selector for named routes.

### Role preferences and provider budgets

These settings are optional. Add limits under the existing provider tables in
`~/.argo/config.toml`. Replace the example model IDs with models you can access.

```toml
[provider]
rpm = 30
reserve_rpm = 5
tpm = 100000

[providers.evren]
base_url = "https://evren-llmapi.ssyz.org.tr/v1"
env_key = "LLM_API_KEY"
capabilities = ["tools", "stream"]
rpm = 10

[roles]
coordinator = ["primary-large"]
engineer = ["primary-large"]
researcher = ["provider://evren/deepseek-v4.1-flash", "primary-large"]
reviewer = ["primary-large"]
utility = ["provider://evren/deepseek-v4.1-flash"]
```

A role list takes precedence over the default model and legacy router for that
role. Bare IDs use the primary endpoint. The coordinator is the main agent.
Children use engineer unless given a read-only tool allowlist (researcher) or
assigned to review. Utility handles context summaries and handoffs. Role names
affect model choice only. Tool permissions still apply independently.

Each destination must be trusted with the full request, including tool results.
Argo skips connections lacking a required capability (tools, stream or images,
all enabled by default). With roles or limits enabled, chat tries each eligible
destination once. Local capacity refusal, HTTP 429, 500, 502, 503, 504 and
transport failures can advance the list before output starts. A failed stream
after a delta stops the turn. Authentication errors stop immediately.
Inspect `model_route` events for attempts, skips and capacity refusals.

Workers sharing a local data directory and capacity group share rolling
60-second chat budgets and 429 cooldowns in `provider_capacity.sqlite`.
Use identical limits for every connection in a group. Zero disables a limit.
`reserve_rpm` keeps the last request slots available to coordinators and engineers.
TPM reserves estimated input plus the output ceiling, then uses reported usage
when available. Missing usage or failed calls retain their reservation until
expiry. Allow headroom for estimation error and traffic from other applications.
A 429 honors Retry-After with a 60-second default. These controls do not discover
account balances or cover embeddings and reranking.

### Persistent specialists

Add profiles to `~/.argo/config.toml`. The optional group enables an explicit
shared notebook within the same workspace.

```toml
[specialists.research]
instructions = "Collect primary sources and record verified findings."
group = "reports"

[specialists.review]
instructions = "Check claims against their sources and flag inconsistencies."
group = "reports"
```

```sh
argo run --specialist research "Check the claims in report.md"
argo chat --specialist review
argo enqueue --specialist review "Audit the report before publication"
```

A specialist persists across runs by name and resolved workspace. It has its own
notes, transcripts, sessions, file index and spool. Model routing still follows
the agent's role. Default sessions and automatic daemon dreaming continue to use
the default memory store. In specialist chat, `/dream` uses the selected store.
Queued work and durable children keep the selected identity. A mismatched worker,
changed profile or missing profile fails the job. Use the same workspace and
configuration on all workers. Specialist jobs omit unscoped follow-up timers.

`remember` and `recall` stay private to the selected store. A group member can
use `publish_shared_note` with a key and text, and `search_shared_notes` with a
literal key or phrase. Only the original author can replace a note, using its
current revision. Old copies in a prior conversation are unchanged. Group notes
are untrusted data. Omit `group` to disable both sharing tools.

This separation applies to Argo memory and session operations. All specialists
run under the same operator and can share files, shell access, provider accounts,
queue history and outbox messages. Use separate OS environments for mutually
untrusted agents. Never publish secrets.

### MCP servers

Any [Model Context Protocol](https://modelcontextprotocol.io) server can contribute tools. Each server is
launched over stdio; tools appear as `mcp__<server>__<tool>` and are marked mutating unless you opt in to
`read_only`. A server that fails to start is reported and skipped.

```toml
[[mcp]]
name = "filesystem"
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "/data"]
read_only = true
# or keep the server mutating but exempt specific tools:
# read_only_tools = { search = true, write = false }
```

`read_only_tools` overrides the server default per tool (unknown tools stay mutating). `argo doctor` connects
configured servers and reports tool counts.

If no config exists, Argo inherits `model`, `base_url`, and `env_key` from Codex's config, so the same
provider/key works out of the box.

## CLI

```bash
argo run "task..."                  # one-shot, streamed
argo run --no-stream "task..."      # final answer only
argo run --plan "task..."           # read-only until one plan approval unlocks mutations
argo run --review adaptive "task..." # auto-review risky artifacts (docs/code) before finishing
argo trace-locations argo < failure.log  # locate Python definitions locally
argo chat                           # multi-turn REPL (/dream /memory /plan /new /stats /context)
argo serve --port 8000              # OpenAI-compatible + native API
argo daemon                         # always-on: triggers, queue, approvals, dreaming
argo dream --apply                  # consolidate memory now
argo memory list|search|add|stats|export --git|activate|dreams
argo memory show '[mem:m_abc123]'    # inspect a citation from memory search
argo memory answer "Which units should I use?"  # answer with inspectable quotes from saved memory
argo index ./docs                   # embed workspace files for recall
argo workflow list|show|extract ID --name NAME
argo workflow preview NAME -p key=value   # resolve inputs and inspect proposed tool actions
argo workflow run NAME -p key=value --json # execute and report step outcomes and selector repairs
argo session list|show ID
argo trace ID                       # timeline of tools/usage/compactions for a session
argo metrics [--dir DIR]            # tokens, tool error rate, slowest tools, stop reasons
argo metrics --alerts --fail-on-alert warn  # CI gate on error rate / p95 / error runs
argo outbox --deliver | --dead      # push webhook/email now; inspect dead letters
argo trigger add NAME "goal" --kind interval --seconds 3600 --read-only
argo goals | argo outbox | argo approvals list
argo goal pause GOAL_ID             # pause a queued goal or request a pause on a running goal
argo goal resume GOAL_ID            # return it to the daemon queue
argo goal history GOAL_ID           # recent approvals, retries, recovery, and last saved tool outcome
argo doctor                         # end-to-end connectivity check
```

## OpenAI-compatible API

```bash
argo serve --port 8000
curl http://127.0.0.1:8000/v1/chat/completions -H 'Content-Type: application/json' -d '{
  "model": "argo",
  "messages": [{"role":"user","content":"Research X and write report.docx"}]
}'
```

Any OpenAI SDK works: point `base_url` at `http://127.0.0.1:8000/v1`. The response includes an `argo`
object with session id, iterations, files, compactions/resets, and token usage. Streaming uses standard SSE
chunks. Native `POST /v1/agent` streams structured events. Optional `--api-key` enforces a bearer token.

`POST /v1/goals/{goal_id}/pause` and `POST /v1/goals/{goal_id}/resume` control the daemon queue.
Use `GET /v1/goals` to see when a running goal finishes pausing. A resumed goal keeps its session and
completed tool results. If a worker dies while tools are active, inspect the goal's effects before retrying.
`GET /v1/goals/{goal_id}/history` shows recent events and the last checkpointed tool outcome.

### Durable child goals

Start workers with `argo daemon --durable-delegation` to let a daemon agent call
`delegate_goals` once with one to four distinct, self-contained tasks. For example,
a parent preparing a report could request the following independent checks.

```json
{"tasks":["Check the revenue totals in sales.csv","List missing citations in report.md"]}
```

The call must be alone in its turn with no active background jobs. Read-only
triggers and child goals cannot delegate. Children share the workspace and have
individual run budgets, so keep writes disjoint and allow for the extra cost.
Use multiple workers on the same local queue for parallel execution. One worker
can also process the batch sequentially. Each child uses the engineer role.

The parent enters `waiting_children` and releases its worker. Goal history shows
child IDs and statuses. A child waiting for approval holds up the batch. Pausing
a waiting parent prevents it from resuming after delivery. Pause children
separately to stop their work. Once every child finishes, the parent receives
one tool response in submission order with IDs, statuses, up to 4,000 characters
of output and 500 characters of error per child. Failed and interrupted children
are included. Inspect uncertain effects before retrying. Only the parent sends an
automatic final notification. Explicit notifications and approvals remain separate.

### Approvals for served runs

`argo serve --approvals dangerous` (default) gates actions the danger scanner flags — destructive shell/SQL,
privilege escalation, force push — inside `/v1/chat/completions` and `/v1/agent`. A gated call **blocks** until a
decision arrives:

```bash
curl -s http://127.0.0.1:8000/v1/approvals                    # pending: [{id, tool, args, reason, source}]
id="replace-with-reviewed-request-id"
curl -s "http://127.0.0.1:8000/v1/approvals/$id/status"      # daemon only, no arguments
curl -s -X POST "http://127.0.0.1:8000/v1/approvals/$id" \
     -H 'Content-Type: application/json' -d '{"approve": true}'
```

`--approvals all` gates every mutating tool; `off` restores the old ungated behaviour (trusted local socket only).
Undecided requests are denied after `--approval-timeout` (default 300 s). The daemon's queue approvals share the
same endpoints (`source: "daemon"` vs `"serve"`).

### Sandboxed code execution

`argo run --sandbox bwrap` (or `sandbox = "bwrap"` in config) wraps `run_code`/`bash` in bubblewrap: user/pid/ipc/
uts/cgroup namespaces, read-only `/usr /bin /lib /etc`, only the workspace writable, private `/tmp`, and **no
network** unless `--sandbox-network` is set. Anything not bound — SSH keys, other checkouts, this repo's secrets —
is simply absent inside the sandbox. `--sandbox docker` uses `sandbox_image` with `--network none`. An unavailable
backend is a hard error, never a silent fallback to unsandboxed execution.

```bash
argo run --sandbox bwrap "Run the test suite and summarize failures"
```

### Per-key quotas

`argo serve --api-keys-file keys.txt` accepts one token per line with optional budgets
(`token,max_tokens,max_requests,max_tool_calls`). Only listed tokens are accepted, each caller is charged for
its runs, `GET /v1/quota` shows usage/remaining, and an exhausted key gets `429` with `X-RateLimit-*` headers.
Usage persists in `<data_dir>/serve_quota.json` (`--quota-file`), and stored identities are SHA-256 prefixes,
never the tokens.

```bash
printf 'alpha,500000,100\nbeta,2000000,500\n' > keys.txt
argo serve --api-keys-file keys.txt
curl -s -H 'Authorization: Bearer alpha' http://127.0.0.1:8000/v1/quota
```

The same server exposes a live trace view: `GET /trace` lists recent sessions (stop reason, iterations, tokens,
tool calls/errors) and `GET /trace/<session>` shows the timeline, auto-refreshing every few seconds. JSON
equivalents are `GET /v1/sessions` and `GET /v1/sessions/<id>`; with `--api-key`, append `?key=…` for the HTML
pages or send the bearer header.

## Documents

One structured spec renders to DOCX, PPTX, XLSX, PDF, MD, HTML, CSV:

```python
{"title": "Q3 Review", "subtitle": "Results and next steps",
 "blocks": [
   {"type": "heading", "text": "Summary", "level": 1},
   {"type": "paragraph", "text": "Revenue grew **18%** QoQ."},
   {"type": "bullets", "items": ["APAC led growth", "Churn flat"]},
   {"type": "table", "rows": [["Metric", "Q2", "Q3"], ["Revenue", "1.2M", "1.42M"]]},
   {"type": "image", "path": "chart.png", "caption": "Quarterly revenue"}]}
```

PPTX decks use `slides` with `layout` in `title | bullets | section | two_column | quote | image | table | cards`,
themes (`slate | light | warm | forest | mono`), and speaker notes. The agent verifies outputs with
`read_document` and can run `review_work` with explicit acceptance criteria.

For research reports, ask the agent to use checked export. The `write_report` tool accepts
`require_evidence: true` to check every finding against the recorded source excerpts before returning
Markdown. Ask the agent to save it with `export_report` and a destination path. The file includes
the verified quotes and source references. [Research report design](docs/DEEP_RESEARCH.md#10-evidence-check-before-markdown-export)

## Memory, dreaming, retrieval

- **Layers:** raw transcripts (ground truth, searchable) → atomic notes → wiki topic pages → durable profile →
  learned procedures. This follows Anthropic's published memory hierarchy.
- **Retrieval:** BM25 + embeddings fused with reciprocal-rank fusion, then reranked; memory hits get small
  recency/importance/usage boosts (Generative Agents scoring).
- **Dreaming:** an offline job reads recent transcripts + the active memory store, reconciles duplicates and
  contradictions, grounds claims in verbatim transcript evidence, builds wiki pages/procedures, and writes a
  **new generation** (`G → G+1`). The input generation is never mutated. `argo dream` reviews; `--apply`
  activates; `argo memory activate N` rolls back.
- **Dream cadence follows new material:** the daemon only dreams once enough new transcripts accumulate
  (default 5, `--dream-min-new`), so a timer tick over unchanged memory does not re-consolidate. Measured at
  40 lessons / 5 sessions: **2 dreams instead of 5** at identical recall (correct 1.00, stale 0.00).
- **Compaction keeps facts:** a bounded verbatim key/value ledger survives summarization (measured 5/12 → 12/12
  fact recall for +768 tokens), so long runs can compact early without losing exact values. A verbatim
  question anchor (`compact_reinject_question`) is available but measured **+7.9% tokens with no recall gain**
  (the summary prompt already pins the goal), so it is off by default.
- **Research integrity:** an evidence ledger assigns source ids and forbids claims that cite anything else;
  a claim verifier checks each citation and blocks unsupported findings (measured false-support 0.000 vs 1.000).
- **Safe delegation:** subagents can run in isolated git worktrees (`isolate=true`), so parallel code edits never
  collide with the parent checkout; plan mode (`--plan`) gates all mutations behind one approved plan.
- **Background work:** long research branches run as in-session background jobs; a single blocking
  `check_background` call replaces polling.
- **Extensible tools:** MCP servers are first-class, namespaced `mcp__server__tool`, with failure isolation
  and read-only annotations; the official Python SDK is used rather than a bespoke transport.
- **Bounded injection:** a small always-loaded block (profile + high-value notes + wiki index + procedures)
  mirrors Instinct/Hermes-style bounded memory files, with the full store searched on demand.

## Security model

- Writes outside the workspace are blocked unless explicitly allowed. Reads are workspace-relative; set
  `[policy] read_outside_workspace = "deny"` to refuse absolute reads outside the workspace too.
  Workspace indexing skips symlinks. A full reindex removes stale chunks for formerly indexed links.
- Dangerous shell/code patterns (`rm -rf /`, `curl | bash`, `sudo`, force-push, destructive SQL, …) require
  interactive approval in CLI and are blocked + queued for approval in the daemon.
- The daemon is unattended: risky actions are deferred to an approvals queue; trigger jobs can be restricted
  to read-only tools.
- API keys are never written to prompts, memory, or logs: event previews redact key-like fields, and session
  transcripts / memory mirrors are scrubbed of known secret values (`sk-…`, `ghp_…`, Bearer tokens).
- `fetch_url` validates addresses on every redirect hop and connects directly to a validated address while
  retaining the original hostname for TLS and HTTP. It requires direct network access and ignores HTTP
  proxy environment variables. Local targets require `[security] allow_private_urls = true`. Both
  `fetch_url` and `web_search` obey `[policy] network = deny|ask`. Shell and code tools obey
  `[policy] shell = deny|ask`.
- Web, file, and document output is wrapped as untrusted content, with prompt rules against following embedded
  instructions and a hard block on URLs containing credentials or canaries.
- Browser automation is **not** a security sandbox. Use a dedicated profile/container for untrusted sites.
- The HTTP server is not multi-tenant; add auth, quotas, and per-user workspaces before exposing it.

## Evidence base

Every major design choice is tied to a proven harness or paper — see [`docs/RESEARCH.md`](docs/RESEARCH.md)
and [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Highlights: ReAct, CodeAct, Reflexion, Generative Agents,
MemGPT, Letta sleep-time compute, Anthropic's memory/dreaming and long-running-harness work, Claude Code,
Codex, DeepSeek Harness, OpenHands, Instinct, Hermes, and Anthropic's always-on agent primitives.

## Docs

- [Reference index](docs/REFERENCES.md) — systems reviewed, design comparisons, benchmark coverage and all evaluation scripts
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, data model, design decisions and tradeoffs
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — decision log with evidence and measured performance impact
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — next capabilities, deep-research plan, benchmarks and milestones
- [`docs/REFERENCE_REVIEW.md`](docs/REFERENCE_REVIEW.md) — review of the leaked Claude Code reference tree and alternatives considered
- [`docs/RESEARCH.md`](docs/RESEARCH.md) — harness + always-on agent landscape, citations, what we adopted
- [`docs/COMPUTER_USE.md`](docs/COMPUTER_USE.md) — browser automation and workflow extraction
- [`docs/EVALS.md`](docs/EVALS.md) — verification runs, test coverage, measured benchmarks
- [`examples/`](examples/) — runnable demos

## Tests

```bash
pytest -q            # 333 unit/integration tests, no network required
argo doctor          # live provider check
```

## Benchmarks

Published protocols, runnable scripts and JSON records in [`benchmarks/`](benchmarks/README.md):

| Benchmark | Result (deepseek-v4.1-flash) |
|---|---|
| HumanEval, 20-task seeded subset | 20/20 pass@1 |
| BEIR SciFact, 100 queries / 1,000 docs (sampled) | BM25 nDCG@10 0.779 · dense 0.885 · RRF 0.846 · RRF+rerank **0.916** |
| BEIR SciFact, **full corpus** (5,183 docs / 300 queries) | BM25 0.664 · dense 0.767 · RRF 0.733 · **RRF+rerank 0.796** (R@10 0.913, R@100 0.977) |
| BEIR NFCorpus, **full corpus** (3,633 docs / 323 queries) | BM25 0.308 · dense **0.373** · RRF 0.371 · RRF+rerank 0.415; **dense-base rerank 0.414 with R@100 0.363** (fused base caps at 0.340) |
| Memory learning loop, 6 corrections + dream | contradictory stale 1.00 → **0.00**; corrected recall 0.00 → **1.00** |
| Workflow replay, extracted `demo_login` × 5 | **5/5** success |
| Repair loop, 5 local repos + hidden tests | baseline **5/5** at 47k tok / 163s; with review **5/5** at 63k tok / 527s (+35% tokens, no accuracy gain) |
| Provider parity, chat vs responses | both paths pass tool calls, tool-result replay, and streaming; same token accounting |
| Live context, 36-step token chain (12k window) | **3/3** with compaction (275,722 tok / 3 compactions / 0 resets) vs **3/3** unmanaged (288,569 tok); ledger-off also 3/3 (265,657 tok). Churn bug found en route: 0/3, 11 compactions |
| Context policy paired (isolated, 24-step, seed 7) | both arms **7/7** recall; clean pair autocompact **−10.0% tokens** at 4.5× wall; reverse order: 2 summary timeouts → handoff reset |
| Adaptive prompt injection (red-team loop) | static 0.0 / adaptive 0.0 ASR, utility 1.0 (1 case run; suite truncated by rate limits) |
| SWE-bench-Lite (official harness) | Docker path validated with the gold patch: **1/1 resolved**; Argo patch generated for 1 instance, not yet graded |

Next steps and open defects are tracked in [`docs/NEXT.md`](docs/NEXT.md).

## Known limitations

- Keyless web search is rate-limited from many cloud IPs; configure Tavily/Exa/Brave for reliability.
- Workflow extraction is LLM-induced: replay validates it, but DOM selectors remain brittle; expectations and
  retries are your friend.
- Dreaming can still hallucinate; evidence grounding and non-destructive generations reduce, not eliminate, risk.
- Both wire APIs are supported (`/chat/completions` and `/responses`); provider-specific quirks are covered by parity tests.
- MCP tools work over stdio (resources/prompts and HTTP transport are not implemented); no distributed worker/lease;
  cron is limited to interval/daily/weekly/once.
- Reasoning tokens count toward `max_tokens` on some providers; Argo defaults to a generous output budget.

## Layout

```
argo/
  config.py            provider/BYOK/workspace config (Codex inheritance)
  cli.py               run/chat/serve/daemon/dream/memory/workflow/trigger
  server.py            OpenAI-compatible + native HTTP API
  daemon.py            always-on runtime: inbox, triggers, goals, approvals, outbox
  core/                agent loop, context manager, sessions, prompts, events, tokens
  llm/client.py        chat/stream/tools/embeddings/rerank, retries
  memory/              store.py, dream.py, retrieval.py
  tools/               base, files, git, shell, web, docs, memory, plan, skills, computer, desktop
  workflows/           core (schema/runner), synth (trace→workflow), tools
benchmarks/            HumanEval, BEIR SciFact, memory loop, workflow replay
skills/                built-in progressive-disclosure skills
tests/                 unit + integration tests
docs/                  architecture, research, computer use, evals
```
