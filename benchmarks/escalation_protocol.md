# Prospective conditional repair and independent verification

Baseline 3715440. Freeze the [Click hypothesis](README.md#exploratory-conditional-replay)
on four more-itertools functions outside all preceding repair samples.
Use af341af replace, def2dab one, fbd5513 chunked_even and d992be0
_windowed_running_min. Localize functions up front. Require visible and
upstream failures on the parents and passes on the upstream repairs.
Independently write bounded property checks before model calls following
[EvalPlus](https://arxiv.org/abs/2305.01210). Verify each against the
parent, a deliberately incomplete fix and the upstream repair. Keep
these checks separate from the final upstream test classes. Only
the visible reproduction and task specification go to the models.

Run both orders per case on Evren. DeepSeek V4.1 Flash direct targeted
editing gets 1200 completion tokens. The paired control allocates 300
to DeepSeek diagnosis and 900 to Qwen3.8 Flash Next editing, starting
from the same original code. Temperature zero. At most 24 calls. Stop
on transport error or missing usage. Score malformed patches as failures.
Share the measured calls to compare two prespecified cascades as in
[FrugalGPT](https://arxiv.org/abs/2305.05176). Escalate after a failed
visible test, or after either visible or independent check fails.
Abstain on malformed direct responses. Never route on upstream grades.
Charge both routes when escalation occurs. A resolution requires visible
and upstream success. Report estimated peak credits and cost per fix.

For an opt-in policy require an additional direct-route loss recovered in
both orders on the same issue, no lost direct wins, at least as many
resolutions as always paired and no greater estimated cost than always
paired. Require at least one real visible-only failure detected and no
false alarms on upstream successes to advance independent checks.
Report artificial controls separately. Keep defaults unchanged.

## Interrupted second block

The [first run](results/escalation_interrupted_20261229.json) stopped
as planned on a 90-second timeout on the second request of the reversed
block. Its token usage is unknown. Keep the complete forward block.
Run the entire reversed block separately, including the paired attempt
that already returned a length-limited diagnosis. Use a 240-second
per-request timeout, the same generation budgets and no transport retries.
At most 12 new requests. Preserve both reports. Score the first complete
forward block with this new reversed block as a follow-up only. Never
fill in individual results, omit an invalid output, or promote based on
this interrupted comparison. If the new block is incomplete, report only
descriptive forward results.
