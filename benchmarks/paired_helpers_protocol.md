# Matched helper repairs

At c1e7f4a the [step pilot](step_budget_protocol.md) solved all four
new cases at baseline. Following [SWE-agent](https://arxiv.org/abs/2405.15793)
and the repository's [local repair suite](repair.py), isolate the effect
of a plausible helper frame on edit scope. These are synthetic Python
tasks, not official SWE-bench instances.

Freeze two pairs. A CLI port parser must normalize ASCII decimal text
before calling a strict integer validator. A bin label parser must
normalize ASCII text before calling a strict uppercase label validator.
Within each pair keep prompts, failing input, exception frames and
caller identical. In one version the validator is correct. In the
other it incorrectly excludes one legal boundary. Both contracts are
public. Check both entry points in a hidden suite, including direct
helper calls. Validate these controls before live calls.

* Parent fails visible and hidden tests.
* Caller-only reference passes visible in both, hidden only in single.
* Helper-only repair still fails both on the coupled case.
* Both references pass both checks. A permissive shortcut that accepts
  the example at the wrong layer must fail hidden checks.

Use fresh Argo workers, four steps, the same DeepSeek V4.1 Flash
settings, isolation and limits as the step pilot. Add only a sandboxed
visible example check returning pass, fail or inconclusive. No test
files in the workspace. Record timing, tokens, estimated peak cost,
read and edit order, edits before reading both files, unnecessary
helper changes, verification after the last edit, timeouts, visible
and hidden grades. Reading both files is a diagnostic, not a rule.
A solution must pass both checks. Report scope separately.

Run baseline first in order port single, bin coupled, port coupled,
bin single. Only run a separate reversed reminder block if baseline
solves one to three cases and at least one unsolved case reaches the
step limit without a complete fix. Stop on provider failure, missing
usage or inconclusive grading. At most 40 provider calls. Do not pool
with earlier trials. For a larger study require an additional solution,
no regressions, no extra unnecessary helper changes or premature edits
and at most 10% more estimated cost. Fixed block order and one attempt
per case cannot justify changing defaults.

## Interrupted first block

After two completed calls and one provider failure, the original
block ended without a grade. Preserve the incomplete record, exclude
it from scoring and start one new whole baseline under the same
criteria and order. Record numeric HTTP status when available.
Do not retry individual calls. Keep total attempts including the
interruption within 40. Start the reminder block only if eligible
and at least 20 calls remain. A second interruption ends this pilot.

## Independent rerun after 0112181

Use a fresh baseline file and the unchanged ad47a4d scoring protocol.
Exclude both earlier interruptions. One block only, no retries, stop
on the first interruption. Cap this run at 37 calls, including at most
20 for a reversed reminder block only if the original qualification
criteria hold and the baseline used at most 17. Check scripted rate
limiting and the sandbox controls before spending. No default changes.
