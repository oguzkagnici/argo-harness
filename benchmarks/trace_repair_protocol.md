# Matched traceback repair pilot

Freeze at 76dbf63. Following [SWE-agent](https://arxiv.org/abs/2405.15793)
measure tool use as well as resolution. Reuse the isolated
[more-itertools grader](iter_context.py) on four different historical
fixes. Each fresh Argo Agent receives three parent package files,
a brief task and the same raw Python frames in both arms. Extract
package frames from the failing parent pytest summary, formatted as
Python traceback lines. No test files or execution feedback in the
workspace. The treatment appends only the first two local definition
locations from trace-locations. No inference from reference patches.

| Fix | Behavior | Trace |
| --- | --- | --- |
| f51a53b | Interleave zero inputs | Parent |
| 0e6acdf | Negative chunk size error | Parent |
| edb3346 | Reverse empty numeric range | Parent shifted by 100000 lines |
| 7847d43 | Propagate iterator TypeError | None |

Validate parent fails and fixed source passes both visible and upstream
class checks. Alternate order by case, starting with baseline. Use
Evren DeepSeek V4.1 Flash, temperature zero, isolated state, four agent
steps plus at most one final summary, 800 completion tokens per call,
240 s per call, no provider retries. Allow only read_file (100 lines
per call), grep_files and edit_file. Stop the block on provider error or
missing usage. Grade the actual final workspace in read-only bwrap.
Reject edits outside more.py. Save counts and fingerprints, never patches.

Report solved pairs, reads, reads missing the changed parent function,
grep calls, edits, tokens, estimated peak CR and latency. A read outside
the labeled function can be useful. Keep the absent pair as a noise
control. Require at least one additional solved traced case without
regressions, no more off-target reads or total reads and no more than
10% extra estimated cost on the three traced pairs to justify independent
replication. Never enable automatic context changes from this pilot alone.

## Order sensitivity

The sole traced gain in the first block was chunked. Before rerunning,
freeze one additional baseline-first pair on that case, using identical
settings, fresh workspaces and the same checks. Count a repeated gain
only if the hinted run again solves and baseline fails without extra
reads or over 10% higher cost. Score separately. This selected-case
check cannot substitute for independent replication.
