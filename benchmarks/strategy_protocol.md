# Orchestration, calendar and archive gates

Baseline 2e48a76. Extend the [Captain comparison](captain_pairs.py) and
[parallelization and orchestrator patterns](https://www.anthropic.com/engineering/building-effective-agents).
Use three synthetic release audits, rotating single, parallel and supervised
order so each runs first once. Require exact current counts for A and B
and their total. Single sees both logs. Parallel extracts separately with
deterministic addition. Supervised uses fresh parallel calls then a model
reviewer with both logs and proposals. Fixed decomposition isolates synthesis.
Run Evren DeepSeek V4.1 Flash at temperature zero, no retries, at most 18 calls.
Allow 900 completion tokens per strategy per task split evenly across calls.
Reject above 3000 measured total tokens or 0.008 estimated peak CR per arm
using the [existing rates](live_routes.py). Record elapsed time, usage,
incomplete responses and correctness. Never promote on three tasks.

Daily schedules follow local time. Use [RFC 5545 section 3.3.10](https://www.rfc-editor.org/rfc/rfc5545#section-3.3.10)
for missing times and section 3.3.5 for ambiguous times. Skip gaps, choose
the first occurrence, never enqueue twice after a restart. Check US and
European DST, a half-hour shift and late catch-up with the real queue.

Extend the [archive replay](incremental_archive.py) to 100 replacements
at fixed corpus size. Require literal parity, no stale matches and final
SQLite page allocation below twice initial size before considering expansion.
Record latency and peak process RSS. Do not change limits on a single fixture.

## Follow-up after initial allocation miss

Compare [SQLite full auto-vacuum](https://sqlite.org/pragma.html#pragma_auto_vacuum)
on a fresh in-memory database with the default. Require both 100 and 400
replacement runs under 2× final page allocation, median replacement latency
within 20% of baseline, and unchanged hit checks. Count process RSS separately
because allocator retention can obscure page reductions. Keep existing caps.
