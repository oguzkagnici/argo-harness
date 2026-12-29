# Edit transfer and file reliability

Baseline 5a0e369. Extend the [targeted comparison](targeted_protocol.md)
to both [Click regressions](click_protocol.md) unresolved by all previous
arms, help and sentinel. Use the confirmed failing parent snippet as
the common starting point instead of another model proposal. Include
the same request, original snippet and visible reproduction in every
arm. Withhold the changed upstream tests. Require the parent and upstream
controls before spending credits. Run in forward and reversed arm order.

Compare DeepSeek V4.1 Flash rewrite, DeepSeek targeted, Qwen3.8 Flash
Next targeted and DeepSeek diagnosis followed by Qwen targeted. No
assumption of model superiority. Qwen has a lower estimated output
rate in the [Evren comparison](live_routes.py). Test the separation
of diagnosis from application as in [Aider architect mode](https://aider.chat/2024/09/26/architect.html).
Use temperature zero, 1200 completion tokens per arm, split 300/900 for
the paired arm. At most 20 requests. Stop on transport or usage failure.
Count unusable responses as failures. Charge both calls to the paired
arm. Report original and repeated patches, invalid operations, visible
and combined results, tokens and estimated peak credits.

Require one additional issue resolved in both orders without losses
or at least 15% lower cost with an identical nonempty set of wins.
Compare targeting to rewriting and paired to both direct targeted
baselines. Require another independent sample before changing defaults.

For edit_file use [OpenCode's line-ending precedent](https://github.com/anomalyco/opencode/blob/f8ee2564c8028c2baa6be2c4d370fcc33894f106/packages/core/src/tool/plugin/edit.ts)
and [LSP versioned edits](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#textDocumentEdit).
Compare bytes on LF, CRLF and mixed files, multiline replacements,
overlapping matches, stale reads with unchanged timestamp, invalid UTF-8
and explicit replace-all. Require no mutation on rejection, no silent
normalization outside edits and successful edits after re-reading.
Keep exact edits available without a prior read.
