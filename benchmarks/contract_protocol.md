# Label verification and worker evidence

Freeze after 7d011af. The two missed label tasks shared one final file
digest. Prior grades cannot distinguish failed assertions. Use these as
selected diagnostic cases only. Follow [SWE-agent](https://arxiv.org/abs/2405.15793)
and [Argo's repair controls](paired_helpers_protocol.md) for tool and grader isolation.

## Verification

Compare fresh bin_single baseline, bin_single probes, bin_coupled probes,
bin_coupled baseline in that order. Keep prompts, limits, worker and
model fixed. Change only check_example's description and feedback, adding
public examples for ASCII before case conversion, boundary and type. Use
different inputs from hidden grading. Record each probe category and
separately grade invalid formats, non-ASCII letters, digits, nonstrings,
valid inputs, strict helper and delegation offline after the turn. Keep
the original hidden suite authoritative. Compare fingerprints against
both prior results. Only transfer diagnostic attribution on an exact
file match under the same grader. Save no generated source or raw replies.

Before spending check references and a normalize-before-validation
mutant that passes the visible test. Use at most 20 calls including final
summaries. Stop on first provider, usage or inconclusive grading error.
No retries. Require an extra hidden solution, no regressions, no more
unnecessary helper changes and at most 10% extra estimated spend for a
larger trial. No production changes.

## Peer evidence

Following [Letta](https://www.letta.com/blog/studying-swarm-architectures/),
test sharing at a fixed checkpoint before a model trial. Use deterministic
workers and real sandboxed contract checks. One worker probes the validator,
another tests the parser. Compare a coordinator receiving both reports
only at the end with the same workers allowed to see one peer observation
before their second check. Hold the total probe budget and initial
selection fixed. Measure duplicated probes, distinct coverage and detected
faults on independent and shared defects and clean controls. Include a
single sequential schedule with the same total budget. Require no lost
detections or false alarms and lower duplication to consider live follow-up.
Reject stale, foreign, repeated and unrecognized observations. No free text,
commands or durable memory writes. This tests scheduling, not reasoning.
