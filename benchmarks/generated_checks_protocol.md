# Independent generated regression checks

Baseline 3ee492d. Follow [SWT-Bench](https://swtbench.com/) for fail-to-pass
test generation and [EvalPlus](https://arxiv.org/abs/2305.01210) for
additional boundary checks. Reuse the four [escalation](escalation_protocol.md)
tasks, parent snapshots, incomplete repairs and upstream controls. Keep the
prior hand-written probes as a separate reference.

Ask Qwen3.8 Flash Next once per issue for a bounded pytest module from
the public task, original function and interface name. Freeze the output
before generating repairs. No tests, candidate patches, tool access or
execution feedback in the verifier prompt. Run the same module twice on
each control and valid repair. Keep it separate from visible, manual and
upstream tests. Require identical exit codes. Only ordinary pytest pass
and failure count. Other outcomes are inconclusive. Save fingerprints
and grades without executable model output.

Compare a fresh direct DeepSeek V4.1 Flash repair and a fresh DeepSeek
diagnosis plus Qwen edit on every task. Alternate order by task. Use
the previous 1200 completion-token budget per repair (300/900 paired)
and 800 per generated module, temperature zero, 240-second timeout,
at most 16 calls, no retries. Stop on provider error or missing usage.
Charge generation once per issue and report it against both repairs combined.
Record invalid repairs separately. Use visible plus upstream grades to
assess repairs. Independently count generated detections and false alarms
among visible passes. Keep artificial controls separate from model outcomes.

To advance an opt-in advisory verifier require four stable, executable
modules, no rejected gold fixes, detection of at least three parents
and three partial repairs, at least one caught visible-only model failure,
no false alarms on visible and upstream passes, and generation cost at
most 40% of the two repair arms combined at estimated peak rates. Never
promote skipped or inconclusive tests to passes. Leave defaults unchanged.

## Single-test feasibility follow-up

All four original calls stopped at the length limit. Before any new
repairs, use the same four control sets and Qwen route in reverse order.
Supply imports and a test function locally. Ask for one short Python
body as JSON per case, no more than 300 completion tokens each, no
retries. Keep isolation, duplicate runs, error stops and scoring rules.
Require four executable modules, no gold rejections, at least three
parent and three partial detections, and at most 40% of the original
two repair arms' combined cost. Passing would only justify fresh paired
measurements. Do not pool results or infer detection on model patches.

## Parent feedback

At 7351c5e, follow [Self-Refine](https://arxiv.org/abs/2303.17651)
with execution feedback and keep the preceding single-test controls.
Compare within each task using a fresh first generation shared by both
policies. Use the same reverse order, prompt, model, sandbox, timeout
and 300-token limit per call. Allow exactly one replacement when both
runs pass on the buggy parent. Supply only the public prompt, first
body and fact that both runs passed. Never select by partial or gold
results. An invalid revision counts as inconclusive. No retries, at
most eight calls. Stop on transport error or missing usage.

Charge every initial call and revision against the same historical
repair total. Require four stable checks, all correct fixes accepted,
at least three parent and three partial detections, and cost at most
40% before testing on fresh model repairs. Report one-shot scores
separately. No runtime change from control results alone.
