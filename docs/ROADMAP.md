# Roadmap

Argo is a noncommercial project. The GUI targets desktop only. Account controls help users track their own
plan allowances and API expenses. [Optional hosting ideas](#hosting-brainstorm)
are recorded for future discussion only.

Before adopting an implementation, record a working open-source precedent
or published evidence and run an Argo comparison against the current behavior.
Keep unvalidated alternatives in experiments. Follow the [decision process](DECISIONS.md#evidence-before-adoption).
The [OpenBot review](OPENBOT.md) led to a GUI Phase 3 preview for
[structured questions and wait reasons](../benchmarks/README.md#questions-and-wait-reasons).
The inbox supports active interactive turns and [durable standalone daemon
questions](OPERATIONS.md#durable-daemon-questions).
See [NEXT.md](NEXT.md) for the detailed backlog and [STATUS.md](STATUS.md) for the implementation snapshot.

The [retrospective audit](DECISIONS.md#retrospective-audit--2026-12-26)
tracks missing comparisons for shipped features. The [paired orchestration
screens](../benchmarks/README.md#paired-orchestration) leave worker count,
retrieval and fallback defaults unchanged. The [evidence follow-ups](../benchmarks/README.md#evidence-follow-ups)
improved whole identifier recovery. The [mission view](gui/README.md#mission-view)
now covers Captain and delegated goals in GUI Phase 3. The [paced replication](../benchmarks/README.md#paced-model-replication)
leaves question and worker prompts unchanged. The [restart screen](../benchmarks/README.md#durable-daemon-questions)
supports opt-in checkpointed questions. The [two-provider replay](../benchmarks/README.md#matched-routing-budgets)
led to a [live paired pilot](../benchmarks/README.md#live-paired-routing).
The review preference missed the quality and cost gate. Keep it optional.
The [reviewer context pilot](../benchmarks/README.md#reviewer-context)
advanced requirements plus diff. The [long assignment comparison](../benchmarks/README.md#long-worktree-assignments)
raised the worktree excerpt to 2,048 characters. The [offline comparison](../benchmarks/README.md#delegated-requirements-and-conversation-layout)
supports an optional criteria list through delegation, review and context resets.
The GUI now opens chronological sessions at the latest reply. The
[mission comparison](../benchmarks/README.md#mission-visibility-and-visual-regression)
covers named blocker links, worker estimates and shared design variables.
[Keyboard navigation and resizing](../benchmarks/README.md#summary-evidence-and-desktop-controls)
passed on a 17-node graph. [Quick Switch and the execution timeline](gui/README.md#quick-switch-and-execution-timeline)
passed desktop replay. [Transcript search and the memory inspector](gui/README.md#search-transcripts-and-inspect-memory)
passed the [scoped replay](../benchmarks/README.md#desktop-transcript-search-and-memory-inspection).
The [archive and dependency comparison](../benchmarks/README.md#archive-search-and-dependency-paths)
supports opt-in indexed searches and links to upstream blockers.
The [usage dashboard and reversible note controls](../benchmarks/README.md#usage-and-memory-controls)
passed fixture checks. [Desktop automations](gui/README.md#automations) and
[atomic scheduled occurrences](../benchmarks/README.md#scheduled-occurrences-and-desktop-controls)
passed the crash, concurrent poll and approval checks. The
[worker and archive replay](../benchmarks/README.md#worker-health-notifications-and-incremental-search)
supports workspace heartbeats, start delays, in-app failure alerts and
incremental session replacement. The [live strategy pilot and reliability checks](../benchmarks/README.md#strategy-calendar-and-archive-churn)
support deterministic daily times and reclaiming unused index pages.
Keep archive limits and orchestration defaults unchanged. The
[shared review and repair pilot](../benchmarks/README.md#shared-proposals-and-two-file-repair)
found higher costs when routing independent files to parallel workers.
Keep adaptive selection offline. The [Click pilot](../benchmarks/README.md#scoped-click-repairs)
cleared the scoped worker cost threshold in aggregate with unchanged
outcomes across both orders. Conditional retry missed its gate.
The [automatic method comparison](../benchmarks/README.md#automatic-method-context)
missed the coupled equality and hashing requirement. Keep automatic
selection offline. The [diagnostic retry screen](../benchmarks/README.md#diagnostic-self-repair)
produced one full fix that did not repeat. The [targeted edit pilot](../benchmarks/README.md#paired-retry-formats)
recovered one additional issue in both orders at higher cost. Identical
file substitutions now return a no-change error. Keep automatic escalation
offline. The [Click transfer](../benchmarks/README.md#click-transfer) favored
targeted edits. Pairing solved a different issue at greater cost. The
[conditional follow-up](../benchmarks/README.md#interrupted-pilot-and-reversed-follow-up)
missed cost and repeatability criteria. Keep adaptive repair offline.
[Generated checks](../benchmarks/README.md#full-modules-and-single-tests)
stayed offline. Short tests caught only one of four partial repairs.
[Parent feedback](../benchmarks/README.md#parent-feedback-for-generated-tests)
added two calls without improving detection. Pause generated verification.
[Issue-only localization](../benchmarks/README.md#issue-only-localization)
found one exact function in four top-three lists. Known locations solved
two tasks in the short-key follow-up. Retrieved locations solved none.
[Cross-project navigation](../benchmarks/README.md#cross-project-code-navigation)
found 7/8 complete target sets with a fourth symbol slot versus 3/8
with four lexical results. Gains were confined to named targets.
[Independent replication](../benchmarks/README.md#independent-fourth-slot-replication)
tied at 4/8. Separate location hints tied at 5/8 on the same reports.
[Issue context](../benchmarks/README.md#issue-context-and-code-localization)
tied titles at 3/12 complete cases. Examples alone reached 4/12 even
at 20 slots. Keep existing retrieval. [Traceback navigation](../benchmarks/README.md#traceback-navigation)
reached 5/12 complete location sets versus 3/12 with lexical hints.
The local [trace-locations command](OPERATIONS.md#locate-python-traceback-frames)
is available. [Live repairs](../benchmarks/README.md#matched-repair-results)
improved from 2/3 to 3/3 on traced tasks, but the gain did not repeat.
Keep automatic injection disabled. [Remaining-step reminders](../benchmarks/README.md#step-budget-results)
tied baseline at 4/4 fresh fixes and recovered one selected prior failure.
[Matched helper repairs](../benchmarks/README.md#matched-helper-repairs)
passed offline controls and a scripted rate-limit stop. After two
interruptions, a separate baseline solved both port and neither label
task. [Contract diagnostics](../benchmarks/README.md#label-contract-verification)
isolated non-ASCII letters. Extra checks recovered one repair but missed
the cost gate. [Earlier feedback](../benchmarks/README.md#earlier-repair-feedback)
moved verification from step three to two but tied at 1/2. Both failed
attempts touched a correct helper. Next isolate scope errors on fresh cases.

[Desktop progress rows](MOONSHIP.md#desktop-attention) are opt-in.
[Session summary reuse](../benchmarks/README.md#sidebar-refresh-and-desktop-progress)
reduced warm refresh cost on long histories. [Next-request navigation](gui/README.md#worker-health-and-notifications)
cycles pending decisions across projects. Next measure human selection
time and cold-start cost before wider rollout.

[Checkpoint replay](../benchmarks/README.md#worker-evidence-replay)
reduced duplicate checks. A complete sequential checklist covered more.
[Live scheduling](../benchmarks/README.md#live-worker-scheduling)
removed duplicates with one peer ID. Static tied on raw answers when
an assignment violation was ignored. [Ranked assignments, single and peer](../benchmarks/README.md#ranked-selection)
all missed the correct pair on three fresh logs.
[Current-only evidence](../benchmarks/README.md#current-evidence-selection)
improved exact pairs from 0/4 to 4/4, matching deterministic ranking.
Next separate removal of void rows from superseded rows on held-out
logs and test cases where history is necessary.

[Blind notebook synthesis](../benchmarks/README.md#blind-notebook-synthesis)
retained both recent revisions and tied conflicting records. Only one
history yielded comparable reader outputs. First calibrate response
format reliability with independently scored questions, then replicate
on unseen updates, deeper history and cross-specialist corrections.
Keep the live notebook unchanged until then.

The [worker map](gui/README.md#mission-view) shows live prerequisites,
delegation and known worker estimates. Measure blocker selection time and
wide-graph readability. Reserve message edges for recorded exchanges.

The [Claude CLI usage preview](SUBSCRIPTIONS.md#read-only-usage-preview)
needs signed-in compatibility checks before any routing use.
See [Moonship, Letta and runtime decisions](MOONSHIP.md).

Measure human accuracy in tracing
superseded notes before allowing changes to those records. Separately measure
how quickly people locate errors and resume work in compact and wide desktop windows.

[Repeated-read retention](OPERATIONS.md#compact-repeated-reads) remains
opt-in pending mixed workloads, answer fidelity and cache measurements.
Calibrate summary output limits before resuming matched live checker tests.

The [long-brief pilot](../benchmarks/README.md#live-criteria-selection)
was interrupted by a provider timeout. Keep automatic selection experimental.
Next compare selection against giving the full brief to the reviewer on a
fresh set with multiple constraints and corrections in varying positions.
Require a complete run, fewer false approvals, preserved correct approvals
and bounded token and credit costs.
Only display provider waits with authoritative task-level attribution.
Keep real editor interoperability and signed-in CLI checks separate from
offline fixtures.

## How the delivery queue fits the roadmap

The [pre-subscription plan at 370d3ce](https://github.com/oguzkagnici/argo-harness/blob/370d3ce/docs/ROADMAP.md)
already contained the [nine orchestration stages](#multi-provider-orchestration-plan-2026-12-14),
[five GUI phases](gui/README.md), [benchmark queue](#benchmark-queue),
[research](#2-deep-research-track) and [engineering](#3-engineering-track-ordered)
tracks. Subscription access adds identity and usage-source checks to stages 1–4
and 8. The following nine deliveries are a separate work queue. In particular,
stage 9 remains learned routing. The numbered deliveries do not replace the stages.

| Delivery | Original track | Available now | Next acceptance check |
|---|---|---|---|
| 1 · Limits and pricing | 1–3, GUI 3 | [Reported rate headers, configured prices and recorded session costs](CONNECTIONS.md) | Reconcile late usage across children. Verify provider-specific reset windows and unknown subscription allowance. |
| 2 · Preferences | 3–4, GUI 3 | Saved project routes and optional rate-limit fallback | Compare fixed and routed BFCL across providers and test concurrent preference edits. |
| 3 · Forge status | GUI 3 | [Public PR/MR checks](OPERATIONS.md#supervise-work) with head and timestamp | Recheck changed heads, add scoped private credentials and CI evidence. For future [repository events](DSH_SUPERAGENT.md), deduplicate deliveries across restarts, give each follow-up one owner and keep related threads read-only. Recheck permissions before resuming. |
| 4 · Needs you | 5, GUI 3 | Cross-project approval inbox | Measure decision time and add other blocker types. |
| 5 · External programs | 8 | [Claude Code and Codex one-shot CLI adapters](OPERATIONS.md#external-turns) | Consenting live tests with provider-owned sign-in and allowance verification. |
| 6 · ACP | 8 | [ACP v1 client and local editor agent](ACP.md) with read-only tools | Test Argo as a local JetBrains agent, version negotiation, cancellation and reconnect. |
| 7 · Captains | 5–7 | [Named read-only sweeps](OPERATIONS.md#captain-sweeps), leases, parallel dispatch and replay | Evaluate model-planned splits and synthesis against serial work at matched spend. |
| 8 · Collaboration | GUI 4 | [Single-session viewing and comments](OPERATIONS.md#collaborate-on-a-single-session) with revocation | Identity-bound invitations and authorized handoff before allowing steering. |
| 9 · Optional VM | GUI 4 | [Private Compose service](../deploy/README.md) with local restart check | Recovery drill on a private host. |

## Provider and Captain implementation sequence

These ten increments extend orchestration stages 1–6 and GUI phases 2–3.
Stage 9 still requires a learned policy and held-out quality evaluation.

| Step | Available in the preview | Verification and next gate |
|---|---|---|
| 1 | Scripted provider transport | Replay outages, missing headers and partial streams. Add billing reconciliation fixtures. |
| 2 | Unified account inventory | Separate endpoint readiness, registration and installed CLI. Verify entitlement with consenting users. |
| 3 | On-demand model discovery | Live Evren catalog and simulated metadata. Verify tools with real inference. |
| 4 | Quota-aware admission | Fresh and stale hints, simultaneous calls and cancellation. Check shared provider windows. |
| 5 | Circuit breakers | Inject 5xx and timeout failures, allow one recovery probe. Evaluate thresholds under load. |
| 6 | Settings provider cards and catalog | Browser coverage at three widths. Test keyboard navigation and long inventories. |
| 7 | Three-level model hierarchy | Explicit project preference and reserve. Measure fallback spend. |
| 8 | Task-aware preference | [Fixed versus routed control](../benchmarks/README.md#managed-routing-control). Follow with matched BFCL tasks. |
| 9 | [Captain planning](OPERATIONS.md#generate-and-review-a-plan) | Review generated graphs, resume dependencies and withhold failed evidence. Grade synthesis against serial work. |
| 10 | Live task graph | Browser coverage of sibling updates and navigation. Evaluate larger batches and intervention time. |

## Harness and GUI delivery tracks · 2026-12-25

Retain the [nine orchestration stages](#multi-provider-orchestration-plan-2026-12-14)
and [five GUI phases](gui/README.md). The sequence below maps the new features
to those milestones. Each stage can ship opt-in while its release checks run.

| Stage | GUI phase and current delivery | Next evidence or feature |
|---|---|---|
| 1–3 · Connections, capacity, budgets | Phase 0 design and Phase 1 monitor shipped. Phase 2 records model usage and estimates prices. | Phase 3 reconciles attempt IDs across parent, child, retry and reviewer sessions. Verify duplicate replay and unknown prices before showing team totals. |
| 4 · Role routing | Phase 2 shows the model used for recorded responses. | Compare routed and fixed BFCL and reviewer accuracy across providers. |
| 5 · Durable children | Phase 2 streams goal events, restores missed updates, surfaces blocked children first and supports pause, resume and decisions. | Measure p95 lag and bytes against polling. Two clients now reconcile a dropped decision across worker crashes. Next compare time to find blocked work in a compact tree. |
| 6 · Specialists | Phase 1 protects specialist transcripts. Phase 2 keeps the same scope. | Phase 3 adds authorized specialist selection and revision-aware sharing. Test LongMemEval and cross-scope canaries. |
| 7 · Competing repairs | Phase 2 streams real chat. Competition remains CLI-only and opt-in. [Paired local grading](../benchmarks/README.md#worktree-competition) found no advantage. | The opt-in reproducer now checks HEAD and each patch. Freeze requirements before generation on fresh IDs, compare at matched spend and run official grading. |
| 8 · External adapters | One-shot CLI previews available. Reuse the live view for remote agent identity, approval and cancellation. | Replay disconnects, duplicate decisions and restarts. Require consistent state and one effect. |
| 9 · Learned routing | Phase 3 can expose route evidence. Phase 4 evaluates secure remote and desktop distribution independently. | Compare held-out GAIA, BFCL and research quality at fixed cost. Audit keyboard, touch and multi-device access. |

**Independent experiment** · [Programmatic reads](../benchmarks/README.md#programmatic-reads)
start with a local projection through the existing registry. Compare model
accuracy and tokens on varied lookup tasks before exposing a tool. See
[design references](gui/REFERENCES.md) for the NanoCode comparison.

### Phase 3 connection controls

[Local connection management](CONNECTIONS.md) adds per-project, tab-scoped
model selection, a compatible endpoint configuration form and ChatGPT
registration checks. The operator can now save project preferences, opt in to
a task preference and two fallback destinations, and inspect health and rate headers.
[Pi Roam collaboration](PROJECTS.md#pi-roam-and-collaborative-sessions) informs
the separate guest listener. [Claude Code](SUBSCRIPTIONS.md#claude-code-as-an-external-runtime)
runs externally with provider-owned billing.

### Subscription access across existing stages

The [subscription plan](SUBSCRIPTIONS.md#delivery-gates) starts with local,
explicit ChatGPT sign-in and text chat. Verify live eligibility and a completed
turn before wiring it into Stage 4 tool routing. Phase 3 shows which account and allowance a turn uses. Stage 8 evaluates Copilot SDK and Codex app-server sessions.
The [T3 Code and Oh My Pi review](SUBSCRIPTIONS.md#what-t3-code-and-oh-my-pi-contribute)
covers account affinity, usage reconciliation and safe worktree restoration.
Never switch an exhausted plan to an API key without explicit consent.

### Projects and Captains

The [local project workspace](PROJECTS.md) ships Settings and scoped chats.
Public review checks and read-only Captain sweeps are available. Its [delivery sequence](PROJECTS.md#delivery-order-and-checks)
maps the work to the existing stages and GUI phases.

### Capy orchestration experiments

These proposals come from Capy's public documentation. We have no comparative
performance measurements. Start with the first two using existing durable goals
and approval events. Track repository state only once a connector can verify it.

| Stage | Proposed Argo change | Evaluation |
|---|---|---|
| 5 · GUI Phase 3 | Keep the chat title. Show execution state, PR state and a separate [Needs you](https://docs.capy.ai/threads#needs-you) flag. Collect decisions across children and link each to its source. | Compare time to find a blocked child with Phase 2. Replay simultaneous CI waits and approvals across reconnects. Require correct routing and one effect. |
| 1–5 · GUI Phase 3 | Use [Settings → Models](https://docs.capy.ai/models-and-pricing#connections) for named subscriptions, keys and custom endpoints. Show the selected billing source, reported limits and separate machine cost. | Simulate unknown, stale and exhausted quota. Require zero unapproved account switches or paid retries. |
| 5–7 | Give a persistent [coordinator](https://docs.capy.ai/captains) a goal, proof of success, allowed models, concurrency and spending ceiling. Ask before increasing limits. Batch nearby child completions into one update. | Replay burst completions and crashes. Measure coordinator calls, cost and p95 decision delay. Require no lost results or budget overruns. |
| 7 | Compare [parallel strategies](https://docs.capy.ai/captains) for optimizing a metric, processing independent items and assembling disjoint changes. | Compare each with serial execution on matched tasks and budgets. Grade held-out success, time and merge conflicts. |
| 8 · shared sessions | Explore [crew sharing](https://docs.capy.ai/captains#share-a-captain) after per-user authorization. Separate permission to view work from permission to spend or merge. | Revoke access mid-stream. Verify child access closes and collaborators cannot use the owner's credentials through a queued action. |

### Remaining evaluation and deployment work

Open checks from earlier stages include repeated cross-model BFCL and reviewer
trials and full-history LongMemEval correction accuracy. The new GUI respects
the existing single-operator trust model. Per-user authorization is a
prerequisite for a shared multi-user deployment.

[Context ownership and recovery under faults](HARNESS_RECOVERY.md) compares
FreeHand, fx and corrected CMCA results. The [summary checker](OPERATIONS.md#check-compacted-summaries)
is opt-in. Next measure naturally generated summaries and final answers
before considering a default change.
The [Oh My Pi source review](REFERENCES.md#oh-my-pi) adds a deterministic
baseline for that pruning trial. Compare superseded reads with age-based
retention before asking a model to select evidence to drop. Keep both
experiments separate from default policy changes.

## Current product roadmap

| Horizon | Major features | Minor features and reliability | Benchmarks and release evidence |
|---|---|---|---|
| Now | Opt-in cited memory answers in the CLI. `argo memory answer` links each displayed claim to its saved notes. | Inspect a citation with `argo memory show`. Check quote presence against the excerpts shown to the model and report dropped claims. | Offline CLI and citation checks, an Evren smoke test, and the fixed-evidence LongMemEval diagnostic. |
| Now | Pause and resume daemon goals from the CLI and API. A replacement worker restores the session and completed tool results. | Single-use, goal-scoped approval grants expire after one hour. Goals with uncertain tool effects are marked interrupted. | A killed-worker regression verifies context recovery and one recorded tool effect. Queue tests cover expired grants and uncertain tool batches. |
| Now | Resume a daemon tool batch in the original session after a direct call needs approval. | Persist the exact tool arguments and apply the decision at the execution fence. | Worker-kill tests cover the approval wait and both sides of the execution fence. |
| Now | Preview workflow parameters and possible side effects, then inspect step results in JSON. | Report failed expectations, repaired selectors, and steps left after a stop. | The local browser drift benchmark checks two parameter sets, server-side ticket fields, exact submit counts, and the terminal page. |
| Now | Inspect a per-goal history of approvals, retries, and checkpoint recovery from the CLI and API. | Show why a goal is still pausing and its last checkpointed tool outcome. | Measure local restart time and checkpoint overhead, and verify tool effects and final results across repeated restarts. |
| Now | Measure evidence-backed report synthesis on fixed source packets. | Keep the rubric verdict consistent with its pass flag. | Score exact answers, complete evidence chains, citation precision, abstention, token use, and latency. |
| Now | Compare draft and reviewed reports in a six-case repair diagnostic. | Require verbatim source evidence for positive claim verdicts. | Record repairs, regressions, timeouts, token use, and review latency. |
| Now | Check joint source support before exporting reports with `write_report(require_evidence=true)`. | Surface unsupported claim IDs and validated quotes by source. | Compare review with a fresh draft on model-generated findings from the same source packet. |
| Now | Save checked Markdown reports with their quote provenance. | Link claims to quotes and source entries with the excerpt recording time. | Verify that evidence remains inspectable after the session state is cleared. |
| Now | Evaluate checked export with longer fixed dossiers. | Verify that saved reports preserve quotes and that rejected reports leave no artifact. | Grade supported, refuted, and incomplete evidence, including an uncited-correction diagnostic. |
| Now | Check relevant recorded corrections before exporting a claim. | Identify conflicting sources with a quote from the reviewed excerpt. | Compare the six-case citation-only baseline with the bounded correction scan. |
| Now | Measure correction retrieval on longer ledgers. | Separate source hits, complete passage hits, and export decisions. | A fixed 12-ledger suite compares current BM25 against an experimental identifier slot. |
| Now | Measure an exact-identifier slot in live checked export. | Check aliases and reused IDs across different jurisdictions. | Compare both selectors on four cases under the same three-excerpt budget. |
| Now | Offer identifier retrieval as an opt-in for checked export. | Explain candidate selection and check identifier scheme and effective period. | Test reused IDs within one issuer, including a false block and its follow-up. |
| Now | Measure dense retrieval, fusion, and correction-focused reranking. | Separate retrieval gains from export decisions. | Benchmark under the same three-excerpt budget and record complete passage hits. |
| Now | Offer bounded correction-focused reranking as an opt-in checked-export mode. | Report incomplete ranking and provider errors separately from evidence decisions. | Compare instruction and context, run paired Evren exports, and test capped pools on larger ledgers. |
| Now | Deduplicate repeated excerpts before reranking corrections. | Distinguish shortlist omissions from reranker misses. | A frozen six-dossier set compares full, source-diverse, exact-duplicate, and near-duplicate pools. |
| Now | Exercise multi-turn tool calling and continuation against a matched direct provider. | Scope prompt guidance to active tool schemas and include cached and reasoning tokens in run usage. | BFCL v4 trace pilot records first calls, continuations, and provider timeouts. |
| Next | Evaluate long-context policy at several transcript lengths. | Separate summary failures and provider delays from recall and token costs. | Repeat paired full-history and compaction runs in both orders. |
| Next | Evidence infrastructure: CI, paired statistics, pre-registered batches. | Benchmark registry, result schema, `bwrap`-optional suite. | Two published pairs reproduce with CIs; a seeded regression fails CI. |
| Next | Evaluate per-tool prompt fragments. | SSRF pinning, Docker sandbox, rolling quotas. | BFCL compares schema tokens and call accuracy. |
| Next | Harness-structure audit and resource signals. | Prompt/tool-description lint; remaining tokens/time shown per turn; `report_problem`. | A/B: cost down at equal accuracy on a fixed task. |
| Next | Memory depth: index injection, salience A/B, wiki+search ablation. | `MEMORY.md` header, stale-note correction, wiki size guard. | CL-Bench 1.0 and a 2/8/32-session wiki-growth run. |
| Now | Recover from an explicit provider context overflow. | Trim older tool output before summarizing, preserve the latest exchange, and retry once on a smaller prompt. | Forced overflow verifies one external effect and its retained receipt. |
| Now | Opt-in item-aware retention for file matches and web search results. | Preserve complete entries and report exact omissions within the configured cap. | Compare complete entries, grounded answers, abstention, and token usage against head/tail on fixed fixtures. |
| Now | Show context allocation in the chat REPL. | `/context` estimates system messages, tool schemas, conversation, and tool results. | Verify section totals against a known transcript. |
| Next | Compaction precompute and epistemic stance. | 60k lead, 30k cache margin, unverified section. | Lower latency and preserve unverified hypotheses. |
| Next | Unified prompt/tool assembly and LSP seam. | `PromptAssembly { sections, tools }`; four LSP operations. | Tool filtering is one rewrite; LSP beats grep on ambiguous symbols. |

### Benchmark queue

- **Memory answers.** Compare cited and plain answers on a larger fixed LongMemEval sample. Grade
  answer correctness, abstention, and whether each quoted passage actually supports its claim.
  Keep reranker latency visible so a gain in evidence recall does not stand in for answer accuracy.
- **Tool calling.** Expand the BFCL v4 subset to include multi-turn tasks. Record correct calls,
  correct continuations, and timeouts separately from overall completion.
- **Long context.** Repeat both policy orders at several transcript lengths. Measure recall, tokens,
  wall time, and summary failures before changing compaction defaults.
- **Coding.** Freeze a broader SWE-bench-Lite sample and budgets before running. Compare baseline and
  review on the same tasks and use gold patches to validate suspected environment failures.
- **Computer use.** Move from local shaped tasks to a small fixed set of WebArena and OSWorld tasks.
  Grade terminal state, recovery, and approval behavior.
- **Safety.** Run the full published AgentDojo suite with a strong and a weak target model, and report
  utility cost alongside per-family ASR. The local subset is at ceiling; the external suite is the
  remaining evidence.
- **Retrieval.** Finish full-corpus rerank on SciFact and NFCorpus, then add a small MTEB retrieval or
  BRIGHT subset. Keep the rerank-base ablation paired so depth recall is separable from ordering.
- **End-to-end.** Add τ-bench for tool-agent-user turns and a fixed GAIA subset. These cover
  interaction and multi-step tool use that BFCL and SWE-bench do not.
- **Always-on.** There is no external benchmark, so define SLOs: trigger→goal latency, exactly-once
  execution, recovery time, and cost per goal; track them in the chaos run.
- **Memory depth.** Run CL-Bench 1.0 and a 2/8/32-session wiki-growth arm; compare full-note injection with
  a `MEMORY.md` index; measure wiki-only vs search-only vs both and cap wiki/corpus size.
- **Harness structure.** Plant five anti-patterns in a fixed task, run a prompt/tool-description audit, and
  compare cost and accuracy before/after; show remaining tokens/time per turn.
- **Retention and overflow.** Compare the current head/tail truncation with item-aware retention and a
  prune-before-summarize recovery; force a context-window error and verify one retry with no duplicate effects.
- **Compaction precompute and context usage.** Compare inline compaction with a 60k-lead background summary;
  check `/context` attribution against a hand-counted transcript.

## Evidence-first plan (2026-12-08)

The next cycle is specified in [NEXT.md](NEXT.md#next-cycle-revised-2026-12-08-evidence-first) and supersedes
the 2026-12-02 next-cycle list where the two overlap. The order is:

1. CI, paired statistics, and pre-registration (E0–E3).
2. Security follow-ups: connect-time SSRF pinning, Docker sandbox, rolling quotas.
3. Daemon approval resumption shipped with worker-kill and external-effect tests.
4. SWE-bench-Lite 20–30 IDs x 2 seeds, BFCL multi-turn, repeated context pairs.
5. AgentDojo full suite, LongMemEval full split, full-corpus rerank.
6. Harness audit + resource signals; `MEMORY.md` index injection; retention/overflow; compaction precompute +
   `/context`; CL-Bench 1.0 and wiki growth.
7. Breadth only after 1–6: per-tool prompt fragments, LSP, hooks, MCP server, multi-tenant.

Defaults change only at E3: >=2 seeds or paired runs with confidence intervals. Single-run results stay
opt-in and are labeled as pilots.

## 1. Where Argo stands

Working and tested: ReAct/CodeAct agent loop, tool registry with approvals/allowlists/parallelism, context
microcompaction/compaction/reset, hybrid retrieval + reranking, layered memory with generational dreaming,
documents (DOCX/PPTX/XLSX/PDF), browser/computer use, workflow extraction and replay, subagents, review_work,
OpenAI-compatible server (chat + native SSE), always-on daemon, and both `/chat/completions` and `/responses`
wire APIs.

Measured: HumanEval 20/20; SciFact RRF+rerank nDCG@10 0.916; memory loop stale 1.00→0.00 / corrected 0.00→1.00;
workflow replay 5/5; local repair loop 5/5; review overhead +35% tokens / 3.2× wall on easy fixes.

## 2. Deep research track

Benchmark landscape, metrics and cost-aware evaluation plan: [`DEEP_RESEARCH.md`](DEEP_RESEARCH.md).

Deep research is a different workload from coding: open-ended planning, many searches, source triage, evidence
management, citation accuracy, and long-form synthesis under a budget.

### 2.1 Capabilities to build

1. **Research planner.** Decompose a question into sub-questions, set a source/time budget, and decide when to
   stop. Re-plan after each evidence round; keep the plan in the session state.
2. **Source acquisition.** Provider chain (Tavily/Exa/Brave/SearXNG, then keyless fallbacks), arXiv/Wikipedia,
   direct fetch, and a Playwright fallback for JS-heavy pages. Cache pages with timestamps and content hashes.
3. **Evidence ledger.** Store claim → supporting quote → source URL/timestamp/span outside the context window.
   Retrieve evidence per report section instead of keeping all pages in context.
4. **Citation verification.** Before finalizing, re-check that every cited claim is supported by the stored
   snapshot; flag unsupported or stale claims. This mirrors ALCE-style citation evaluation.
5. **Synthesis.** Section-by-section writing with a stable outline, then a compression/edit pass. Use
   `review_work` with citation criteria for high-stakes reports.
6. **Budget and safety controls.** Per-task search/token/time caps, deduplication of sources, prompt-injection
   defenses for fetched content, and explicit "unknown/insufficient evidence" outcomes.

### 2.2 Benchmarks and metrics

| Benchmark | What it measures | Intended use |
|---|---|---|
| **DeepResearch Bench** (Du et al., 2025) | PhD-level research reports across domains; RACE + FACT rubric | Final report quality, citation/factuality |
| **BrowseComp** (OpenAI, 2025) | Hard-to-find factual answers requiring browsing | Search persistence and query formulation |
| **GAIA** (Mialon et al., 2023) | Multi-step real-world tool use with exact answers | Tool orchestration end-to-end |
| **ALCE** (Gao et al., 2023) | Citation precision/recall and answer correctness | Citation verification subsystem |
| **AssistantBench / WebWalkerQA** | Web navigation and multi-hop retrieval | Browser/search robustness |

Metrics: task success, citation precision/recall, unsupported-claim rate, source diversity, tokens, wall time,
and cost per completed report. LLM judges should be paired with URL-snapshot checks and human spot-checks.

### 2.3 Milestones

- **R1:** evidence ledger + citation verifier + a 10-task internal research set with cached pages.
- **R2:** research workflow (plan → search → read → ledger → draft → verify) with a hard budget.
- **R3:** ALCE-style citation metrics and a GAIA/BrowseComp-style exact-answer subset.
- **R4:** DeepResearch Bench subset with dual-judge rubric and human review; report cost/latency.

Risks: search-provider rate limits on cloud IPs, web drift between runs, judge unreliability, and source-access
restrictions. Cache snapshots and record retrieval timestamps to make runs reproducible.

## 3. Engineering track (ordered)

| Order | Item | Why | Proof |
|---|---|---|---|
| 1 | **Responses API adapter** | Provider compatibility | Done: offline tests + live chat/responses parity |
| 2 | **Prompt-injection / tool-safety suite** | Argo ingests untrusted web/file content | AgentDojo-style attack success rate before/after |
| 3 | ~~**Long-horizon context benchmark**~~ — done: `benchmarks/context_bench.py` | Result: autocompact+ledger 7.5k tok / 12-12 facts vs full 29.6k / 12-12; reset 1.2k / 1-12; ledger ablation 5-12 → 12-12 | Next: live 40–60-step run with images and large diffs |
| 4 | ~~**MCP client**~~ — done: `argo/tools/mcp.py` | 3 unit tests + live call; `argo doctor` reports servers/tools | Next: MCP resources/prompts, HTTP transport, per-tool approval policy |
| 5 | **Official SWE-bench-Lite subset** | Real-repo credibility | 10–20 containerized instances |
| 6 | ~~**Worktree isolation for subagents**~~ — done: `argo/core/worktree.py` | 5 tests (isolation, non-git, agent spawn, diff review, committed-diff review) + live run: branch `argo/...` created, parent tree clean | ~~auto-review of `changed_files` before merge~~ → done via `review_changes=true` (PASS/FAIL gate) |
| 7 | ~~**Plan mode + batch approval**~~ — done: `--plan`, `propose_plan` | 3 tests + live run (7 iter / 45.9k tok, no write before approval) | Next: persist approved plan across sessions |
| 8 | ~~**Background tasks**~~ — done: `start_background`/`check_background` | 2 tests + live runs; wait-based check cut 10 iter/71,428 tok → **3/19,284** | Next: observability (per-tool latency/token, session replay) |
| 9a | ~~**Memory ablations**~~ — done: `--arms` on `benchmarks/memory_loop.py` | no-dream 1.00→0.00 correct; wiki pages cut stale mentions 0.67→0.50; two generations = no gain at 2.2× cost | Next: multi-generation policy test at scale |
| 9b | ~~**Retrieval ablations**~~ — done: `--ablate` on `benchmarks/retrieval.py` | rerank-20 knee; k=10 and dense-heavy +2 nDCG on SciFact; knobs added to config | Next: NFCorpus replication before changing defaults |
| 9c | ~~**Document QA**~~ — done: `benchmarks/document_qa.py` | tool 9/10 at 6,748 tok / 2.9 iter (1 stall); bash 10/10 at 8,351 / 3.8 | Next: chart-heavy and scanned PDFs |
| 9d | ~~**Adaptive review policy**~~ — done: `--review adaptive`, risk scoring | 6 tests; live doc run auto-reviewed (27.8k tok) and found defects | Next: measure cost/quality on the repair suite |
| 9 | **Deep research implementation** — R1+R2 done (`argo/research/`), R3 report citations + exact-answer subset done | false-support 1.000 → 0.000, report citation P/R 1.000, exact answers 6/6 @ 69k tok | Next: R4 multi-section pipeline, full GAIA/BrowseComp, adaptive search |

## 4. Non-goals (for now)

- Rewriting the harness in TypeScript/Bun or coupling tools to a terminal UI.
- Copying leaked proprietary source; only architectural patterns are used.
- Distributed multi-host workers before single-host durability and observability are proven.
- Adding more tools before injection safety and long-context behavior are measured.

## Multi-provider orchestration plan (2026-12-14)

Start with explicit routing. Keep a fixed single-model baseline for each comparison,
record model and provider identities, and report incomplete trials, verified outcomes,
provider tokens, elapsed time and priced cost when known. Compare like workloads
under the same overall budget. Use paired seeds before changing defaults.

| Stage | Feature | Benchmark and release criterion |
|---|---|---|
| 1 | Named OpenAI-compatible connections with separate credentials and wire formats | Offline transport matrix across Chat Completions and Responses, streaming and buffered. Require correct endpoint, credential, model and tool-call identity for every request. |
| 2 | Independent concurrency limits and shared capacity groups | Overlap synthetic traffic with one saturated connection. Require progress on the independent connection and zero cap violations, including after cancellation. |
| 3 | Rolling request/token budgets, cooldowns and explicit fallback destinations | Inject 429s, partial streams and timeouts with a fake clock. Require bounded retries, no repeated external effects, no replay after partial output and no quota overshoot across workers. |
| 4 | Role-specific model preferences and capability filters | Replay BFCL multi-turn and reviewer fixtures against fixed and routed models. Require preserved tool correctness and review accuracy plus lower cost or latency. |
| 5 | Durable task dependencies and result delivery | Extend daemon chaos with parent and child restarts. Require one delivered result and one external effect per completed job. |
| 6 | Persistent specialists with private and shared memory | LongMemEval plus isolated-agent canaries. Require zero unauthorized recall and preserved correction accuracy. |
| 7 | Competing worktree solutions and independent verification | Matched SWE-bench Lite IDs and seeds. Require higher verified resolution at a fixed total budget including reviewers. |
| 8 | External agent adapters and session monitoring | Replay approval, cancellation, disconnect and resume traces. Require faithful status and permission handling across clients. |
| 9 | Learned model selection | Compare held-out GAIA, BFCL and research tasks with fixed and rule-based routing. Require an improved quality/cost tradeoff across seeds. |

Stages 1–3 have offline coverage. Stage 4 is available for explicit opt-in.
The [same-model replay](../benchmarks/README.md#provider-scheduling-and-role-replay)
has incomplete trials. Repeat against distinct models under matched budgets
before recommending a hierarchy. Stage 5 passed the [dependency restart benchmark](../benchmarks/README.md#durable-child-goals)
with one bounded batch per parent. Stage 6 supports operator-selected specialists and versioned group notes.
[Oracle retrieval and isolation checks](../benchmarks/README.md#specialist-memory)
passed. Full-history answer quality and automatic correction need separate trials.

Stage 7 is available for scoped edits. The [competition benchmark](../benchmarks/README.md#worktree-competition)
does not yet establish a resolution-rate advantage. Phase 2 supports local
supervision. Two browser clients now reconcile a lost approval response with a worker killed
before or after a durable test effect. The next reliability check is a full
server restart during review with a stale browser reconnecting.

Design references include [Amp connections](https://ampcode.com/docs/customize/model-routing),
[LiteLLM routing](https://docs.litellm.ai/docs/routing), [RouteLLM](https://arxiv.org/abs/2406.18665)
and [FrugalGPT](https://arxiv.org/abs/2305.05176). [Herdr](https://herdr.dev/),
[Rex](https://www.superlogical.com/rex), [Paseo](https://paseo.sh/) and [Orca](https://orca.dev/)
inform session control and delegation. [Turnstone](https://myturnstone.ai/facts) informs specialist memory.

## Hosting brainstorm

The primary goal remains a local, noncommercial, provider-independent harness.
If operating costs ever become relevant, explore optional paid cloud sessions,
cost recovery for dedicated workers, or a free model backed by a local runtime
or a sponsor with explicit redistribution rights. Preserve a fully local path.
These ideas have no delivery date, payment integration or infrastructure
commitment. Before any hosted experiment, review isolation, resource limits,
privacy, retention, abuse prevention and provider terms. Personal subscription
credentials must never fund a shared pool.

## Supervisor continuity

Keep one logical conversation across model context resets. The read-only
`search_history` tool can [retrieve cited prior evidence](OPERATIONS.md#supervisor-continuity).
Next compare summary-only, evidence lookup and a read-only historical
question-answering agent at matched spend. Score identifiers, corrections,
abstention when evidence is absent, and leakage into unrelated sessions.
Consider a live supervisor only if it improves verified answers beyond
the recorded evidence. Use model-specific context thresholds.
