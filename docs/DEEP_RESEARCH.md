# Deep research: benchmark landscape and Argo's plan

Status: **R1–R4 are implemented.** `argo/research/` contains the evidence ledger, the claim verifier, the
coverage controller, and the multi-section report synthesizer + rubric reviewer, with `benchmarks/citation.py`
measuring the verifier. This memo records what "deep research" is measured against, which
metrics translate into engineering requirements, and the staged plan already summarized in
[`ROADMAP.md`](ROADMAP.md) §2. Nothing here is claimed as a current Argo capability.

## 1. What the benchmarks actually measure

| Benchmark | Shape | What it stresses | Primary metric | Engineering implication |
|---|---|---|---|---|
| **GAIA** (Mialon et al., 2023) | 466 real questions, 3 difficulty levels, tools + web + files | Multi-step tool use, file handling, planning | Exact-match accuracy by level | Tool coverage and loop robustness matter more than prose quality |
| **BrowseComp** (OpenAI, 2025) | ~1.3k hard-to-find-answer questions, browsing only | Persistence, obscure-source retrieval, search strategy | Accuracy **and calibration** (confidence vs correctness) | Needs many search rounds with query reformulation and budget control |
| **DeepResearch Bench** (2025) | 100 expert research tasks across 22 domains | Long-form report quality | RACE rubric: comprehensiveness, insight, instruction-following, readability | Report planning + section-level evidence, not just an answer string |
| **ALCE** (Gao et al., 2023) | ASQA / QAMPARI / ELI5 with retrieved passages | Attribution | Correctness, **citation precision/recall**, fluency | Claim-level citations must be extracted and verified mechanically |
| **FreshQA / FreshLLMs** (Vu et al., 2023) | Time-sensitive and false-premise questions | Freshness, resisting invalid premises | Accuracy split by fast-changing / never-changing / false-premise | Retrieval must prefer recent sources and the agent must challenge premises |
| **WebArena / OSWorld / Mind2Web** | Realistic sites and OS tasks | Computer-use reliability | Task success, unsafe-action rate | Browser workflows need replayable selectors and assertions (Argo already has both) |

Two lessons from published results are consistent across these suites: (1) single-pass "search once, then write"
systems plateau far below multi-round agents, and (2) unverified citations are the dominant failure mode in
long-form output. Both are addressable in the harness rather than by prompt wording alone.

## 2. Metrics Argo will optimize

1. **Answer correctness** — task-specific exact match or rubric score, never self-reported.
2. **Claim support rate** — fraction of report claims whose cited source actually entails the claim. Requires a
   claim→source pair, so the evidence ledger comes before prose generation.
3. **Citation precision / recall** — ALCE-style; recall punishes omitted sources, precision punishes decorative
   citations.
4. **Coverage vs budget** — distinct sub-questions answered per N searches/tokens. The useful tradeoff curve, not
   a single number.
5. **Calibration** — confidence attached to answers, scored Brier-style when the benchmark allows abstention.
6. **Freshness** — recency of the median cited source for time-sensitive questions.
7. **Cost and latency per completed task**, including failed branches.

## 3. Required capabilities (R1–R4)

- **R1 — Evidence ledger (done).** `argo/research/ledger.py`: sources get stable ids (`S1…`), deduplicated by
  normalized URL; claims get ids (`C1…`) and may only cite existing source ids; reports render from the ledger.
  Tools: `add_source`, `add_claim`, `list_sources`, `research_report`.
- **R2 — Citation verifier (done).** `argo/research/verify.py` checks each claim against its cited passage with a
  conservative JSON verdict (supported / partial / unsupported), retries rate limits and non-JSON replies, and
  marks uncited or dangling-citation claims unsupported without an LLM call. Tool: `verify_claims`.
  Measured on a local 12-claim set: **false-support 1.000 → 0.000**, bad claims caught **1.000**, supported
  claims retained **1.000** (`benchmarks/citation.py`).
- **R3 — Adaptive search controller.** Decompose the question into sub-questions, allocate search/read budget per
  branch, detect saturation (no new information), and reformulate instead of repeating. Reuse the existing loop
  guard and progress signals rather than adding a second controller.
