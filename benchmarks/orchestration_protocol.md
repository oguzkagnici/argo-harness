# Paired orchestration screens

Baseline 26e2bc2. Publish the design before measurement. These are small
engineering screens. A pass warrants replication before any default changes.

## Captain

Following the [Capy comparison](../docs/PROJECTS.md) and
[Anthropic's parallelization pattern](https://www.anthropic.com/engineering/building-effective-agents),
use four paired synthetic repository reviews, alternating serial first and
parallel first. Seed 361. Ask Captain.propose for independent checks A and B
and a dependent synthesis. Review the shape automatically and reject mismatches.
Charge the same shared plan's latency and usage to each arm. Use isolated real
Captain queues, one or two workers and one tool-free model turn per node.
Each check extracts the latest failing count from a fixture with an earlier
value. Synthesis adds both counts from the queue excerpts. Require all three
exact numeric answers, no missing usage or errors, at most 768 completion
tokens per call and 4096 reported tokens per arm including planning.
Compare median paired elapsed reduction including planning. Require at least
15%, no loss of correct tasks and at most 10% extra aggregate tokens.

## Supervisor

Following [LongMemEval](https://github.com/xiaowu0162/LongMemEval) and the
[previous handovers](continuity_protocol.md), use 12 fresh cases (seed 362)
with controlled briefings. Compare direct excerpts against optional lookup
and a helper returning a verbatim latest user quote with turn ID. Rotate
the three arms. Allow one search by service and count the helper or tool
turn within 768 completion tokens (384+384 for two turns) and 2048 reported
tokens per arm. Score exact answers including UNKNOWN. Require no losses
on corrections or absent facts, at least equal overall accuracy and 20%
fewer aggregate tokens than direct excerpts. Track lookup frequency.
Use Evren DeepSeek V4.1 Flash for both screens. Count incomplete responses
as misses and disqualify incomplete comparisons. Never retry live cases.

## Managed fallback

Following the [circuit breaker control](continuity_protocol.md), replay
bursts of four concurrent calls at 0, 1, 31 and 32 seconds against a mock
primary and healthy alternate. Compare primary alone with explicit fallback
under healthy service, 429, 503 and 401 in the first burst. Record success,
attempts and alternate use. Require improved completion under limits, no
additional healthy-path requests, no direct fallback on authentication or
server errors and at most one primary recovery probe during the first
post-cooldown burst. Check that the primary resumes and reservations clear.

### Follow-up after the first burst replay

At t=31 the 503 circuit admitted one probe but the 429 cooldown let four
requests return together. Following the same circuit breaker reference,
compare production with an isolated simulation of a local single probe
after Retry-After. Use the same timeline and both fallback settings. Test
both recovery at 31 and a repeated 429 burst there. Only consider a
change if it reduces repeated 429 attempts, never loses a successful call
and never adds alternate traffic on clean recovery. Keep the alternate
healthy. This does not model multiple processes or cross-model pools.

### Single-search follow-up

The optional arm repeatedly returned tool calls that failed the one-search
contract. The main run recorded stop reasons but no rejected call counts.
A separate diagnostic (seed 363, first case only, 501 tokens) requested both
the service and the port. Following [OpenAI tool guidance](https://platform.openai.com/docs/guides/function-calling),
compare the original prompt with explicitly describing the one-call limit.
Use four new paired cases (seed 364, first four, one per category), alternating
order, same single-search tool and 384+384 limits. Record call counts before
validation. Require four correct final answers, fewer rejected calls and at
most 2048 reported tokens per case to justify a larger replication. No
automatic retries or changes to the original comparison.
