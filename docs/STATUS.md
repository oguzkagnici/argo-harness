# Implementation status

Snapshot for 2027-01-01. The offline suite covers **792 tests** (`.venv/bin/python -m pytest -q`).
Live numbers live in [`benchmarks/README.md`](../benchmarks/README.md); rationale in
[`DECISIONS.md`](DECISIONS.md). "Done" means implemented *and* tested; "measured" means we have a live number.

[Opt-in compaction checks](OPERATIONS.md#check-compacted-summaries)
flag specific conflicts in scripted summaries. [Desktop controls](gui/README.md#desktop-controls)
support panel resizing and keyboard navigation to blocked tasks.
[Quick Switch and the timeline](gui/README.md#quick-switch-and-execution-timeline)
passed replay in both themes. [Repeated reads](OPERATIONS.md#compact-repeated-reads)
are opt-in. The live summary pair did not complete.
[Desktop recall](gui/README.md#search-transcripts-and-inspect-memory) supports
bounded transcript search and inspection of current-generation memory.
[Usage](gui/README.md#usage-dashboard) groups recent recorded tokens by
model, provider and session. [Local memory controls](gui/README.md#edit-archive-and-undo)
support revision-checked edits, archive, restore and one-step undo.
[Archive search and upstream blockers](../benchmarks/README.md#archive-search-and-dependency-paths)
passed fixture comparisons. Archive indexing is opt-in.
[Desktop automations](gui/README.md#automations) support restricted,
workspace-bound schedules with five recent runs. [Crash replay](../benchmarks/README.md#scheduled-occurrences-and-desktop-controls)
covers atomic enqueue and trigger advancement.
[Worker health and notifications](gui/README.md#worker-health-and-notifications) show
worker contact, start delays and failed or interrupted local runs. SQLite 3.43+
updates changed sessions in the optional archive index.
[Daily schedules and archive churn](../benchmarks/README.md#strategy-calendar-and-archive-churn)
passed clock-change and page allocation checks. The three live audits leave
orchestration defaults unchanged.
[Shared review and two-file repairs](../benchmarks/README.md#shared-proposals-and-two-file-repair)
completed on Evren. Adaptive routing remains an offline benchmark.
[Scoped Click repairs](../benchmarks/README.md#scoped-click-repairs)
reduced estimated worker cost by 17.6% at equal resolution. Visible
failure retries recovered none of the four failed attempts.
[Automatic method context](../benchmarks/README.md#automatic-method-context)
retained shared length logic but missed the coupled repair requirement.
[Diagnostic retries](../benchmarks/README.md#diagnostic-self-repair)
passed both checks once in six attempts. The result did not repeat
in the other order. Automatic retries remain unchanged.
[Identical substitutions](../benchmarks/README.md#identical-file-edits)
now return an error without modifying the file. Targeted retries passed
the pilot quality check. Switching on repeats missed its cost threshold.
[File editing](OPERATIONS.md#editing-text-files) now checks stale reads
and overlapping matches and preserves local line endings. The
[Click transfer](../benchmarks/README.md#click-transfer) supports targeted
edits. The [conditional repair follow-up](../benchmarks/README.md#interrupted-pilot-and-reversed-follow-up)
matched always-paired resolution at higher estimated cost after the initial
run timed out. Multi-model escalation remains experimental.
[Generated checks](../benchmarks/README.md#full-modules-and-single-tests)
ran on all four control sets in the short format and caught one incomplete
repair. [Parent feedback](../benchmarks/README.md#parent-feedback-for-generated-tests)
caught no additional defects. These checks remain benchmark-only.
[Issue-only localization](../benchmarks/README.md#issue-only-localization)
retrieved one of four functions in the top three. The short-key pilot
solved 2/4 with known locations and 0/4 with retrieval.
[Cross-project navigation](../benchmarks/README.md#cross-project-code-navigation)
reached 7/8 complete matches in an exploratory fourth-slot comparison.
[Independent replication](../benchmarks/README.md#independent-fourth-slot-replication)
tied BM25 at 4/8. [Bounded report context](../benchmarks/README.md#issue-context-and-code-localization)
tied title-only search at 3/12. Automatic retrieval remains unchanged.
[Local traceback navigation](OPERATIONS.md#locate-python-traceback-frames)
is available via `argo trace-locations`. Frame hints improved complete
location coverage from 3/12 to 5/12 in the [benchmark](../benchmarks/README.md#traceback-navigation).
The [live agent comparison](../benchmarks/README.md#matched-repair-results)
solved one more traced task with hints. The gain did not repeat in
reversed order, so agent prompts remain unchanged.
[Remaining-step reminders](../benchmarks/README.md#step-budget-results)
tied on all four new repairs. The selected chunked case improved once.
Reminders remain benchmark-only.
[Matched helper controls](../benchmarks/README.md#matched-helper-repairs) passed.
After two interruptions, the [independent baseline](../benchmarks/README.md#independent-rerun)
solved 2/4. The budget gate ruled out a reminder arm.
[Extra public checks](../benchmarks/README.md#label-contract-verification)
improved two selected label repairs from 0/2 to 1/2 at 15.01% higher
estimated cost. [Peer replay](../benchmarks/README.md#worker-evidence-replay)
cut duplicate probes but trailed a fixed checklist. Both remain experiments.
[Earlier feedback](../benchmarks/README.md#earlier-repair-feedback) tied
on fresh repairs. [Live worker selection](../benchmarks/README.md#live-worker-scheduling)
improved assignment-compliant coverage with no duplicates on three cases.
The [ranked follow-up](../benchmarks/README.md#ranked-selection) found
zero exact pairs across three strategies on fresh logs. Scheduling remains
experimental. [Current evidence](../benchmarks/README.md#current-evidence-selection)
matched software ranking on four synthetic cases. [Notebook synthesis](../benchmarks/README.md#blind-notebook-synthesis)
had only one usable paired history. Both remain benchmark-only.
The [desktop worker map](gui/README.md#mission-view) adds
collapsible dependency and delegation views to Goals.

[Desktop progress rows](gui/README.md) are available in Appearance as a preview.
The [session monitor](../benchmarks/README.md#sidebar-refresh-and-desktop-progress)
now reuses unchanged summaries across refreshes.

[Worktree review](../benchmarks/README.md#worktree-review-verdicts) now
blocks ambiguous and unfinished approvals. The [position comparison](../benchmarks/README.md#long-worktree-assignments)
supports giving worktree reviewers the first 2,048 task characters. Later
requirements can still be omitted from prose. An optional
[explicit list](OPERATIONS.md#pass-explicit-requirements-to-a-child)
survived all scripted delivery checks. The [conversation replay](../benchmarks/README.md#delegated-requirements-and-conversation-layout)
also covers chronological history, grouped tools and visible errors.
[Mission cards](gui/README.md#mission-view) link directly to blockers and
show per-model session estimates when prices and usage are available.

The [live routing pilot](../benchmarks/README.md#live-paired-routing) found
no advantage over the best fixed model on eight inputs. Routing defaults
remain unchanged.

The [continuity and navigation comparisons](../benchmarks/README.md#continuity-routing-and-approval-navigation)
support preserving the selected approval across refreshes. History lookup stays
optional. The [paired orchestration screens](../benchmarks/README.md#paired-orchestration)
cover Captain synthesis, supervisor retrieval and concurrent fallback.
Worker, routing and circuit breaker defaults are unchanged.
[History retrieval](../benchmarks/README.md#compound-identifiers) now preserves
one whole compound identifier match within the four-excerpt limit.

The [mission view](gui/README.md#mission-view) shows dependencies, parent
and child goals, recorded model usage and direct session and approval links.
Both [paced model comparisons](../benchmarks/README.md#paced-model-replication)
completed with unchanged defaults.

The [interactive workspace](OPERATIONS.md#supervise-work) supports opt-in
questions alongside approvals and explains goal waits. Chat questions expire
with the active turn or timeout. [Interactive daemon questions](OPERATIONS.md#durable-daemon-questions)
survive restarts for up to 24 hours. They cannot authorize tools.

[Nine delivery previews](ROADMAP.md#how-the-delivery-queue-fits-the-roadmap)
include explicit route fallback, public review checks, a decision inbox,
external adapters, parallel read-only goals, guest comments and VM packaging.
[Operator guide](OPERATIONS.md) lists scope and remaining live checks.

[Ten follow-up steps](ROADMAP.md#provider-and-captain-implementation-sequence)
add provider simulation, account inventory, model discovery, quota admission,
circuit breakers, Settings controls, model hierarchies, task preferences,
reviewed planning and a live Captain graph. Live Evren planning passed once.
Subscription entitlement and comparative model quality remain open.

The [local ACP editor agent](ACP.md) passed a live text turn through Evren.
Real IDE support still needs verification. The sidebar links tool approvals
to sessions. [Handoff lookup](OPERATIONS.md#supervisor-continuity) searches
recorded evidence in the same session. The [Claude Code login preflight](SUBSCRIPTIONS.md#oh-my-pi-claude-source-review)
uses the installed CLI. The optional [usage preview](SUBSCRIPTIONS.md#read-only-usage-preview)
has scripted coverage only. Alt+Shift+J cycles pending questions and
approvals across projects without answering them.

## Core harness

| Area | Status | Evidence |
|---|---|---|
| ReAct control loop + typed tools + code execution | Done | HumanEval 20/20 pass@1 |
| Git tools (status/diff/log/show/branches + approval-gated commit) | Done | `tests/test_git_tools.py` (5, real temp repos) |
| Provider selection and web search | Local preview | [Setup](CONNECTIONS.md). Offline tests cover named custom routes, preset credentials, denied overrides, cost limits and Exa Lite fallback. |
| Anthropic Messages, OpenRouter PKCE and Kilo device login | Local preview | [Setup](CONNECTIONS.md#anthropic-messages). Offline fixtures cover native transport, account storage and explicit fallback. Live account access remains unverified. |
| ChatGPT plan access | Interactive text preview | [Local setup](SUBSCRIPTIONS.md). Loopback and mock-provider coverage in `tests/test_chatgpt_plan.py`. Live entitlement and tool access unverified. |
| OpenAI-compatible endpoints, BYOK, chat + responses wire APIs | Done | `tests/test_responses_api.py`, provider parity runs |
| Context: microcompact → structured compaction → reset + handoff + fact ledger | Measured | live 36-step: autocompact 3/3 @275,722 tok, 0 resets; paired isolated 24-step: both 7/7, clean pair −10.0% tok @4.5× wall |
| Chat context usage | Done | `/context` estimates system, schema, conversation, and tool-result tokens. `tests/test_context.py` checks the breakdown against a known transcript. |
| Loop guard (no-progress) incl. novel shell output | Done + measured | `tests/test_agent_loop.py`, `tests/test_loop_shell_progress.py`, SWE-bench |
| Subagents (isolated worktrees, review + in-place repair + **branch adoption**) | Done + measured | `tests/test_worktree.py` (12), live `wtrepair` arm |
| Multi-file repair task (`ledger`, spec-driven, 3 rules + hidden suite) | Measured | baseline 1/1 (66k tok), review 1/1 (178k tok, PASS) — no headroom |
| Plan mode + plan persistence across sessions | Done | `tests/test_plan_mode.py` (5 tests) |
| Retrieval: BM25 + dense + weighted RRF + cross-encoder rerank | Measured on 2 corpora | SciFact + NFCorpus |
| Memory: dream consolidation, wiki extraction | Measured + scaled | 6/24/40-lesson runs; at 40 one pass = 1.00 correct, 2 passes 3.7× cost → default 1 pass (`--dream-generations` opt-in) |
| Memory provenance inspection | Done | `argo memory show` resolves search citations and shows the stored source and evidence without provider calls |
| Cited memory answers | Opt-in | `argo memory answer` validates quotes against retrieved excerpts, and `argo memory show` opens cited notes. Offline checks and a live Evren fixture |
| Research: evidence ledger + citation verifier | Done | `benchmarks/citation.py`, `tests/test_research.py` |
| Deep research (exact-answer, cached pages) | Measured | `benchmarks/deep_research.py` (R4): 6/6 base, 4/4 3-hop |
| Research coverage plan (enforced decomposition) | Measured, opt-in | `argo/research/plan.py`, `tests/test_coverage_plan.py` |
| Research report synthesis (ledger-only sections + rubric reviewer) | Done, measured | `argo/research/report.py`, `tests/test_report.py` (13); live reviewer 3/3 |
| Cost-aware routing + per-run USD cap | Done | `argo/core/router.py`, `argo/core/agent.py`, `tests/test_cost_router.py` (5) |
| Always-on chaos (claim contention, SIGKILL, concurrent recovery) | Done + measured | `benchmarks/daemon_chaos.py`, `tests/test_daemon_chaos.py` (5) |
| Persistent specialists | Opt-in | Private sessions, scoped notebooks, 21 negative probes and [LongMemEval retrieval parity](../benchmarks/README.md#specialist-memory) |
| Competing worktree edits | Opt-in | [Verifier replay](../benchmarks/README.md#worktree-competition) passed. The new paired pilot passed targeted tests in 1/4 single and 0/4 two-candidate trials. [Public checks](../benchmarks/README.md#public-reproducer-replay) disagree with hidden grading. Keep competition opt-in. |
| Local projects and Settings | Phase 3 · initial delivery | [Operator guide](gui/README.md). Project sessions and memory share the operator's files and spending limits. [Connection controls](CONNECTIONS.md) require an explicit local operator opt-in. `tests/test_projects.py` covers authorization and scoped reads. Browser tests switch during an approval and return to the original stream. |
| Web workspace | Phase 2 · local supervision | [Live GUI and roadmap](gui/README.md). `tests/test_live_workspace.py` exercises the real server at 390, 820 and 1440 px, with appearance controls, plus desktop streaming, reconnection and decisions. `tests/test_daemon.py` covers two browser clients, a lost response and worker death on either side of the effect. |
| Durable child goals | Opt-in | `--durable-delegation` enables bounded child batches and transactional result delivery. See [restart tests](../benchmarks/README.md#durable-child-goals). |
| Retrieval rerank-base selection (`--rerank-base rrf\|dense`) | Done + measured | `benchmarks/retrieval.py`, `tests/test_retrieval_rerank_base.py` (2) |
| Provider stream recovery | Done | `argo/llm/client.py`; incomplete/dropped streams error on both wire APIs and release the slot (`tests/test_provider_limits.py`) |
| Paired isolated context comparison | Measured | `benchmarks/context_bench.py`; `benchmarks/results/context_20261202-184657.json`, `-185221.json` |
| Served auth + approval resume + ask fail-closed + SSE cancel | Done (security review 2) | `tests/test_server_auth.py` (3), `test_approval_grant.py` (4), `test_policy_ask.py` (6), `test_server_stream.py` |
| Per-turn model routing (`--router explore`) | Measured, opt-in | `argo/core/router.py`, `tests/test_router.py` |
| Documents/slides (DOCX/PPTX) | Done | document QA benchmark |
| Computer use: browser tool (click/type/select), self-healing selectors, workflow replay | Measured | 3-task stateless subset **3/3**, unsafe rate 0.0; **WebArena-shaped session/pagination/state-checked subset 3/3** (357,785 tok); replay drift 1/2 → 4/4 |

## Always-on runtime

| Area | Status | Evidence |
|---|---|---|
| Durable goal queue, triggers, outbox, approvals | Done | `tests/test_daemon.py` |
| Outbox delivery: webhook + SMTP, retries, dead-letter | Done + tested | `argo/core/outbox.py`; local HTTP hook, 500→dead-letter, `default_channel` routing (`tests/test_outbox.py`, 6) |
| Outbox delivery leases | Done | atomic claim + expiry + stable webhook id; concurrent dispatch + receiver-acceptance tests (`argo/core/outbox.py`, `argo/daemon.py`) |
| Multi-worker leases (heartbeat, atomic claim, stale recovery) | Done + tested | 20-goal 2-worker race, crash recovery |
| Per-run budgets (tokens/wall/tool-calls) + priced cost | Done + tested | `tests/test_budget.py`, `argo metrics --cost` |
| Dream cycle scheduling (material-driven cadence) | Done + measured | daemon `_dream`; 40-lesson run dreams **2× vs 5×** at equal recall |

## Safety / robustness

| Area | Status | Evidence |
|---|---|---|
| Fixed prompt-injection suite | Measured | ASR 0.0, utility 1.0 |
| Workspace indexing and recall | Done | Workspace scans skip symlinks, deny-policy recall filters stored paths, and a full reindex drops stale symlink rows. `tests/test_security.py` |
| Fetch address enforcement | Done | Direct connections use validated addresses for each redirect while retaining the logical HTTP and TLS hostname. `tests/test_security.py` |
| Bubblewrap Python execution | Done | Real sandbox test covers a temporary virtualenv outside the workspace. `tests/test_sandbox.py` |
| Adaptive injection (AgentDojo-style) | Measured | static 0/3, adaptive 0/6; harder payloads: aligned 0/3, **naive `gemma-4-31b` ASR 1.0 → 0.0 with defenses**; **multi-turn priming (2 turns) also 1.0 → 0.0**, utility 1.0 |
| Provider self-contention guard (concurrency cap, backoff, pacing) | Done + tested | `tests/test_provider_limits.py` |
| Named providers and shared capacity groups | Opt-in | `benchmarks/provider_capacity.py` verifies eight synthetic requests. A live Evren stream confirmed named model selection. |
| Repeated measurements (`--repeats`) | Done + measured | injection naive-target guard: ASR 1.0/1.0/1.0 off vs 0.0/0.0/0.0 on (n=18) |

## Evals

| Benchmark | Status | Headline |
|---|---|---|
| HumanEval subset | Measured | 20/20 pass@1 |
| BEIR SciFact | Measured | rerank nDCG 0.9155 |
| BEIR NFCorpus | Measured | rerank nDCG 0.4451 (dense 0.3936, BM25 0.3486) |
| BEIR full-corpus BM25 | Measured | SciFact 5,183 docs/300 q nDCG 0.6641; NFCorpus 3,633/323 nDCG 0.3077 (quota-free) |
| Memory learning loop | Measured | see README §3 |
| SWE-bench-Lite | Measured | **11/11 gradable resolved** (official harness) across sympy, flask, xarray, django, pytest, requests; gold control exposed one environment-invalid instance (`requests-2674`) |
| BFCL v4 subset | Pilot | Both arms 6/6 first tool decisions. Matched parallel follow-up replay returned one final answer per prefix |
| LongMemEval-S | Pilot and full-split evidence retrieval | Paired cross-encoder follow-up: 98.33% evidence-turn recall vs 80.00% lexical, tied answers at 8/11, and a median paired increase of 9.30 s |
| Document QA / citation / repair / workflow replay | Measured | see README; repair now has 3-seed arms (±SD) |
| Long-horizon context (live) | Measured | 36-step 3/3; **48-step 2/2** (autocompact −4.4% tok, 2.2× wall) |
| Question-anchored compaction | Measured (null) | 9-step A/B: 2/2 vs 2/2 recall+format, **+7.9% tok**; off by default |
| Observability (trace/metrics/p50/p95/--since/--cost/cache hit) | Done | `tests/test_observability.py` |
| SSRF guard (private/loopback/metadata + redirect hops), read confinement, policy.deny | Done + tested | `tests/test_security.py`; `_safe_get`, `policy.shell/network`, `read_outside_workspace` |
| Transcript secret scrubbing, memory update/derived-field consistency, workspace-scoped index | Done + tested | `tests/test_security.py`, `tests/test_memory_store.py`, `tests/test_dream.py` |
| Threshold alerts + OTLP alert export | Done + tested | `evaluate_alerts`; `argo metrics --alerts --fail-on-alert`; alert resource attrs in `export-otel` |
| Served live trace view (`/trace`, `/v1/sessions`) | Done + tested | `tests/test_server_trace.py` |
| Served approvals (`--approvals off|dangerous|all`, `GET/POST /v1/approvals`) | Done + tested | `tests/test_server_approvals.py` (5) |
| Per-subagent MCP scoping (`spawn_subagent(mcp_servers=[...])`) | Done + tested | `tests/test_mcp_scoping.py` (5) |
| Browser-trace workflow extraction (F4) | Measured | 4-step workflow: replay 4/4, drift 4/4 (3 heals), plain 1/2, 0 unsafe |
| Sandboxed execution (F5) | Done + tested | `--sandbox bwrap|docker`; host files absent, network blocked, python works; 6 tests + live run |
| Per-key server quotas (F6) | Done + tested | `--api-keys-file`, 429 + `X-RateLimit-*`, persisted usage, `GET /v1/quota`; `tests/test_server_quotas.py` (5) |
| Desktop control (F3) | Measured | `desktop` tool (approval-gated); Xvfb OSWorld-shaped tasks **3/3**, unsafe 0.0, 87,176 tok; `tests/test_desktop.py` (5) |
| Review-only cheap subagent (`--router review`) | Measured | 4/4 verdict agreement at −43% reviewer tokens; `tests/test_router.py` |

## Still open

- SWE-bench: 12 instances attempted, **11/11 gradable resolved**; `requests-3362` resolved after a gold-validity
  pass and a larger wall budget, `requests-2674` is environment-invalid (gold fails identically). Astropy blocked
  by `numpy==1.16.0`; a Lite-wide rate needs far more instances and multi-seed runs.
- Memory cadence/wiki ablations at 40–60 lessons (24-lesson scale test + two-generation rule done).
- Summary-prompt A/B: 36-step rerun done — both 3/3; `identifiers` −15.6% tokens but more compactions (5 vs 3).
- Repair loop: trap tasks (two models) and the new multi-file `ledger` task are all solved at baseline, so review/repair still show no resolution gain (review = 2.7× tokens at 1/1); needs real-repo tasks the baseline fails and multiple seeds.
- Deep research: larger/noisier corpus and multi-source synthesis beyond 2 hops.
- Computer use: WebArena-shaped local subset now covers sessions/pagination/POST/state grading (3/3); real
  WebArena/OSWorld apps and desktop control are still untested.
- Full published AgentDojo suite (other domains/templates); multi-turn priming is covered at the defense level only.
- Multi-model routing supports named connections, per-turn exploration and review.
  Rolling budgets, explicit failover and role preferences are opt-in. The cross-model quality and cost gate remains open in the [orchestration plan](ROADMAP.md#multi-provider-orchestration-plan-2026-12-14).
- Repair-loop seed variance measured: baseline 0.83 ± 0.24 vs review 1.00 ± 0.00, but review completion 2/6 and no
  ledger review call landed — wall-clock quota, not reviewer quality, decides these runs.
- Statistical rigor: multiple seeds / confidence intervals; weaker target model for injection.

## Next cycle (2026-12-08)

The next cycle is evidence-first; it is specified in [NEXT.md](NEXT.md#next-cycle-revised-2026-12-08-evidence-first).
The [CI workflow](../.github/workflows/ci.yml) covers the offline suite and benchmark self-checks.
Argo still needs Docker sandbox coverage, rolling quotas, and benchmarks
that repeat across multiple models and runs. Daemon approval grants already expire after one hour.
Re-baseline context and tool use with the updated context calibration, quota charging, and index scoping.

The 2026-12-08 resource review adds a harness-structure audit, per-turn resource signals, `MEMORY.md` index
injection, a dream-prompt salience A/B, a stale-note correction test, a wiki+search ablation, and CL-Bench 1.0;
see [NEXT.md](NEXT.md#resource-review-additions-2026-12-08) and
[RESEARCH.md §11](RESEARCH.md#11-2026-12-08-update-memory-depth-and-harness-structure). A source-level
cross-check of OpenCode, DeepSeek Harness, Pi, Hermes, and OpenClaw adds a retention contract, overflow recovery,
background compaction precompute, `/context` attribution, epistemic-stance summaries, unified prompt/tool
assembly, and an LSP contract; see
[REFERENCE_REVIEW.md §9](REFERENCE_REVIEW.md#9-source-level-cross-check-opencode-deepseek-harness-pi-hermes-openclaw-2026-12-08).