- **R4 — Report synthesis (done).** `argo/research/report.py`: `ReportOutline` maps titled sections to recorded
  claim ids; `synthesize` renders each bullet from the ledger claim + citations + R2 verdict (unknown ids are
  rejected, unplaced claims go to "Other findings"). A read-only reviewer grades relevance / faithfulness /
  completeness / citation quality. Tools: `outline_report`, `write_report`, `review_report`.

## 4. How we will evaluate without unbounded cost

- Start with **ALCE-style citation metrics on a cached corpus** (local documents + archived pages) so verification
  is deterministic and affordable.
- Add a **small GAIA subset** (level 1–2) for end-to-end tool/planning behavior; report per-level accuracy.
- Sample **DeepResearch Bench** tasks only after R1–R2 pass; rubric grading needs an independent model and is
  expensive, so it stays a periodic check, not a per-commit test.
- BrowseComp-style calibration is the last step: it requires browsing at scale and a held-out answer set.

## 5. What would count as success

| Milestone | Evidence required |
|---|---|
| R1 | **Met:** 5 unit tests (dedupe, ids, dangling citations, report rendering, end-to-end tools) |
| R2 | **Met locally:** false-support 0.000 vs 1.000 baseline; supported retention 1.000; needs a larger corpus |
| R3 | **Met locally:** report-level citation precision 1.000 / recall 1.000 on a generated 6-bullet report; exact-answer subset 6/6 at 69,325 tokens |
| R4 | **Met structurally (offline):** ledger-only composition cannot invent a fact, unknown claim ids rejected, unplaced claims retained, rubric reviewer + verifier verdicts surfaced; 13 tests (`tests/test_report.py`); live reviewer agreement 3/3 on complete/empty-section/uncited reports, structural defects fail closed deterministically (1 model call, 15.8 s) |

Argo should still not claim full deep-research capability: it now has the verification layer (R1–R2), an
enforced coverage controller (R3), and a ledger-only multi-section report pipeline with a rubric reviewer (R4),
plus a small exact-answer (GAIA/BrowseComp-style) subset; but it has not been evaluated on the full
GAIA/BrowseComp/DeepResearch Bench sets, and live rubric grading on a fixed task set is still pending.

Measured lesson from the exact-answer subset: the only failure was *discovery*, not reasoning — the agent guessed
URLs and exhausted its iteration budget. Giving it a `/docs` index took accuracy 5/6 → 6/6 and cut tokens 4.5×.
Any future research controller should make the candidate corpus enumerable before the model plans.

## 6. Coverage enforcement (implemented, opt-in)

`plan_research` + `mark_covered` (`argo/research/plan.py`) decompose a question into hops and make the loop refuse a
final answer while a hop is unmarked; unknown source ids are rejected, so coverage cannot be faked. On a 4-question
three-hop set both arms scored 4/4 — the gate costs +85% tokens for no gain at ceiling, so it stays opt-in until a
weaker model or a larger corpus shows single-pass hop loss.

## 7. Multi-section report synthesis (R4, implemented)

`argo/research/report.py` adds `ReportOutline` + `synthesize` + `review_report`, exposed as the `outline_report`,
`write_report`, and `review_report` tools.

- **Ledger-only composition.** Sections map to recorded claim ids; `synthesize` validates every id against the ledger
  (unknown ids raise), then renders each bullet from the `Claim` record with its citation list and R2 verdict mark.
  Caller-supplied section intros are framing only. Claims not assigned to any section are appended under
  "Other findings" rather than silently dropped (counted in the returned stats).
- **Read-only reviewer.** `review_report` grades the document on relevance, faithfulness, completeness and citation
  quality (0–5) under a conservative JSON contract, retrying 429s and non-JSON replies. It never rewrites the report;
  `passed` requires every dimension ≥4 and no faithfulness issue.
- **Why structural.** Following ALCE, citation precision/recall are *measured*, not assumed: because synthesis only
  emits ledger claims, it cannot introduce a fact, so the only residual risk is *outline mis-mapping* — which the
  verifier verdicts and the rubric reviewer surface.
- **Measured.** 13 offline tests (`tests/test_report.py`): outline validation, unknown-claim rejection, the
  ledger-only bullet invariant, unplaced-claim retention, tool round-trip, 429 retry, invalid-JSON → not pass,
  low-faithfulness → revise, and structural fail-closed (empty section / uncited claim) with **zero** model calls.
