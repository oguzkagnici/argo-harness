# Scoped worker and conditional repair pilot

Baseline dba0cbe. Follow [SWE-bench](https://www.swebench.com/) for
pre-fix source and withheld regression tests, [Aider's repo map](https://aider.chat/docs/repomap.html)
for selective context and [Reflexion](https://arxiv.org/abs/2303.11366)
for feedback after failure. Use four actual [Click](https://github.com/pallets/click)
fixes. Pair abbreviation f67c2bb with sentinel f58ca3e, color 07c909f
with metavar 762c97e. Each issue runs at its own parent. Give all strategies
the target location, original code, requirements and a small visible check.
Withhold the changed upstream test module. Require original failure and
upstream fix success on both checks before calling the model.

Run each pair twice in opposite order. Compare one joint call, two workers
each seeing both tasks, and two workers each seeing just their own task.
Reuse the joint proposal for conditional repair. Only a failed visible
test triggers one scoped retry with the previous answer. Missing or malformed
answers count as failures and never trigger. No withheld results in prompts.
Require both checks on both issues. Report per-issue results too.

Evren DeepSeek V4.1 Flash at temperature zero. Limit each initial strategy
to 2400 generated tokens per pair (1200 per worker), plus at most 1200 per
failed visible check for escalation. Record actual usage and estimated peak
CR including retries. No transport retries. At most 28 calls. Retain partial
results on provider failure. Stop the pilot on missing usage or transport error.

Require no lost resolutions in either order and at least 15% lower aggregate
estimated CR for scoped vs full workers. For conditional vs single require
an additional solved issue, no regressions and at most 25% higher estimated
cost. Repeat on a different project with automatic context selection before
enabling either in production. No live calls in CI.
