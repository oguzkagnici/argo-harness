# Earlier feedback and peer scheduling

Freeze at 6bdd78b. These are small engineering screens. Keep defaults
unchanged. Use fresh DeepSeek V4.1 Flash contexts on Evren, temperature
zero, no retries, 240 seconds per model call, six seconds between calls.
Stop live work on provider error, missing usage or inconclusive grading.
No raw model replies, credentials or generated code in results.

## Feedback

Following [label probes](contract_protocol.md) and
[SWE-agent](https://arxiv.org/abs/2405.15793), change to three ASCII digits,
a new example and a 777 boundary defect. Repeat the single and coupled
layout in order single manual, single automatic, coupled automatic,
coupled manual. One public bundle per worker (example, ASCII before
uppercasing, boundary, type). Manual uses check_example. Automatic also
triggers on first successful caller edit. Both charge that same single
bundle, subsequent calls report exhaustion. Don't block edits on a failed
probe. Keep four tool rounds plus optional final summary, 20 calls maximum.
Check parent, reference and case-folding mutant offline. Measure hidden
passes, feedback step, following edits, sandbox cost and estimated model
cost. Require a net gain without losses and at most 10% higher model
cost before expanding.

## Scheduling

Following [Letta](../docs/MOONSHIP.md#worker-collaboration) and
[replay](peer_evidence.py), assign two isolated tool-free model workers
one check apiece. A deterministic coordinator scores the union. Both
see the same shuffled synthetic release log. Select the two modules
with highest latest valid risk. Each reports one module and count.
Rotate three arms over three cases (18 calls, at most 160 completion
tokens each). Coordinator-only workers choose independently. Static
workers split A/B versus C/D. Peer workers receive one allowlisted
completed module ID at the second worker's checkpoint. No shared history.
Include a balanced split and both directions of skew. Score exact pairs,
duplicates, invalid reports, tokens and cost. Require a gain over both
alternatives with no task losses and at most 10% extra spend vs either
for a larger trial. This tests interdependent selection, not code repair.

## Desktop and accounts

Use [Moonship](../docs/MOONSHIP.md) as precedent. Compare inbox navigation
with one keyboard gesture at a time, requiring exact project and request
identity, draft preservation, no automatic answers and stale-ID rejection.
Compare unknown CLI allowance against synthetic control streams. Require
zero prompts, no identity output, fail closed on unsupported, stale,
malformed or ambiguous responses. Keep usage discovery opt-in.
