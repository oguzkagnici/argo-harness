# Traceback navigation

Baseline 7bac1ee. Use [Python traceback frames](https://docs.python.org/3/library/traceback.html#traceback.FrameSummary)
as location evidence alongside the [separate location hints](navigation_protocol.md#separate-location-hints).
Freeze the [12 issues and parent-tree labels](traceback_cases.json)
before ranking. Manually selected from Pallets changelogs for named
frames plus two no-frame controls. Include existing functions changed
or removed, not newly introduced symbols. Use the issue context digest
check. Neither execute issue material nor open paths from reports.

Keep four title BM25 source results. Give both arms two additional
definition locations in 256 UTF-8 bytes. Baseline takes BM25 ranks
five and six. Primary tries named Python frames from the opening post
in reverse order, then fills from the same lexical candidates. Require
the exact package and module path suffix, function name and containing
line. If the line is stale, accept only a unique name within that
module. Skip ambiguous stale names. Record exact-only as an ablation.

Test a synthetic 100000-line shift, all frames remapped to an unrelated
package and no frames. Require unchanged lexical output for absent and
external frames, no incorrect remapping of shifted resolved frames,
no source displacement, no lost baseline target locations, at least
two more complete location sets and no increase in aggregate non-target
hints before considering an opt-in navigation feature. No model calls.
These are leads for reading code, not repair outcomes. Trace presence
is deliberately enriched so rates cannot predict general usage.
