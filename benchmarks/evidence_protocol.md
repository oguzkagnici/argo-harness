# Follow-up screens against 730ddcb

Use fresh synthetic inputs. Record results before runtime edits. For live
arms use Evren DeepSeek V4.1 Flash at temperature zero, swap order across
cases, no retries, 90 seconds per call. Invalid calls count as misses and
block promotion. Report usage including helper turns. No private files.

* **Questions.** Follow [OpenAI function guidance](https://platform.openai.com/docs/guides/function-calling)
  and the [first screen](attention_protocol.md). Both arms expose ask_user.
  Compare no guidance with a system instruction to use it only for missing
  input. Test four missing and four supplied deployment fields, alternating
  order within each set. Limit both to 384+384 completion tokens. Require
  eight exact answers, one relevant tool question per missing value, none
  on supplied fields and at least two more successes than baseline. Limit
  average reported tokens to 1,200 per case. Only consider guidance within
  the opt-in tool. Keep default off pending full-agent replication.
* **Worker verification.** Following [ALCE](https://arxiv.org/abs/2305.14627)
  and [the Captain errors](README.md#captain-pairs), compare numeric answers
  with a count and cited log line on eight synthetic two-snapshot logs
  (seed 841, latest first on half). Require the cited line to exist and
  support the count at the latest revision. One call per worker, 512
  completion tokens each. Require zero accepted errors, at least as many
  correct accepted answers, fewer accepted errors and at most 25% token
  overhead. Separately inject stale and summed counts to verify rejection.
  A pass only justifies a larger trial with heterogeneous evidence.
* **Supervisor.** Following [LongMemEval](https://github.com/xiaowu0162/LongMemEval)
  updates and [SQLite FTS5 token boundaries](https://sqlite.org/fts5.html#tokenizers),
  compare bounded search with reserving one of four slots for a whole
  identifier if the existing four only match substrings. Use 64, 256 and
  1024 messages, hyphenated, underscored and dotted service IDs, with
  retained facts, corrections, absent facts, competing suffixes, and
  prefix-only queries. Keep excerpt limits unchanged. Require at least
  20 percentage points more current evidence recovered on answerable
  exact-ID cases, no losses, unchanged absent and prefix-only results,
  no new prompt size above 10% aggregate characters, and scope/redaction
  tests. This grades retrieval for known IDs, not answer generation.

## After the offline identifier screen

Check whether recovered evidence translates into exact answers. Use the
same four service categories as [the single-search follow-up](orchestration_protocol.md)
with seed 842, 1024 messages per session and seven newer backup service
mentions. Compare direct excerpts with voluntary search under the previous
explicit one-query instruction on the updated retrieval code. Swap order.
Use existing 768 total generated and 2048 total reported token limits per
arm, no retries. Require all four correct and at least 20% lower aggregate
usage than direct excerpts before expanding this prompt experiment.
This measures the known-ID opportunity. Only excerpts reach the provider.
