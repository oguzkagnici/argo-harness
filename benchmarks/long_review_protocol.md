# Long worktree assignments

Baseline 4a50c42. Follow [Lost in the Middle](https://arxiv.org/abs/2307.03172)
for position controls, [IFEval](https://arxiv.org/abs/2311.07911) for
verifiable requirements and the [reviewer pilot](reviewer_context_protocol.md)
for strict single-call verdicts. This tests truncation on ordinary long
assignments, not model context-window limits.

Freeze three fresh Python diffs. For each, define two plausible contracts
that require opposite verdicts for the identical implementation. Verify
labels from private examples. Move the single distinguishing requirement
between the start, middle and end of a task longer than 1,800 characters.
Keep other paragraphs, diff, review instructions and tool access (none)
fixed. Include an Acceptance criteria line, a must statement and an
unmarked prose constraint. Do not expose labels or private checks.

Compare the deployed 800-character prefix, full task, and an experimental
800-character selection. Keep the opening line, then whole lines with
explicit acceptance labels or must/shall language in source order. Fall
back to the prefix if no marker fits. Reuse each byte-identical prompt
once per model, including when truncation hides the difference between
opposite labels. Randomize unique prompts with seed 428, alternate model
order. Report unique calls separately from the 108 replay cells. Correct
pairs require passing the valid patch and rejecting its counterpart.
Report exact accuracy by position, false approvals and rejections, lost
requirements, invalid verdicts, errors, median latency, tokens and estimated
peak credits. No inference of independent trials or confidence intervals.

Evren DeepSeek V4.1 Flash and Qwen3.8 Flash Next, temperature zero,
reasoning disabled, 256 output tokens, 60s timeout, no retries, one call
at a time at least six seconds apart. Stop on consecutive 429s. Reserve
5,000 input tokens plus the output cap per call using the higher
[peak rates](live_routes.py), at most 66 unique requests and 0.46 CR
estimated. Include all failures as misses. No spending guarantee.

Advance the lowest-token alternative retaining all constraints if both
models improve accuracy and paired correctness over prefix, neither
increases false approvals or loses early accuracy, all calls return usage
and each model stays within 3x baseline tokens. Require a subsequent
worktree integration comparison before changing runtime behavior.

## Worktree transfer check

Before the live comparison finishes, exercise the delivery path offline.
If full assignments advance, the production candidate is a 2,048-character
prefix, the next power of two covering the longest experimental input
(1,945 characters). This bounds extra task text at 1,248 characters per
review. No claim about optimal cutoffs or preserving longer tasks.

Use an actual temporary Git diff and the worktree review method. A
scripted model records delivery of a required sentence and returns a
fixed negative verdict. Compare original and candidate in separate
checkouts. Test an already short assignment, three positions on an
unseen assignment of about 2,000 characters, the exact cap and an
oversized task. Require byte-identical short task delivery, all three
in-range positions, a bounded prefix on overflow, a real diff and no
expanded reviewer tools. This check measures transport only. No model
performance is inferred from the scripted verdict. Change production
only if both live and integration gates pass.
