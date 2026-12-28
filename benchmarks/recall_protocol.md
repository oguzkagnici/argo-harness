# Desktop recall protocol

Baseline 5639337. [Hermes One](../docs/gui/REFERENCES.md#hermes-one-and-desktop-density)
suggests full-text search and memory inspection. Compare a bounded scan
of source files following [ripgrep](https://github.com/BurntSushi/ripgrep)
with Quick Switch on 44 sessions. Use five distinct title, user, assistant,
tool and old-session clues, one query each, three passes. Require higher
top-five recall, median below 250 ms on this small local fixture, and zero
hits from another project, deleted sessions, hidden fields or credentials.
Report skipped data. No persistent index until larger replays justify one.

Use [SQLite read-only URIs](https://sqlite.org/uri.html) and existing
Argo supersession links. Compare fields visible in the first CLI list with
one inspector load on three superseded and three current notes. Require
three correct old → new links with source references, zero false links,
unchanged contents and access counters, and no unrelated project data.
Measure information availability only. Human identification time needs a
separate study. Test desktop keyboard access, scope, safe rendering, old
session navigation and stale responses at 960 and 1360 px.

## Scale follow-up

Before recommending a larger archive strategy, time three direct scans of
200 sessions at about 1 and 8 MiB total. Place a single clue in the oldest
file. Then try 201 files to verify the scope limit is reported explicitly.
Use synthetic tool results and no provider. If the median reaches 250 ms
or the oldest session is omitted, schedule an FTS comparison before
increasing the limits. This diagnostic does not change the small replay gate.
