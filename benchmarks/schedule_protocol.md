# Scheduler reliability and desktop controls

Baseline f79f111. Use [SQLite atomic commits](https://sqlite.org/atomiccommit.html),
[APScheduler coalescing](https://apscheduler.readthedocs.io/en/master/userguide.html#controlling-how-jobs-are-queued-from-schedules)
and [Kubernetes scheduled timestamps](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
to compare the daemon's wall-clock minute key with one key per scheduled
occurrence and a single transaction for enqueue plus advancement.

Replay fixed timestamps in temporary SQLite databases. Terminate a child
process before the trigger update, reopen across a minute boundary, and
require one goal. Check two 30-second intervals in a minute, a completed
occurrence replayed by a stale worker, and a late poll after downtime.
Require two distinct on-time goals, no stale duplicate, one catch-up and
retained interval phase. A pending approval must stay pending. Check the
queue boundary only. External tool effects require separate crash tests.

For [Hermes-inspired desktop schedules](../docs/gui/REFERENCES.md#hermes-one-and-desktop-density),
compare the CLI-only creation path with local desktop creation, pause,
resume, status history and removal. Require no silent replacements or
automatic approvals, workspace isolation and unchanged read-only tool
restrictions after removal. Check 960 light and 1360 dark with a local
fixture, including failed-run navigation. No live scheduled work.
