# Preregistered continuity and reliability screen

Baseline commit aa66a4d. No runtime edits. Commit the protocol before collecting
outputs. These are provisional engineering thresholds for follow-up experiments,
not an authorization to promote a setting.

* **Evidence and routing.** Follow the [OpenBot review](../docs/OPENBOT.md),
  [LongMemEval](https://github.com/xiaowu0162/LongMemEval) update and abstention
  categories, and [RouteLLM](https://arxiv.org/abs/2406.18665) quality and
  resource comparisons. Use 12 freshly generated synthetic cases, seed 80731,
  three each with a retained fact, omission, correction and absent fact.
  Include a similar service as a distractor. Ask for the current port or
  UNKNOWN. The summary is controlled, not generated. No training on outputs.
  Rotate four arms in a balanced Latin square, same prompts and 768 completion
  tokens per arm, 2,048 total tokens per arm including helper calls.
  Compare DeepSeek V4.1 Flash on summary alone, summary plus actual session
  lookup by known service, and summary plus a historical answer from that same
  lookup (384 tokens for each call). Use Qwen3.8 Flash Next on the same
  lookup input for paired routing replay. All inference on Evren, temperature
  zero, one attempt per call. Compare the existing review preference
  (Qwen first for review, DeepSeek otherwise) with both fixed policies
  using identical saved responses. No fallback during measurement.
  Exact stripped answer scoring, errors and over-budget outputs count as
  failures. Record per-call tokens and elapsed time. Require two additional
  correct cases over the comparator, no new wrong answers on absent facts
  or corrections, and at most 20% more aggregate tokens. Compare lookup
  with summary, helper with lookup, routing with the better fixed model.
  Missing usage or incomplete calls prevent promotion. This measures a
  controlled retrieval opportunity, not spontaneous tool selection or BFCL.
* **Health.** Follow the [circuit breaker pattern](https://learn.microsoft.com/en-us/azure/architecture/patterns/circuit-breaker).
  Compare no breaker, production 3 failures / 30 seconds, 2/10, 3/10
  and 5/30. Replay isolated failures, short and prolonged outages, flapping
  and healthy service at 1 and 5 second intervals for 180 seconds. No
  alternate or retries. Count avoidable failed attempts, skipped healthy
  requests and post-outage delay. Require fewer failed attempts than
  production without more skipped healthy requests or worse maximum delay.
  Report any tradeoffs. Use a deterministic clock and check production parity.

### Run correction before restart

The original seed 80731 run stopped after the first recorded response
(140 tokens, two other requests in flight with usage unknown). The summary
arm name overwrote its input field. Discard the whole incomplete run, rename
the input to briefing, and use fresh seed 80732 for all twelve cases. No
prompt or outcome from the discarded run enters the comparison. Keep the
same thresholds, category rotation and model choices, with four simultaneous
cases, one request at a time per case. No retries on incomplete responses.

### Sidebar navigation screen

Use the previous UI (74e853d), current baseline (aa66a4d) and any isolated
candidate. Follow the [OpenBot attention review](../docs/OPENBOT.md) and
[WCAG error prevention](https://www.w3.org/WAI/WCAG22/Understanding/error-prevention-all.html).
Serve each UI in Chromium with identical mock records for two decisions
on distinct chats. The target is second. Use mouse, keyboard and touch,
alternating version order. Count navigation activations to reach the target.
Give the old list an oracle for the correct approval row. Time automation
from first activation to rendered detail, excluding login. This is a
mechanical comparison, not user discovery time. Remove the target immediately
before refresh in an additional race trial. Require all live requests to reach
the exact ID, no automatic decisions and no substitution of another decision
if stale. Adopt a stale-request fix only if it also retains the current
activation count on every live path. Recheck the existing workspace tests.
