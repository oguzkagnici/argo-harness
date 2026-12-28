# Mission view and paced replication

Baseline 695f7e8. Record gates before collecting data.

## Live models

Replicate the [evidence screens](evidence_protocol.md) on fresh synthetic
data with seed 843, the original budgets, prompts and pass conditions.
Use four missing and four supplied fields with fresh values. Swap which
arm starts per field across the two conditions. For workers alternate
log order every two pairs independently of arm order, using two or three
revisions across the eight cases. Use Evren DeepSeek V4.1 Flash, no retries,
at most two active trials, at least six seconds between inference starts
including follow-ups. Keep status codes for failed calls. Score separately
from the incomplete pilot. Check both full and paired valid denominators.

## Mission view

Use the [Capy comparison](../docs/PROJECTS.md), [OpenBot wait review](../docs/OPENBOT.md)
and [GitHub's workflow graph](https://docs.github.com/en/actions/monitoring-and-troubleshooting-workflows/monitoring-workflows/using-the-visualization-graph)
as design references. Compare the shipped Captain graph with an isolated
prototype using real Chromium assets and synthetic snapshots at desktop and
phone widths, reversing version order. Give both arms the correct target.
Count activations from a selected dependent task to a worker session and
approval detail. Require fewer activations on both paths, the exact IDs,
no implicit decisions or writes, no horizontal page overflow and correct
handling of absent targets. Replay pending, failure, completion and delayed
frames. Require visible failed blockers and no stale rollback. Check graph
and parent/child navigation, keyboard access, model, usage and elapsed time,
including missing data and private specialist sessions. Measure mechanics
only. Human comprehension requires a separate study.
