# Live matched routing pilot

Follow the [offline gate](matched_routes_protocol.md) and
[RouteLLM](https://arxiv.org/abs/2406.18665). Test model selection separately
from outage fallback. One Evren endpoint, DeepSeek V4.1 Flash (D) and
Qwen3.8 Flash Next (Q). Score fixed D, fixed Q and Argo's review preference
(D primary, Q for review) from the same paired outcomes. No fallback or
resampling. This estimates first-choice performance on a fixed workload,
without measuring concurrent contention or end-to-end agent completion.

Freeze BFCL v4 base 100, 104, 139, 144 turn two from the pinned reference
history. Require a nonempty exact ordered prefix of the expected calls on
the first response, with parsed arguments. Do not execute proposed calls.
Interleave pagination good, pagination bad, cache good and cache bad diffs
from reviewer_router in that order. Require an unambiguous PASS or FAIL
on the supplied patch. Alternate DQ and QD within each family. Use the
actual second request or a review prompt beginning with Review for selection.
Count failures, missing outputs and timeouts as misses out of eight.
No retries. Temperature zero, reasoning disabled, 512 output tokens,
60 seconds per call. Pace sequentially at least 12 seconds between starts.

Equal modeled ceiling of 0.10 Evren CR per policy. Reserve eight calls at
8,000 input tokens and 512 output tokens, using the higher output rate
and twice the catalog rates for peak hours. Bound serialized payloads
conservatively in bytes and check actual usage. These are estimates,
not enforceable account billing limits. Price both arms at the same peak
rate without cache discounts. Report unknown usage explicitly. Exclude
incomplete pairs from savings claims. Record only scores, IDs, usage and
timing. Advance to a larger held-out trial only if the rule matches or
beats both fixed scores, costs less than the best fixed arm at that score
and has complete usage. No default changes from this pilot.

## Separate cache control

During fixture inspection after launch, the legacy cache negative was
found to add only a comment naming the bug. Retain the frozen primary
run. Before the additional pair, verify a new patch replacing str(value)
with an f-string against visible and hidden tests. It must still conflate
integer and string keys. Check that the positive passes both. Compare the
two models on the new negative once each in QD order with identical settings
after the primary run. Report the effect of substituting this pair separately.
This is an exploratory sensitivity check, excluded from the primary gate.
