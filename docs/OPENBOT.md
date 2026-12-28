# OpenBot source review

Reviewed [openbot.run](https://openbot.run/) and [revision 893930f](https://github.com/openbot-hub/openbot/tree/893930fc2e71df60ab8d1701a3d00f5b36caa422).
OpenBot is a local-first workspace for multiple agent runtimes. The repository
uses [PolyForm Noncommercial](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/LICENSE).
Treat it as a source-available design reference. We inspected source and
documentation without running their app or copying implementation code.
Feature presence gives us hypotheses. It does not establish higher performance.

## Candidates in priority order

1. **Questions in Needs you.** OpenBot's [attention queue](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/src/backend/agent/attention-queue.ts#L145-L210)
   puts questions, approvals and browser takeovers ahead of unread replies and failures.
   Argo already links approvals to a session. Add an explicit question record with
   its own answer action. An answer must never authorize a tool. Start with a
   prototype comparing today's approval badges and normal chat replies against
   one inbox grouping both. Counterbalance order across identical mixes of
   simultaneous projects, stale requests, reconnects and quoted questions.
   Measure time to the right decision, misses and accidental actions separately.
   Require zero wrong-session actions and zero duplicate resumes. Keep chat titles stable.
2. **Explain waits.** OpenBot [distinguishes queue reasons from active turns awaiting input](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/docs/architecture/agents.md#L2295-L2319).
   Argo has provider health hints, leases and a Captain graph. Derive labels
   such as “waiting for review”, “provider limited” and “blocked by task #2”
   from those records. Show a reset time only when known. Replay provider failures
   and A → B → C delegation with delayed, duplicate and out-of-order events.
   Compare correct blocker identification and premature completion with current
   generic statuses. A stale event must never wake a cancelled task.
3. **History references.** Their [handoff](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/src/backend/agent/handoff-history.ts#L105-L154)
   budgets recent messages, older excerpts and work steps separately. It
   points back to [search and read by ID, cursor or offset](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/src/backend/agent/history-tools.ts#L161-L184).
   Argo already keeps handoff summaries, verbatim facts and session-local
   turn-log references. [Test reading a reference](../benchmarks/README.md#history-read-probe)
   before adding a tool or paying for another supervisor. Any later tool
   must validate scope, reapply redaction, cap responses and flag missing evidence.
4. **Routine updates.** OpenBot [sends only new routine digests when the rest of the handoff is unchanged](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/src/backend/agent/handoff-history.ts).
   Compare resending a full briefing with incremental delivery on Argo daemon jobs.
   Measure context cost, missed corrections and repeated actions after dropped
   acknowledgements. Require complete recovery before reducing replay.

## What already overlaps

The [runtime catalog](https://github.com/openbot-hub/openbot/blob/893930fc2e71df60ab8d1701a3d00f5b36caa422/README.md#what-works)
includes local Claude Code, Codex, ACP and custom endpoints. Argo has
[external turns](OPERATIONS.md#external-turns), an [ACP preview](ACP.md),
[managed endpoints](CONNECTIONS.md), durable goals and project scopes.
A persistent external worker with its own conversation would extend these.
The presence of Claude Code does not establish direct subscription-token
access for other harnesses. Keep Argo's existing approval boundaries.
