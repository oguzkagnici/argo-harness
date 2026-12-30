# Remaining-step reminders

Baseline ae85fe5. Extend the [trace repair pilot](trace_repair_protocol.md)
and [SWE-agent](https://arxiv.org/abs/2405.15793) interface experiments.
The reminder is an Argo hypothesis. Replay both archived trace runs
first. Count step exhaustion after reading the affected function without
trying an edit. A read overlapping a labeled function does not prove
understanding. Old records lack argument fingerprints and turn numbers.

Run four fresh issues in order, then one separate diagnostic on the
previously observed failure. Use these more-itertools revisions and
upstream test classes, checking parent and reference before spending.

| Fix | Test class | First arm |
| --- | --- | --- |
| 71e070b | AllUniqueTests | baseline |
| cf186b5 | ProductIndexTests | reminder |
| 958990e | SlicedTests | baseline |
| adeda34 | ExactlyNTests | reminder |
| 0e6acdf | ChunkedTests | baseline |

Both arms start with the same task and four-step notice. Only the final
diagnostic includes the original raw frames. No definition hints.
On tool-enabled steps three and four only, append a transient user
message giving the remaining steps including this one. Encourage a
minimal edit if justified and a blocker report if uncertain. No forced
writes, extra steps, traceback hints or test access. Meter every call
including the optional no-tools summary. Retain the previous route,
limits, isolation and grading. Ten runs at most, up to five calls each,
no provider retries, stop on provider error or missing usage.

Count exact repeated read or grep arguments before a successful edit
separately from off-target reads. Record first target read and edit
steps. Score fresh cases separately. Require at least one more fresh
repair passing both checks with no regression, no inconclusive grades,
no extra failed edits, and at most 10% higher estimated peak cost to
consider replication. A fix on the selected diagnostic cannot qualify
the reminder. Keep runtime budgets and prompts unchanged.
