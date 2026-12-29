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
