# Current evidence and blind memory readers

Freeze after 8db5d36. Follow the [ranked pilot](ranked_protocol.md),
[Letta review](../docs/MOONSHIP.md#worker-collaboration) and Argo's
[specialist isolation](specialist_memory.py). These synthetic diagnostics
do not change retrieval, shared-note visibility or orchestration defaults.

Use fresh tool-free Evren DeepSeek V4.1 Flash calls, temperature zero,
reasoning disabled, 240 seconds per call, six seconds apart. No retries.
Stop on provider error or missing usage. At most 16 calls, 8 per screen,
320 completion tokens per call. Keep only structured allowlisted outputs
and usage. Don't pool these cases with previous trials.

## Current selection

Four new four-module logs, two where the historical peak falls outside
the current top two and two where the leader stays first. Vary revision
order, module and void records. Compare raw vs latest non-void revision
per module, reversing arm order within each stratum. Preserve source
order among survivors. Hold the prompt fixed. Compare against deterministic
ranking and independently declared expected triples. Score exact unordered
top two, correct order, invalid evidence, duplicates, tokens and estimated
cost. Consider a larger pilot only for an extra exact solution, no losses
or increased invalid evidence and at most 10% extra estimated cost.

## Shared memory

Two fresh histories, each split across two specialist publishers.
Compare full records, deterministic retention and a blind model selecting
source IDs. Reverse reader order on the second history. Synthesize before
revealing questions. Preserve current and immediately previous active
revisions, including equal-revision conflicts. Discard void records.
An independent reader gets only its arm's materialized notebook and
the questions. Check current value, previous value, cross-key comparison,
abstention on conflict and missing key, with exact source IDs. Include
model selection spend. Validate complete input partitions, out-of-group
isolation and invalid ID rejection. Measure evidence retention, stale
claims and cost as well as reader correctness. Expand only for a strict
gain in grounded answers with no regressions or extra stale answers and
no more than 10% extra total cost versus full records. Never promote a
lossy summary into the user's notebook.