- **Live.** `benchmarks/report.py`: complete → pass (all 5s); empty section → revise deterministically
  (completeness 0); uncited → revise (citation_quality 0). Reviewer agreement **3/3**, 15.8 s total with one model
  call. Full prose-quality grading on a large task set remains a periodic (quota-bound) check.

## 8. Fixed-source report benchmark

`benchmarks/report_evidence.py` supplies three multi-source packets with 12 report slots. It covers
superseded records, arithmetic, two- and three-source joins, and missing evidence. Each report uses
Argo's ledger and report composer. The grader compares the model's submitted values and source IDs
against frozen answers and acceptable evidence sets, including cases where either of two sources is
sufficient. A correct value with an incomplete source chain earns answer credit and misses support recall.

The benchmark holds retrieval constant to measure synthesis and evidence selection. It records
per-case latency and provider token usage. USD estimates require a matching model in `[pricing]`.

## 9. Paired claim-review evaluation

`benchmarks/report_review.py` measures one review-and-revision pass over six frozen drafts. The grader
uses the same answer and source-chain rules as the fixed-source benchmark. A clean draft checks for
regressions. Deliberate faults exercise stale values, gaps in multi-source evidence, and missing findings.
The run records the additional review tokens and latency.

The production claim verifier now requires a quoted span to occur in the source text shown to the model
before accepting a `supported` or `partial` verdict. It stores the quote from the source that earned
the selected verdict. The model still assesses whether that evidence entails the claim.

## 10. Evidence check before Markdown export

Call `write_report` with `require_evidence: true` to check the report before it is returned. Each claim's
cited excerpts are supplied together, so the reviewer can check relationships that need several sources.
Every cited source must contribute a quote that occurs in the excerpt. Missing sources, malformed
responses, insufficient evidence, or mismatched quotes block the checked export and identify the claim.
This includes claims the composer places under **Other findings**. Move section introductions into
cited ledger claims before checked export. Success includes a map of claim IDs and source quotes.

The check uses excerpts already recorded in the session ledger. Semantic support is model-judged and
quote presence is checked by Argo. The ordinary `write_report` behavior remains available.

Checked exports also rank overlapping ledger passages with BM25 and include at most three uncited
excerpts per claim, up to 1,200 characters each. These excerpts can flag relevant corrections or
unresolved contradictions. A conflict names its source and quotes the matching excerpt. Supporting
quotes still come from the claim's citations. A correction must already be in the ledger and rank
among the selected passages for this check to consider it.

Opt into exact identifier matching with
`write_report(require_evidence=true, correction_retrieval="identifier")`. This can reserve one
of the three slots for an uncited record sharing an identifier from the best-matching cited excerpt.
The `correction_candidates` metadata names each candidate and its selection reason. The verifier
still compares the entities and time periods described in the excerpts.

For candidates selected by identifier, the verifier also checks the numbering scheme and effective
period. The same issuer may reuse an identifier for a different entity or registry. When the
identity is ambiguous, the verifier continues with the cited evidence.
In the same-issuer rerun, both supported controls exported and the real correction blocked export
with an anchored quote. [Verified rerun](../benchmarks/results/correction_identifier_20261205-215253.json)

Use `write_report(require_evidence=true, correction_retrieval="rerank")` to query the configured
cross-encoder for corrective evidence with cited context. It considers at most 24 uncited
passages per claim. Larger ledgers use a shortlist that prioritizes distinct sources. Up to
three excerpts go to the verifier. Reranker errors, timeouts, or incomplete rankings block
the export and surface a per-claim issue.

Before the passage cap, the shortlist keeps one copy of each verbatim excerpt. This leaves room
for corrections when several sources republish the same notice. The surviving excerpt keeps
the source ID of the first passage in shortlist order.

Each checked claim links to an evidence appendix. The appendix preserves the verified quote with a
link to its source entry, including the source URL and when the excerpt was recorded in UTC.
`export_report(path="reports/brief.md")` writes the complete checked Markdown snapshot through the normal
write permissions and replaces the destination. The file is readable after the session ends. A new
outline, claim, or source requires another check before exporting the current report.
