# Targeted edits, repeat detection and escalation

Baseline e95192a. Follow [Aider edit formats](https://aider.chat/docs/more/edit-formats.html)
and [OpenCode's identical edit guard](https://github.com/anomalyco/opencode/blob/f8ee2564c8028c2baa6be2c4d370fcc33894f106/packages/core/src/tool/plugin/edit.ts#L310-L314).
Reuse the [diagnostic replay](diagnostic_protocol.md) controls and its three
issues. Generate a fresh selected-context proposal per issue. Only a visible
pytest failure qualifies. Give both arms the exact same failed method map,
task, edit summary and bounded visible trace. Compare full replacement with
at most eight sequential unique search-and-replace operations against the
failed map. Reject malformed, out-of-scope, absent or ambiguous edits as
failures. Record repeats of the starting patch before grading. Grade every
applicable patch even on a repeat to check whether skipping would lose wins.

Evren DeepSeek V4.1 Flash at temperature zero. Run both orders, 1200
completion tokens per call, 15 requests maximum, no provider retries.
Stop on transport failure or missing usage. Report seed costs separately.
Require all three pairs, no lost issue in either order and either one new
issue solved in both orders or at least 15% lower estimated retry cost
with at least one issue solved consistently. Only both test suites count.
For an offline escalation comparison, start with the first full rewrite.
Only if it exactly repeats the failed proposal compare a second rewrite
with switching to targeted editing, using the reversed-order samples.
Require a net gain with no extra estimated cost. No default routing change
without independent replication.

Separately replay identical edit_file calls on LF and CRLF files, a
replace-all and a real edit followed by reversal. Require no writes, mtime
changes or file_written events on identical edits, explicit no-change
feedback and both real edits preserved. Limit the runtime change to
identical substitutions. A previous failure digest alone cannot establish
that the workspace, test inputs and environment have stayed the same.
