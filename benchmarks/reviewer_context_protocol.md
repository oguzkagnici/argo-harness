# Reviewer context experiment

Baseline 6b5c533. The [cache control](README.md#live-paired-routing)
showed that two reviewers accepted a faulty repair. Follow
[SWE-bench](https://arxiv.org/abs/2310.06770) for executable grading and
[Reflexion](https://arxiv.org/abs/2303.11366) for execution feedback as
a candidate signal. Test what a single review response can establish.

Freeze four new Python functions before calls. For each, include a
correct implementation and a plausible regression. Two regressions must
fail visible and private checks, two only private checks. Run both suites
independently before dispatch. Never include private checks, labels,
fixture identifiers or model answers in prompts. Visible execution
feedback is limited to the observed returns of the displayed assertions.
No model-generated code is run.

Compare the identical diff with successive additions of requirements,
visible assertions and visible execution results. Use a balanced four-order
crossover per model and label, alternate model order, isolate requests
and interleave the eight patches. Keep the same strict VERDICT: PASS or
VERDICT: FAIL format as the previous pilot. Models are Evren DeepSeek
V4.1 Flash and Qwen3.8 Flash Next. Use one call per cell, temperature
zero, reasoning disabled, 256 output tokens, 60 seconds, no retries,
one in flight, at least six seconds between starts. Stop on persistent
rate limits (two consecutive 429s). Budget 64 requests at most, reserve
4,000 prompt tokens per call and the higher peak output rate, under
0.37 CR total using the [previous rates](live_routes.py). Estimates
exclude cache discounts. No account-level spending guarantee.

Report each model separately. Score exact verdicts out of eight including
invalid responses and request failures as misses. Split false approvals,
false rejections, format failures and transport failures. Report tokens,
estimated peak credits and median elapsed time. Show paired wins and
losses relative to diff alone and credit for rejecting hidden-only faults.
Advance the smallest addition to a larger held-out evaluation only if
both models gain accuracy, neither increases false approvals or loses
hidden-only detections, all calls complete with usage and each model's
cost stays within twice its baseline. No default change from a pilot.
