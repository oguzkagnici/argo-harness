# Shared review and repository repair pilot

Baseline ec2d0e8. Extend the [strategy pilot](strategy_protocol.md) and
[Argo repair suite](repair.py) using the evaluator pattern from
[Anthropic](https://www.anthropic.com/engineering/building-effective-agents)
and held-out tests as in [SWE-bench](https://www.swebench.com/).

Replay each of the three audit inputs twice with fixed proposals. Include
the correct counts and the prior single-call error for each. Compare
mechanical addition with one model reviewer on exactly the same proposals.
Require exact integer triples. Count corrections and regressions separately.

Use independent pairs pagination/cache, duration/retry, dedupe/slugify and
the coupled ledger task. Compare a single two-file repair, two concurrent
one-file repairs and a supervisor rewriting those same two outputs. Give
each the full starting sources and public tests. Alternate single-first
and workers-first. Score untouched visible and held-out tests in isolated
read-only workspaces. Confirm original failures and known fixes first.
Charge shared calls to both strategies for comparison but only once for
actual usage. No hidden tests or test feedback in model prompts.

DeepSeek V4.1 Flash via Evren, temperature zero, no retries. At most six
audit calls of 300 completion tokens and sixteen coding calls. Per coding
arm allow 2400 generated tokens (600 per worker, 1200 for review), 9000
total tokens and 0.020 estimated peak CR using the prior price assumptions.
Report malformed responses, latency and measured usage. Stop on transport
failure. No live testing in CI.

Replay a candidate policy offline. Use parallel for independent files
with two available slots and sufficient budget, single for coupled files
or a single slot, abstain if neither fits. Require at least as many fully
resolved cases as single and no higher total estimated cost. Even a passing
pilot needs independent replication before changing production defaults.
