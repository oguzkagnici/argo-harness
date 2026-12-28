# Archive search and dependency paths

Baseline 6cf2849. Compare the [SQLite FTS5 trigram tokenizer](https://sqlite.org/fts5.html#the_trigram_tokenizer)
with the [direct scan](recall_protocol.md). Use 201 sessions with about 8 MiB
of tool data, place a unique clue in the oldest session. Measure the default
200-file scan and compare equal coverage (500-file cap, same 16 MiB limit)
for a direct scan, cold build, five warm searches and an append. Record
database size. Require identical results at equal coverage, warm median
under 250 ms and at least twice as fast as scanning, cold below 5 s,
zero stale or unauthorized hits after edits, deletion, project and
redaction changes. Only offer explicit opt-in. Keep default costs unchanged.

Use [GitHub Actions dependency graphs](https://docs.github.com/en/actions/monitoring-and-troubleshooting-workflows/monitoring-workflows/using-the-visualization-graph)
and [Mermaid flowcharts](https://mermaid.js.org/syntax/flowchart.html) as
precedents. Measure goal opens from a downstream task to an upstream
failure via dependency links on a branching graph, excluding sidebar
shortcuts. Require fewer opens, two distinct live causes, deduplication of
a shared cause, no resolved causes, no writes, correct update after
recovery and no overflow at 960/1360 in light and dark. Preserve direct
links and existing keyboard controls.
