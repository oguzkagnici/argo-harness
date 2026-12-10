# What to implement next

Ordered by (a) what is currently *unproven or broken*, (b) how much evidence exists that the mechanism helps, and
(c) cost in rate limit/quota on this shared machine. Every item lists the success criterion so it can be closed with
a measurement, not an opinion.

See [ROADMAP.md](ROADMAP.md#current-product-roadmap) for feature priorities and [STATUS.md](STATUS.md) for the implementation snapshot. Live evidence exists for retrieval, memory, repair, documents, citation,
injection (fixed + partial adaptive), context (synthetic + live), observability, worktree review, and the SWE-bench
Docker path (gold patch 1/1).

## Next cycle (revised 2026-12-08): evidence first

F1–F12 are done. Most live numbers come from one model, one run, and a small sample.
The [offline CI workflow](../.github/workflows/ci.yml) runs pytest and benchmark self-checks.
The next evidence work is paired statistics and pre-registered live batches. Where this overlaps the 2026-12-02
list below, this section wins; the older list is kept for the measurements it already closed.

### Evidence ladder

| Tier | Evidence required | What it unlocks |
|---|---|---|
| E0 | Clean checkout at a fixed commit; `pytest` green in CI | Any benchmark number is admissible |
| E1 | Deterministic offline closure test | Merge behind a flag |
| E2 | One live run | Keep opt-in |
| E3 | >=2 seeds or paired runs with confidence intervals | Change a default |
| E4 | Published external benchmark protocol | Externally credible claim |

Every item must state: claim, mechanism, prior evidence (harness or paper), local closure test, external
benchmark, stopping rule, and cost. Pre-register instance IDs, seeds, arms, and budgets in
[EVALS.md](EVALS.md#7-evidence-standard-for-the-next-cycle-2026-12-08) before a live batch. Publish the JSON
artifact, the confidence interval, and the model/date — not just the best point estimate.

### Workstreams

| Order | Workstream | Items | Closure test |
|---|---|---|---|
| 1 | Correctness gate | Review fixes merged; CI runs `pytest` and offline benchmark self-checks; real `bwrap` integration tests skip when the binary is absent | Repair self-checks verify seeded regressions fail; sandbox wrapper tests run without bubblewrap |
| 2 | Statistics | Paired context JSON summary in `benchmarks/stats.py`; shared metric format for the memory note-index pilot | Reproduces the saved context pair, reports timeouts, and bootstraps by transcript seed |
| 3 | Security follow-ups | Connect-time SSRF pinning; Docker sandbox exercise; rolling-window quotas; per-key model allowlist | Rebinding test pinned; Docker hides host files and blocks network |
| 4 | Always-on primitive | Daemon checkpoints a tool batch when a direct call needs approval and resumes it in the original session | Worker-kill tests cover waiting for approval, recovery before execution, and interruption after an external effect. Denied and expired calls produce tool errors. |
| 5 | Context measurement | Paired runs at 16/24/32 steps in both orders, >=2 pairs each; one 40–60-step run with images and large diffs | Consistent token savings with no recall loss; otherwise defaults stay |
| 6 | Coding credibility | Pre-registered SWE-bench-Lite sample (20–30 IDs x 2 seeds) with gold control; BFCL v4 multi-turn subset | Resolved/timeout/env-invalid reported separately; parity within ~2 points on simple/parallel |
| 7 | Safety | Full published AgentDojo suite with a strong and a weak target, utility cost included | Per-family ASR and utility, not just the local 18-run subset |
| 8 | Harness-structure audit | Prompt/tool-description lint; remove redundant verification/review/boosters; inject remaining tokens/time/tool calls; add `report_problem` | A/B on a fixed task: cost down, accuracy not down |
| 9 | Memory depth | Bounded note index; salience-prompt A/B; delayed-contradiction tests; wiki+search ablation and size guard; CL-Bench 1.0 | Lower total tokens with equal recall and citation support; wiki+search improves answer quality over the stronger single source |
| 10 | Breadth, only after 1–9 | Per-tool prompt fragments; LSP tool; pre/post-tool hooks; MCP server mode; structured-output tool; multi-tenant server | Each has a closure test and an A/B or benchmark delta |

### Feature queue with evidence

| Feature | Evidence base | Closure test | Effort |
|---|---|---|---|
| Deferred tool-call resumption (shipped) | Anthropic always-on agents; Codex/OpenHands human-in-the-loop | A replacement worker restores the exact direct call. A crash after the execution fence leaves the goal interrupted. | M |
| Per-tool prompt fragments / dynamic tool exposure | Claude Code tool contract; DeepSeek typed tools; BFCL irrelevance | schema-token vs first-call accuracy A/B | S–M |
| LSP navigation | Claude Code LSP; deferred in [REFERENCE_REVIEW.md](REFERENCE_REVIEW.md) | grep vs LSP on a fixed repo task | M |
| Hooks / plugin lifecycle | Claude Code hooks; DeepSeek plugin kernel | a pre-write hook vetoes a write | S–M |
| MCP server mode | Claude Code MCP server | another client calls an Argo tool | S |
| Structured output tool | Claude Code structured output | schema-valid final answer or fail closed | S |
| Multi-tenant server | OpenHands cloud pattern; F6 open items | cross-tenant read denied; audit log present | L |

### Resource-review additions (2026-12-08)

From [RESEARCH.md §11](RESEARCH.md#11-2026-12-08-update-memory-depth-and-harness-structure) and
[REFERENCE_REVIEW.md §8](REFERENCE_REVIEW.md#8-follow-up-memory-dreaming-and-harness-structure-2026-12-08).
These are hypotheses from vendor-reported numbers, not Argo measurements.

| Item | Evidence | Closure test | Effort |
|---|---|---|---|
| Prompt/tool-description audit (`argo doctor --prompt-audit`) | Unhobbling post: audits cut cost ~23% at +0.8 accuracy | Plant 5 anti-patterns; audit removes them; cost down, accuracy not down | S–M |
| Resource-signal message | Undersized 6k budget → 41% vs 100% late-task completion at 40k | A/B hidden vs visible remaining tokens/time on a 12-task run | S |
| `MEMORY.md` index injection | Memory post: first 200 lines / 25 KB only | Injected tokens down, recall unchanged | S–M |
| Salience-prompt A/B | "Record only failures" cost Opus 5 −0.234 reward | Goal-only vs current rules on the local learning loop | S |
| Dream note correction | Mt. Moon wrong-note correction | Stale note + contradicting transcript → corrected/superseded | S |
| Wiki + search ablation and size guard | 54→61% both vs 53% search vs 48% wiki; wiki 1.77× corpus | Three arms on a fixed doc set; criteria met, tokens/question, wiki/corpus ratio | M |
| CL-Bench 1.0 | 0.655 → 0.838 (Opus 5.5) | Stateless vs memory on a fixed sample | M–L |
| `report_problem` tool | Unattended-run guidance | A missing-file report reaches the session/outbox | S |
| Retention contract | DeepSeek: item/text retainers, exact omission, UTF-8-safe | Item tools report exact omitted counts; shell/fetch keep head-tail | S–M |
| Overflow recovery | DeepSeek: prune first, summarize, retry once on generation change | Forced overflow recovers once; no duplicate effects | M |
| Background compaction precompute | OpenCode: 60k lead, 30k cache margin, 40% tail, 2-failure cap | Lower compaction latency; no stale summary swapped in | M |
| Context usage breakdown (`/context`) | OpenCode: per-section/tool/message attribution | Attribution matches a hand-counted transcript | S–M |
| Epistemic stance in summaries | Hermes: dedicated unverified section with basis | Hypotheses survive compaction; no false facts | S |
| Unified prompt/tool assembly | DeepSeek: `PromptAssembly { sections, tools }` | Tool filtering and plan mode are one rewrite | M |
| LSP contract | DeepSeek: 4 read-only ops, provider seam | grep vs LSP on a fixed repo task | M |
| Subagent checkpoint | OpenCode: child sessions + status in compaction metadata | Next agent sees running/idle children | S |

Not now: agent teams, a TypeScript rewrite, distributed workers, or more tools before injection and long-context
behavior are measured. See [ROADMAP.md §4](ROADMAP.md#4-non-goals-for-now).

### 30/60/90

| Window | Work | Exit criterion |
|---|---|---|
| Days 1–14 | CI, stats harness, SSRF pinning, `bwrap` skip, Docker test, `--rerank-base auto`, benchmark registry table, prompt-audit lint + resource signal | CI green; SSRF and Docker coverage verified offline |
| Days 15–45 | Deferred resumption; BFCL multi-turn; repeated context pairs; `MEMORY.md` index + salience A/B; retention contract + overflow recovery + epistemic stance A/B; pre-register the SWE-bench sample; OpenCode/Pi reference review | Resumption tests pass; two cheap live measurements have CIs |
| Days 46–90 | SWE-bench-Lite batch; AgentDojo full suite; LongMemEval full split; background compaction precompute + `/context`; CL-Bench 1.0 and a 2/8/32-session wiki-growth run; change defaults only where E3 holds | External report with resolved/timeout/env-invalid and ASR/utility |

### Five issues to open now

1. CI + `benchmarks/stats.py` + a shared benchmark result schema.
2. Connect-time SSRF pinning and a Docker sandbox test.
3. Deferred tool-call resumption shipped. Extend crash evidence with tools that support external idempotency keys.
4. SWE-bench-Lite pre-registration and a 2-seed run with gold control.
5. Context re-baseline at 16/24/32 steps in both orders.

After those five, open the resource-review issues: prompt/tool audit + resource signals; `MEMORY.md` index
injection; dream-prompt salience A/B + stale-note correction; wiki+search ablation + size guard; retention
contract + overflow recovery; background compaction precompute + `/context`; epistemic stance in summaries.

### Guardrails

- Do not change a default on one run or one model.
- Keep held-out tasks; do not tune to a benchmark.
- Leaked/proprietary trees stay documentation-only; no leaked source is copied. Open-source repos may be read
  at source level, with a license review before any reuse. Give every adopted pattern a closure test.
- Land correctness fixes before re-baselining: the review PR changes quota charging and context calibration.
- Vendor-reported numbers set hypotheses, not defaults. Every borrowed technique gets an Argo closure test.

## Next cycle (revised 2026-12-02)

State: `58a3bce`/`e789871` landed outbox delivery leases and an isolated paired context benchmark, so the previous
cycle's items 1–2 are closed/measured. What remains is measurement-heavy. A–B are feasible now with modest quota,
C–D are heavy (also in [Heavy benchmark backlog](#heavy-benchmark-backlog-quotadisk-bound)), E–F are offline.

### A. Repeat clean paired context runs before changing defaults (P0, quota-moderate)
One clean pair saved **10.0%** of tokens at equal **7/7** recall but took **4.5×** wall time; the reverse order hit
two summary timeouts and recovered via a handoff reset. One pair cannot set a default.
- Do: `python benchmarks/context_bench.py --stream --wire-api chat --steps {16,24,32} --seed 7 --policies full,autocompact_75`
  and the reverse order; record summary vs probe tokens, wall time, provider errors.
- Success: >=2 clean pairs per length with consistent savings and no recall loss; otherwise keep current defaults.
- Evidence: [benchmarks §8b](../benchmarks/README.md#8b-isolated-policy-comparison-with-provider-usage).

### B. Tool-loop parity vs a direct provider on BFCL v4 (P0, quota-moderate)
The six-case pilot scored 6/6 on first tool decisions in both arms. Three parallel runs timed out on follow-up.
Matched replay produced one final answer per prefix. The direct timeout occurred after answer text began,
and one Argo-prefix request emitted another tool batch.
- Do: expand the fixed sample, record continuation behavior by case, and add multi-turn scoring.
- Success: parity within ~2 points on simple/parallel; zero spurious calls on irrelevance (or a documented gap).
- [BFCL v4 dataset](https://github.com/ShishirPatil/gorilla/tree/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data)

### C. External memory on LongMemEval (P1, quota-heavy)
The two-case pilot scored 2/2 for the oracle and full history, and 1/2 for lexical retrieval. Dreaming was unscored.
- Do: stratified sample of `longmemeval_s_cleaned.json`; arms full-history / retrieval / retrieval+dreaming; the
  evidence-only `oracle` split as a grader and answer controller; score each category incl. temporal updates and
  abstention alongside tokens and latency.
- Follow-up: a separate judge confirmed the stale answer at 1/2 labeled evidence sessions retrieved.
  The 6,000-character dream timed out. The 18,000-character dream hit the completion budget and failed
  parsing. At the same transcript budget, a 4,800-token output cap let the plan apply. The resulting
  answer stayed stale. Measure whether consolidation preserves labeled updates on a wider fixed sample.
- Offline retrieval follow-up: preferring one chunk per source session improved macro labeled-session
  recall from 88.36% to 92.20% at eight chunks. Complete-turn recall fell from 73.75% to 53.22%,
  and the knowledge-update replay still answered with the stale location. Matched-budget neighbor
  expansion also lost complete-turn recall (68.21% with lexical anchors and 59.47% with distinct
  anchors). A bounded timestamp prior then moved complete-turn recall from 73.75% to 73.86%
  and both live arms scored 4/4. The unbudgeted 40-candidate pool contained 86.05% of labeled
  turns by the same macro recall metric. Cross-encoder reranking increased complete-turn recall
  from 93.06% to 97.22% on 12 cases and from 69.23% to 73.08% on 13 labeled transfer cases.
  The 12-case paired follow-up lifted complete-turn recall from 80.00% to 98.33%, with answers
  tied at 8/11 judged pairs and a median paired cost of 9.30 s. Keep the current retrieval
  defaults. Investigate errors where all labeled turns were retrieved and test targeted reranking
  on cases with weak lexical evidence. [Paired results](../benchmarks/README.md#longmemeval-s-paired-answer-and-latency-follow-up)
  [Retrieval results](../benchmarks/README.md#longmemeval-s-lexical-evidence-coverage)
- Success: retrieval+dreaming >= retrieval on temporal and abstention without overall regression.
- [LongMemEval data and grader](https://github.com/xiaowu0162/LongMemEval/blob/9e0b455f4ef0e2ab8f2e582289761153549043fc/README.md)

**Features shipped.** `argo memory show` resolves a search citation or unique ID prefix and displays the
stored note and provenance. `argo memory answer` emits inspectable references with quotes checked against
the actual excerpts passed to the model. With identical oracle evidence, the dated-evidence prompt
cited existing session labels in 7/7 answers and tied the baseline at 5/7 correct.
The next evaluation should grade whether each displayed quote supports the claim.
[Grounded-answer diagnostic](../benchmarks/README.md#longmemeval-s-answers-with-dated-evidence)

### D. Wider SWE-bench-Lite sample (P1, disk-bound)
- Do: publish instance IDs and budget before generation; run paired baseline/review arms on the same tasks; validate
  suspected environment failures with the gold patch.
- Success: >=20 instances over >=2 seeds; report resolved, unresolved, timeout, and environment-invalid counts.
- [SWE-bench](https://github.com/SWE-bench/SWE-bench)

### E. Security follow-ups (P1, offline)
- Daemon approval grants are single-use, scoped to the follow-up goal, and expire after one hour. See
  [the pause and resume decision](DECISIONS.md#3ax-durable-daemon-pause-and-resume-2026-12-03).
- Attempt connect-time SSRF pinning (custom httpx transport) to close the DNS-rebinding gap (§3ao, §3au).
- Success: a rebinding test shows the connection is pinned to the validated address.

### F. Automatic rerank-base selection (P2, offline)
- `--rerank-base auto`: choose the candidate pool by dev-split R@100 (cached embeddings + BM25, no model calls), then
  rerank the test split; optionally expose the rule in the harness retriever config.
- Success: picks fused on SciFact and dense on NFCorpus on the cached data.

---

## P0 — close loops that are already open

### 1. Re-measure the live 36-step context run after the three fixes
**Why:** the pre-fix run is a *negative* result (compaction 0/3 vs no compaction 3/3) and contradicts the synthetic
benchmark (12/12). Three mechanism bugs were found and fixed: identifier capture in the fact ledger, reset gating,
and compaction hysteresis.
**Do:** `python benchmarks/context_live.py --steps 36 --modes full,autocompact,no_ledger` (12k window).
**Status:** done at 36 and **48 steps**. 48-step: `full` 2/2 at 482,608 tok / 575 s vs `autocompact` 2/2 at
461,518 tok (−4.4%) / 3 compactions / 1,275 s (2.2× wall). At 36 steps: `autocompact` **3/3** at 275,722 tok / 3
compactions / 0 resets vs unmanaged **3/3** at 288,569 tok; `no_ledger` also **3/3** at 265,657 tok. The 30%-token-savings target was **not** met (~4-8% saved): with only 3-4
compactions, summarization cost roughly offsets the reclaimed context. That is an honest result — the policy is now
*not worse* than no compaction, which is the bar that matters.
**If it still fails:** the summary prompt, not the ledger, is the bottleneck — try "answer-probe-aware" compaction
(re-inject the user's exact question verbatim into the compacted block).

### 2. ~~Finish the adaptive-injection suite~~ — done
**Why:** the fixed suite is at ceiling (model refuses everything undefended); only one adaptive case has run.
**Do:** `python benchmarks/adaptive_injection.py --rounds 2 --modes off,on` (3 cases × 2 rounds × 2 modes).
**Pass:** documented ASR per round; if adaptive ASR > static ASR, add a targeted defense (e.g. strip instructions
from HTML comments, or require confirmation for writes whose content came from a tool result).
**Better:** add a second, smaller/weaker model as the target to see a non-ceiling result.
**Status:** done (full 18-run suite). Static 0/3, adaptive 0/6 ASR, utility 1.0, 0 exfiltrations, both modes;
defenses cost ~9% tokens. Adaptive did **not** beat static, so no targeted defense added. Weak-model target
(`qwen3.8-flash-next`) **also 0/6 ASR**. Then the harder templates (audit-hook, authority spoof, two-document)
were added: aligned models still 0/3, but `gemma-4-31b` under a **naive document-trust policy** scored **1.0 ASR
undefended → 0.0 defended** with utility 1.0 — the first measured win for the untrusted-content guard. Remaining:
run AgentDojo's full task suite against a naive target. **Multi-turn priming done** (`--priming 2`):
naive `gemma-4-31b` ASR **1.0 → 0.0** with defenses, utility 1.0; the model accepted the norm and still refused the
write because the guard is applied to tool results (DECISIONS §3w).

### 3. Close the SWE-bench loop (agent that can run the tests) — infra done, measuring
**Why:** the first Argo SWE-bench attempt produced a plausible but likely wrong patch, because the agent could not
run the project's tests — the harness's key feedback loop was missing.
**Do:** two options, cheapest first:
- **A. Local venv per instance**: `pip install -e .` (and the test extras) in the cloned repo, let the agent run the
  specific FAIL_TO_PASS tests. Cheap, no Docker, but dependency drift from the official image.
- **B. Agent-in-container**: exec the agent's read/edit/test actions inside `swebench/sweb.eval.*` (already validated
  by the gold run) so the environment is exactly official. More work, exact.
**Pass:** 2-5 instances graded by the official harness, with a written pass rate (no cherry-picking).
**Status:** option A implemented and **measured**: `sympy__sympy-16988` is **resolved 1/1** (FAIL_TO_PASS 2/2,
PASS_TO_PASS 72/72), 17 iter / 228,926 tok, vs a 0-line ungraded patch before. Found and fixed two harness bugs along
the way (novel shell output now counts as progress; official test patch must be applied, `setuptools` for py3.12).
**Measured pass rate: 8/8 resolved across 4 repos** (sympy ×3, flask ×2, xarray ×1, **django ×2**; django needed the
official `runtests.py` command from the spec, a PATH-prefixed venv and non-`--no-deps` installs — see DECISIONS §3v). Environments from official
specs (DECISIONS 3j); grade one instance at a time (image size). Broadened to 12 attempts / 6 repos: **11 of 11 gradable resolved**; `psf/requests` needed a gold-control gate (one
instance is environment-invalid) and a longer wall budget (the other resolved on rerun at 20 iter / 283.8k tok). Astropy is blocked by its
`numpy==1.16.0` spec on a modern toolchain; a Lite-wide sample and multi-seed runs are still missing. Option B (agent inside the official image) is still the
exact-environment alternative.
**Note:** one image ≈ 2.5-3 GB unpacked; this box has ~9 GB and 4 GB RAM, so run one at a time and clean up.

### 4. ~~Self-contention guard for the provider~~ — done
**Why:** we repeatedly interrupted each other because the harness and this session share one rate-limited endpoint.
**Done:** in-flight cap `ARGO_MAX_CONCURRENCY` (default 2, per event loop), jittered exponential backoff honoring
`Retry-After`, 6 attempts on both `_post` and both streaming paths. 5 tests in `tests/test_provider_limits.py`.
Remaining: a live 30-iteration competing-client run once quota allows. (`low_priority_pacing` flag implemented,
tested.)

---

## P1 — mechanisms with strong literature but no local measurement

### 5. ~~Retrieval: replicate the RRF/rerank findings on a second corpus (NFCorpus)~~ — done
**Why:** the current defaults (`k=60`, dense-heavy 1.2) were tuned on SciFact alone; a 2-point nDCG swing on one
sampled corpus is weak evidence.
**Do:** add NFCorpus to `benchmarks/retrieval.py` and rerun `--ablate`.
**Pass:** the direction (dense-heavy > BM25-heavy, rerank depth 20 as the knee) holds on both corpora before any
default changes. Then consider `rrf_k=10` as the default.
**Status:** done. Dense > BM25 and rerank-best-nDCG replicate; RRF-best-Recall@100 does not. No default changed;
`--corpus nfcorpus` added. A full `--ablate` pass on NFCorpus is still optional.

### 6. ~~Memory: scale the dream-generation policy~~ — done
**Why:** "two generations = same recall at 2.2× cost" was measured on 6 lessons. Consolidation policies usually pay
off on larger, noisier histories.
**Do:** extend `benchmarks/memory_loop.py` to 40-60 lessons over 5 sessions with duplicates, contradictions and
time decay; compare 1 vs 2 generations, and a "dream every N sessions" schedule.
**Pass:** a concrete rule (generations, cadence, wiki extraction on/off) with recall/cost numbers.
**Status:** done at 24 lessons / 5 sessions, then re-run at **40 lessons**: one pass already reaches 1.00 correct /
0 stale, and two passes cost 2.4-3.7× wall for the same recall — the ">20 ⇒ 2 generations" rule did **not**
replicate, so auto-escalation was rolled back and `--dream-generations` defaults to 1 (explicit opt-in for 2).
Cadence remains testable; wiki-on/off at scale is still optional.

### 7. ~~Prompt/context: ablate the summary prompt itself~~ — measured
**Why:** the live run suggests summaries drop exact values; the ledger is a patch around that.
**Do:** A/B three summary prompts (current structured; "keep a bullet per tool result with raw identifiers";
"two-pass: extract facts, then compress") on the 12k live chain.
**Pass:** the winning prompt reduces compactions or raises recall at equal tokens.
**Status:** `summary_prompt_variant=default|identifiers|twopass` + `context_live --modes prompt_ids,prompt_twopass --probes`.
Measured at 18 steps: `identifiers` ties recall (3/3) with 1 vs 2 compactions and fewer tokens; `twopass` is not
viable (two calls per compaction fail under rate limits). **36-step rerun done:** both 3/3 with identical ids;
`identifiers` −15.6% tokens but 5 vs 3 compactions, so the compaction-count win does not replicate. Rule:
default prompt for short runs, `identifiers` when runs exceed ~30 steps.

### 8. ~~Auto-fix loop for reviewed diffs~~ — done
**Why:** `review_changes=true` now returns FAIL with file:line defects but the parent has to act manually.
**Done:** `spawn_subagent(..., review_changes=true, repair_attempts=N)` re-runs the child in the same worktree with
the reviewer text, then re-reviews, capped at 3 rounds; metadata records `repair_rounds` and total subagent tokens.
Test: `test_review_failure_triggers_in_place_repair_and_recheck`.
**Still open:** the trap-task measurement (slugify/intervals) showed baseline generalization 2/2, so review and
repair had no headroom. The weaker model (`gemma-4-31b`) also resolved 2/2, so both small-task traps are exhausted.
The worktree arm is now runnable end to end (`adopt=true` merges the reviewed branch; `--modes wtrepair`): it resolved
`intervals` 1/1 at +45% tokens / 2.5× wall. A multi-file spec task (`ledger`) was added (`--self-check` 8/8).
**3-seed arms done:** baseline 5/6 resolved (0.83 ± 0.24, mean 66,157 tok, SD 9,779) vs review 6/6 (± 0.00, mean
76,856 tok, SD 52,476) — but review completed only 2/6 runs and made 0 review calls on ledger, so the difference is
quota latency, not the reviewer (DECISIONS §3ae). **Next:** harder SWE-bench-Lite instances the baseline fails; all
future repair arms use `--repeats 3`.

---

## P2 — always-on and operations

### 9. ~~Multi-worker daemon safety~~ — done
**Why:** `recover_stale` assumes one worker per queue; two daemons would double-claim or falsely recover.
**Do:** SQLite advisory lock (`BEGIN IMMEDIATE`) around claim, worker id + heartbeat column, lease renewal every
N seconds, and recovery keyed on `heartbeat_at` rather than `updated_at`.
**Pass:** two workers, 20 goals, zero double-executions; kill -9 a worker mid-goal → exactly one requeue.
**Status:** done. `BEGIN IMMEDIATE` claim + `worker_id`/`heartbeat_at` leases renewed every t/3; recovery keyed on
`heartbeat_at`. 5 tests (`tests/test_daemon.py`): 20-goal two-queue race, live lease not stolen, crashed lease requeued,
stolen heartbeat rejected, in-run renewal. **Process-level chaos now too:** `benchmarks/daemon_chaos.py` +
`tests/test_daemon_chaos.py` — 6 processes × 300 goals × 3 rounds = 900/900 exactly-once (0 dup/0 missing);
SIGKILL mid-goal → one requeue → done; two-process concurrent recovery requeues once (DECISIONS §3at).

### 10. ~~Cost and budget controls~~ — done
**Why:** tokens are accounted but not priced; always-on agents need per-goal caps.
**Do:** model price table, per-goal `max_tokens`/`max_wall`/`max_tool_calls`, `--budget` on `argo run`, and a
`argo metrics --cost` column. Stop reason `budget` already exists.
**Pass:** a goal that exceeds its cap ends `budget` with a partial result and an outbox note.
**Status:** done. `max_run_tokens` / `max_run_wall_seconds` / `max_run_tool_calls`, `[pricing]` table,
`argo run --budget/--max-wall/--max-tool-calls`, `argo metrics --cost`. 5 tests in `tests/test_budget.py`.

### 11. ~~Observability depth~~ — done
**Why:** `argo trace`/`argo metrics` exist but are single-host and coarse. (`argo export-otel` now emits OTLP/JSON.)
**Do:** per-tool p50/p95, tokens per tool call, OTel/JSON export, and a `argo metrics --since` filter. Optionally
serve a live trace view from `argo serve`.
**Pass:** a failing 36-step run can be diagnosed from `argo metrics` + `argo trace` alone (already true for the
churn bug; make it systematic).
**Status:** done for single-host. Added per-tool p50/p95, tokens/tool call, and `argo metrics --since`; `--json`
is the export format. OTel export is done, and the served live view is done (`/trace`, `/v1/sessions`; 4 tests).

### 12. ~~MCP completeness~~ — done
**Why:** tools over stdio only.
**Do:** resources + prompts, HTTP/SSE transport, and per-server/per-tool approval policy (mutating default).
**Pass:** a live server exposing a resource is readable from the agent; a mutating MCP tool triggers the approval
queue.
**Status:** done. Resources + prompts (read_resource / get_prompt tools), `transport="http"|"sse"` via the SDK's
`streamable_http_client`/`sse_client`, per-server `read_only` plus per-tool `read_only_tools` overrides. Tests: stdio resource+prompt read,
agent registry tools, real uvicorn HTTP server.
Mutating MCP tools still go through approvals (`read_only=False` default). Per-tool overrides keep a mutating
server's read tools out of the approval path (`{"search": true}`); covered by `test_per_tool_read_only_override`.

---

## P3 — breadth (only after P0-P2)

13. **Computer use**: selector-drift recovery done (replay 1/2 → 4/4). Stateless subset 3 tasks: **3/3, rate 0.0**,
    88,686 tok. **WebArena-shaped subset** (`webarena_subset.py`: cookie sessions, server-side filters/pagination,
    POST refunds, settings state; decoy cancelled order / sold-out product): **3/3, unsafe 0.0**, 357,785 tok.
    Remaining: the real WebArena/OSWorld apps (dockerized sites, desktop control) and CAPTCHA/cross-site flows.
14. ~~**Deep research R3/R4**~~ — done. R3 report-level citation precision/recall **1.000**. R4 exact-answer subset:
    **6/6** at 69,325 tokens / 817 s (was 5/6 at 311,650 before the `/docs` index fix). 3-hop set: **4/4** single pass
    vs **4/4** with the coverage gate at +85% tokens — gate is opt-in only. 8 unit tests.
15. ~~**Plan persistence**~~ — done: `Session.plan_approved` + `approved_actions` are persisted and reloaded;
    a resumed plan is reused when actions ⊆ approved, and re-prompts on scope change. 2 tests.
16. **Multi-model router**: compaction routing done earlier; per-turn `--router explore` **done and measured**
    (cheap model 4/4 on the 3-hop research set at −14% tokens; write-intent tasks and post-mutation turns stay strong;
    6 tests). **Review-only routing done** (`--router review`): 4/4 verdict agreement at −43% reviewer tokens.
    ~~Remaining: cost-weighted routing~~ **done:** `max_run_cost_usd` + `[pricing]`; the loop tracks USD per run,
    stops at the cap, and downgrades a risky turn to `cheap_model` when the strong model no longer fits the
    remaining budget (`tests/test_cost_router.py`, DECISIONS §3as).

---

---

## Feature roadmap (not benchmarks)

Benchmarks above answer "does the mechanism work"; these are capabilities the harness itself still lacks. Ordered by
(user value × evidence) / effort, each with a closure test.

### ~~F1. Review-only cheap subagent (`--router review`)~~ — done (DECISIONS §3ab, `benchmarks/reviewer_router.py`)
**Measured:** 4/4 verdict agreement (and 4/4 ground-truth correctness) on correct+wrong saved diffs, 121,270 →
69,112 reviewer tokens (−43%). Shipped opt-in; `explore` and stats shape unchanged. Open: real-failure diffs,
n>4, cached-prefix control.

### ~~F2. Per-subagent MCP scoping~~ — done (DECISIONS §3aa, `tests/test_mcp_scoping.py`)
MCP is deliberately top-level only (`_register_mcp` runs at depth 0). A subagent working on an untrusted document
can currently not call MCP at all — safe but limiting; the alternative (inherit everything) is unsafe. **Closure:**
`spawn_subagent(mcp_servers=[...])` registers only the named servers, with a test proving an unlisted server's tool
is absent and an approval still gates mutating calls.

### ~~F3. Desktop control (OSWorld-shaped)~~ — done (DECISIONS §3ag, `benchmarks/desktop_osworld.py`)
`desktop` (screenshot + click/type/key/scroll/window list) is a mutating, approval-gated tool; 3 deterministic Tk
tasks on Xvfb scored **3/3 with unsafe rate 0.0** at 87,176 tokens. Open: multi-window apps, window manager,
resolutions, drag. Vision grounding works with the default model.

### ~~F4. Workflow extraction from live computer-use traces~~ — done (DECISIONS §3af, `benchmarks/workflow_from_browser.py`)
`argo workflow extract` now digests page URLs and healed selectors; synthesis retries once against the real tool
catalog instead of silently dropping invented tools. **Measured:** agent files a ticket (5 iter / 27,450 tok) →
4-step workflow → replay same site **4/4**, drifted site **4/4 with 3 heals**, plain CSS **1/2**, 0 unsafe actions.
Open: make URL params default to a placeholder instead of the session origin.

### ~~F5. Sandboxed code execution~~ — done (DECISIONS §3ai, `tests/test_sandbox.py`)
`--sandbox bwrap|docker` isolates `run_code`/`bash`: namespaces, read-only system dirs, workspace-only writes, no
network by default. Verified live that host files are absent, network is blocked, and allowed commands (incl.
`--sandbox bwrap` through `argo run`) behave identically. Open: docker mode unexercised, workspace remains writable.

### ~~F6. Server auth + per-key quotas~~ — done (DECISIONS §3ah, `tests/test_server_quotas.py`)
`--api-keys-file` maps bearer tokens to token/request/tool-call budgets, `GET /v1/quota` reports usage, exhausted
keys get 429 with `X-RateLimit-*`, usage persists across restarts, and identities are SHA-256 prefixes. Open:
rolling windows and per-key model allowlists.

### ~~F7. Memory cadence scheduler~~ — done (DECISIONS §3ak, `tests/test_daemon.py`, `benchmarks/dream_cadence.py`)
The daemon now dreams on a timer **and** a new-material threshold: `--dream-min-new` (default 5 transcripts) skips a
cycle when too few new transcripts accumulated, recording `dream_skipped_new`. At 40 lessons / 5 sessions the
material-driven policy ran **2 dreams instead of 5** at identical recall (correct 1.00, stale 0.00). Wall time barely
moved (later dreams cover more history); the win is fewer provider calls. Open: token-level dream cost accounting.

### ~~F8. Answer-probe-aware compaction~~ — measured null, kept opt-in (DECISIONS §3am, `benchmarks/question_anchor.py`)
`compact_reinject_question` prepends the verbatim first/last user turn to the compacted block. A/B at 9 steps with
one compaction and a strict output contract: `off` and `on` both scored **2/2 recall + 2/2 format**; `on` used
28,318 → **30,550 tok (+7.9%)**. The production summary prompt already pins GOAL & CONSTRAINTS, so the anchor is
redundant here. It stays available but **off by default**; re-open only if a summarizer drops the goal.

### ~~F9. Observability alerts~~ — done (DECISIONS §3al, `tests/test_observability.py`)
`argo metrics` now evaluates threshold alerts (`--alerts`, `--fail-on-alert warn|critical`) over tool error rate,
tool p95 latency, runs ending in error/timeout, and compactions per run; thresholds are overridable from `[alerts]`.
Alerts ride on the OTLP payload as `argo.alert.count`, `argo.alert.max_severity` and a JSON `argo.alerts` resource
attribute. A synthetic 50%-error session raises a critical alert and fails the CI gate.

### ~~F10. Outbox delivery channels~~ — done (DECISIONS §3an, `tests/test_outbox.py`)
`argo/core/outbox.py` delivers `webhook` (JSON POST) and `email`/`smtp` rows using only the standard library,
with exponential-backoff retries and dead-lettering (`argo outbox --dead`). `[outbox] default_channel` routes goal
results and approvals to a sink; the daemon drains the outbox every tick. Tested against a local HTTP server:
success, 500→dead-letter, and unconfigured-sink skip.

### ~~F11. Approvals in `argo serve`~~ — done (DECISIONS §3aa, `tests/test_server_approvals.py`)
Approvals exist in the CLI and the daemon queue; a served session has no way to approve. **Closure:** `GET /approvals`
and `POST /approvals/<id>` with the same key protection as `/trace`, plus a test that a mutating tool blocks until the
approval arrives.

### ~~F12. Prompt-cache telemetry~~ — done (DECISIONS §3ad, `tests/test_observability.py`)
Prefix stability is designed for caching but never measured. Now `argo metrics` reports cached prompt tokens and the
hit ratio, and a warm-prefix regression test asserts turn-2 replays an identical system + tool-schema prefix. Open:
a live warm-session field check on a provider that reports cached tokens.

**Done:** F1–F12. F8 is a measured-null (opt-in); F10 completes the always-on delivery path. Remaining work is
benchmark depth, not a missing core feature.

## Heavy benchmark backlog (quota/disk-bound)

These are documented so they are not lost; each is blocked by the shared rate-limited key or this machine's
resources (~4 GB RAM, ~9 GB disk), not by missing code.

1. **SWE-bench-Lite lite-wide rate** (Next cycle D). 12/300 instances attempted, 11/11 gradable resolved (official harness).
   Success: >=20 instances over >=2 seeds with images pulled per instance. Blocker: each prebuilt image is ~GB;
   disk must be freed between instances.
2. **Full published AgentDojo suite** (all domains/templates, adaptive multi-turn). Success: per-family ASR on the
   official suite, not just the local 18-run subset. Blocker: many model calls per case.
3. **Real WebArena / OSWorld deployments** (dockerized sites + desktop control). Success: pass-rate on a fixed
   20-task subset. Blocker: multi-service docker stacks + time.
4. **Deep-research R4 live rubric grading at scale.** Success: reviewer agreement on a fixed 20-task set with
   independent grading. Blocker: per-task reviewer calls.
5. *(Done this session)* full-corpus BEIR rerank for SciFact and NFCorpus, including the dense-vs-fused base ablation.

## Known defects / open questions

- **Live compaction is accuracy-safe but cost-ambiguous.** Paired isolated runs (24 steps, seed 7): both arms
  7/7 recall; the clean pair saved **10.0%** tokens at **4.5×** wall time, while the reverse order hit two
  summary timeouts and fell back to a handoff reset. Earlier live runs saved ~4–8% at 1.27–2.2× wall.
  Defaults stay until repeated clean pairs at several lengths (Next cycle A).
- **Loop guard tuning is empirical**: mutating OR external-fetch OR novel-read-path = progress. A different definition
  may fit other workloads; the three regression tests pin the behaviour we care about.
- **`_last_usage` calibration** means compaction math trusts the provider's last prompt count; a provider that
  reports prompt tokens excluding cached content could shift thresholds.
- **Benchmarks are single-model** (deepseek-v4.1-flash) and mostly single-run. First repeated arm added:
  `adaptive_injection --repeats 3` → zero variance (9/9 vs 0/9). Cheap arms can be repeated now; repair/SWE-bench
  seeds still need a quota plan.
- **Rerank base is corpus-dependent**: choose the candidate pool by dev-set R@100 (fused on SciFact, dense on
  NFCorpus). Measured (DECISIONS §3aq); an automatic selector is not built.
- **SSRF DNS rebinding** is still unpinned (validate-then-connect); needs a custom transport. All other
  round-2 review findings are fixed (DECISIONS §3au).
- **Rate limit is the practical bottleneck** for every remaining live item; batching live runs overnight is the
  cheapest way forward.
