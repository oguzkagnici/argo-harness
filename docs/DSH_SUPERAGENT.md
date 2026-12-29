# DeepSeek Superagent prototype review

Reviewed 2026-12-29 at [8c32a9d](https://github.com/deepseek-ai/dsh-superagent-prototype/tree/8c32a9dc5d72c033816c6a8110b37f40cf94fba4).
Source and test inspection only. The authors describe an MIT-licensed
research bundle for DeepSeek Harness, focused on one GitHub repository
and optional Feishu conversations. Its README distinguishes this release
from their internal system and article. No setup, account connection or
upstream performance evaluation was performed.

## The most useful distinction

A delivery, a conversation, a work item and an execution attempt have
different lifetimes. A retry of the same delivery should do nothing.
A new review comment should reach the existing work item. A fresh worker
may need to take over that item without losing the comment or posting a
second reply. A linked issue may inform the work without granting permission
to act. This is directly relevant to Argo even for a single local operator.

| Upstream mechanism | Argo today | Candidate and acceptance test |
| --- | --- | --- |
| [Intake](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/src/core/intake.ts) records trigger IDs and subscriptions by thread | [Generic hooks](../argo/server.py) enqueue goals. [Review lookup](../argo/reviews.py) reads individual public PRs and MRs. | Record verified source events separately from goals. Replay duplicate and out-of-order deliveries across restarts. Preserve every distinct event exactly once locally. |
| [Ownership and hand-back](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/src/core/part.ts) let a worker decline unrelated work and explain why | [Captain](../argo/captain.py) schedules dependencies. [Queue](../argo/daemon.py) checkpoints children and questions. | Give each follow-up one decision owner. Route unrelated requests back for triage. Test one owner per request, no lost inputs, no return loops and fewer coordinator calls on bursts. |
| [Context-only threads](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/src/core/intake.ts) and [resume policy](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/src/policy.ts) distinguish information from authorization | Tool approvals cover specific calls. A related thread is a separate source of information. | Label related inputs as evidence. Enforce scope before dispatch, recheck current permissions on resume and retain tool approval gates. Require zero actions from context alone, revoked access or human-stopped work. |
| [Background completion](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/src/executor/background.ts) distinguishes an idle turn from finished work | Argo parks parents in `waiting_children` and [monitors workers](../argo/monitor.py). | Test simultaneous last-child completion, pause and restart. Require one wake and no false completion. Keep Argo's parked-parent design to avoid consuming scarce slots. |
| [Panel](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/docs/005-panel.md) prioritizes attention, health and traceability | Desktop already has Needs you, worker status and the execution timeline. | Link a request to its original thread, decision reason, attempts and delivery status. Measure correct task selection and time to find the blocker against the current desktop. |

## Local probe and next experiment

At Argo 855059a a temporary FastAPI TestClient sent the same synthetic
payload `{"number":17,"action":"opened"}` to an authenticated webhook
with changing `X-GitHub-Delivery` headers. No real GitHub calls occurred.

| Step | Queued |
| --- | --- |
| First delivery A | Yes |
| A again while pending | No |
| Distinct delivery B with identical body while A pending | No |
| A again after claiming and completing its goal | Yes |

The generic hook uses normalized goal text plus trigger ID for active
deduplication. It has no source delivery contract. The probe illustrates
why a future connector needs an event record independent of active goals.
Two distinct deliveries can still legitimately share one goal.

Start with a local replay using synthetic GitHub and GitLab events.
Scope event identity to provider, connection and repository. Persist
event receipt and routing decisions atomically. Verify the source before
accepting IDs and use provider-specific event semantics for redeliveries.
Compare active-goal deduplication with stored event identity plus thread
ownership. Include collisions across repositories, simultaneous delivery,
edits, bot chatter, permission changes and a crash between routing and
execution. Score lost events, duplicate starts, unintended resumptions,
model calls and human notifications separately. Use no live writes.
Local deduplication alone cannot guarantee exactly-once external effects.

Defer automatic merging, repository-wide autonomous intake and hosted team
infrastructure. The [execution guide](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9d/docs/003-execution.md)
itself distinguishes agent instructions from enforced branch protection.
Keep Argo's independent provider choice, durable execution records and
explicit approvals. This review supplies design hypotheses only.
