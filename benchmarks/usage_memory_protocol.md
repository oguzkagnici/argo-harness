# Desktop usage and memory changes

Baseline feaeb29. Follow [OpenTelemetry GenAI spans](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/)
for distinct provider and model attribution. Compare a project dashboard
against Argo's per-session usage inspector and a hand-computed ledger.
Use two billed sessions, an empty session, repeated usage IDs inside and
across transcripts, a fallback, a legacy response and a missing price.
Require exact token totals by session, provider and model, no fabricated
provider or complete cost for unknown usage, and no cross-project data.
Compare number of session detail opens required to see both sessions.

For the [Hermes One memory browser](../docs/gui/REFERENCES.md#hermes-one-and-desktop-density)
use [SQLite write transactions](https://sqlite.org/lang_transaction.html)
and conditional revisions following [If-Match](https://www.rfc-editor.org/rfc/rfc9110#section-13.1.1).
Compare desktop actions with the read-only inspector and verify results
through the existing MemoryStore. Require edit, undo, archive and restore,
intact original provenance, current hashes, invalidated stale vectors and
zero writes on stale edits, wrong scopes, inactive generations, superseded
or clipped notes, duplicate restores and unauthorized clients. Keep one
inverse edit only in the open dialog. Test real desktop interactions at
960 and 1360 px and verify stale undo fails.
