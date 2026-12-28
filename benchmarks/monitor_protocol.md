# Worker health, notifications and incremental indexing

Baseline 39d6606. Compare a 45-second age check on the existing end-of-poll
heartbeat with a workspace-specific worker pulse following
[Kubernetes leases](https://kubernetes.io/docs/concepts/architecture/leases/).
Use 15-second pulses. Replay no contact, fresh idle, a 90-second active
goal, lost contact, graceful exit, two workers, and a different workspace.
Require no busy-as-stale result when pulses continue, no other-workspace
signal, stale after three missed pulses, and correct due-to-start seconds.
Surface late polling separately. Never reclaim a goal from a UI signal.

Extend the [Paseo-inspired inbox](attention.py) with failed/interrupted
desktop runs following [GitHub's notification inbox](https://docs.github.com/en/subscriptions-and-notifications/managing-subscriptions-and-notifications-on-github/viewing-and-triaging-notifications/managing-notifications-from-your-inbox).
Compare reachability with the existing inbox. Replay repeated refresh,
dismissal, new failure, pending approval and question. Require one alert per
failed run, durable dismissal without changing the goal, no automatic
decision, exact navigation and no draft loss. Test both desktop themes.

Compare [SQLite FTS5 contentless-delete](https://sqlite.org/fts5.html#contentless_delete_tables)
against rebuilding the in-memory index. Use the existing 201-file replay
and five append/search cycles on a deterministic mixed archive. Require
at least 2x lower median append latency, identical literal hits and order,
and zero stale results after edit, deletion, project or redaction changes.
Retain bounded scanning and the compatibility path for older SQLite.
