# Projects and Captains

The [local workspace](gui/README.md) now supports milestone 1 and the first
[connection controls](CONNECTIONS.md) from milestone 2. [Public review links, reviewed model-generated
Captain graphs and a separate guest listener](OPERATIONS.md) are available.
Unattended dispatch, importing existing chats and shared control remain proposals.
See the [orchestration experiments](ROADMAP.md#capy-orchestration-experiments).

## Local project API

Use the existing server authorization. `POST /v1/projects` accepts
`{"name":"Argo release"}` and returns a generated ID and display name.
`GET /v1/projects` lists projects for the resolved workspace and the server's
read-only model and MCP inventory. Names are labels, never paths.

Pass `?project_id=<id>` on `POST /v1/agent`, `GET /v1/sessions`,
`GET /v1/sessions/{session_id}` and `GET /v1/approvals`. Follow-ups must
use an existing session in the selected scope. The UI uses an empty ID for
Standalone. Omitting the approval filter preserves the operator-wide inbox.
Project data lives under `<data_dir>/projects/<workspace hash>/<id>/`.
These filters do not grant or restrict operator permissions.
See [API tests](../tests/test_projects.py) and [browser checks](../tests/test_live_workspace.py).

## What to borrow

| Reference | Behavior | Argo proposal |
|---|---|---|
| [Claude Code Projects](https://code.claude.com/docs/en/claude-projects) (public beta) | One ongoing conversation answers questions, routes follow-ups to existing threads and launches independent sessions. Overview surfaces results, pull requests and blockers. | Start with one project conversation and a compact overview. Let the user open or steer any worker. |
| [Classic Claude Projects](https://support.claude.com/en/articles/9517075-what-are-projects) and [Claude Code memory](https://code.claude.com/docs/en/memory) | Classic projects group chats and knowledge. Claude Code supports repository instructions and persistent memory. | Allow a project to organize context and chats without starting an agent. |
| [Capy Captains](https://docs.capy.ai/captains) | A long-lived coordinator manages a crew, goals, issues and its own working notes. It groups completions and requests approval for larger budgets or crews. | Give the coordinator an explicit mandate, limits and evidence of completion. |
| [Claude Code agent teams](https://code.claude.com/docs/en/agent-teams) (experimental) | A lead distributes tasks to teammates with separate contexts and direct messaging. | Evaluate peer messages only when a task needs coordination beyond reports to the lead. |
| [T3 Code](SUBSCRIPTIONS.md#what-t3-code-and-oh-my-pi-contribute) | Separates provider instances, reconciles usage and checks worktree isolation before restore. | Identify the runtime and payer for each attempt. Recheck ownership before changing shared files. |

## A project in use

Create **Argo release**, select a repository and attach release criteria.
Existing standalone chats remain available. Starting from a chat should show
which instructions, files and messages will enter the project before copying them.

Enable one **Captain** for the release. Ask it to fix sign-in, add a regression
test and draft release notes. It starts independent work in isolated worktrees,
waiting on the fix where the test needs it. Asking “Which check failed?” reads
the latest evidence in place. “Also cover expired sessions” goes to the test
thread. A new docs task can start immediately within the approved limits.

| Thread | Execution | Repository | Needs you |
|---|---|---|---|
| Fix sign-in | Waiting for CI | PR open | Approve test environment |
| Regression tests | Waiting on fix | No PR | — |
| Release notes | Completed | Merge pending | Review diff |

The overview retains titles and links to evidence. A pending decision opens
the originating thread and exact paused action. A completed worker cannot
declare a merge. Only a linked GitHub or GitLab observation can establish
repository status. Show stale or unknown state when disconnected.

## Boundaries and recovery

- **Project** owns a stable ID, allowed roots, instructions, selected references,
  scoped memory and connection references. Begin with one local root. Authorize
  every read against the project and existing workspace policy. Record the
  context revision each worker received. Review changes before sharing edited
  context. Keep private transcripts and credentials out of shared context.
- **Captain** is an optional coordinator backed by durable goals. Persist the
  mandate, success checks, model choices, concurrency, budget and active thread
  IDs. Show the proposal before dispatch. Ask again before increasing limits.
  Pausing stops new dispatch and shows work still running. Cancellation targets
  named children and records confirmed stops and unresolved external effects.
- **Thread** keeps its own session, dependencies, payer and result artifacts.
  Persist the routing decision and task ID before dispatch. Reconcile existing
  children on restart. Group completion notifications without dropping any
  result. Block conflicting writes until a worktree or explicit handoff is ready.
- **Runtime** starts locally. Closing the UI can leave work running while the
  daemon and machine remain available. Show offline workers explicitly. Cloud
  execution requires a separate opt-in and a visible compute budget.

## Delivery order and checks

| Milestone | Scope | Evidence before promotion |
|---|---|---|
| 1 · GUI Phase 3 | Add a Settings entry, appearance and connection panels. Refine New Chat and the translucent sail without a background tile. Add a project picker, standalone chat and scoped history. | Replay desktop and mobile flows with keyboard, light and dark themes and reduced transparency. Switch projects during streaming. Require zero leaked drafts, events or search results. |
| 2 · Stages 1–4 | Group subscriptions, coding plans, API keys, local models and custom endpoints in Settings. Show provider-reported quota with source and timestamp, estimated usage separately and unknown limits explicitly. | Simulate stale quotas, exhaustion and account changes. Require zero unapproved changes to payer. Follow [subscription gates](SUBSCRIPTIONS.md#delivery-gates). |
| 3 · Stages 5–6 | Start with read-only GitHub PR and GitLab MR checks, project overview and a unified Needs you inbox. Keep merge permissions separate. | Replay duplicate and reordered events, changed head commits, lost approvals and revoked access. Measure time to find blocked work against Phase 2. |
| 4 · Stages 5–7 | Add the optional Captain and worker tree. Compare independent batches, metric optimization and disjoint builds. Start with two workers. | Label a fixed set of answer, reuse and spawn requests. Compare with always spawning and serial execution. Measure routing accuracy, duplicate work, verified outcomes, cost and p95 latency. Crash after dispatch and before recording completion. Require no repeated effects or budget overruns. |
| 5 · Stage 8 | Compare external runtimes including ACP (Agent Client Protocol) and provider SDKs. Add team access after per-user authorization, with separate viewer, contributor and owner rights. | Revoke access mid-stream and while a write is queued. Test cancellation, replay, attribution and isolation of personal connections. |
| 6 · GUI Phase 4 | Evaluate cloud workers, shared supervision, desktop packaging and device handoff. | Disconnect the client, expire a worker lease and resume on another device. Check for orphaned machines, duplicate work and unaccounted charges. |

## Separate experiments

- Compare model-directed context selection with deterministic pruning on the
  [recovery tasks](HARNESS_RECOVERY.md). Track retained evidence, corrections,
  token use and cross-project leakage before sharing more memory automatically.
- Measure local execution, sponsored free models, paid compute, team billing
  and private deployments separately. Estimate cost per verified outcome,
  including idle machines. These are options for evaluation. No prices or free
  allowances have been set.
- Profile startup, event processing and indexing before selecting a Rust
  migration candidate. Compare one component against the Python implementation
  using identical fixtures, memory measurements and distribution checks.

## Pi Roam and collaborative sessions

[Pi Roam](https://pi.dev/roam) is an open-source alpha. Its
[pinned server guide](https://github.com/earendil-works/pi/blob/0c50accd938800fe941538d0ba5caec73be183a5/apps/roam/README.md#session-workers)
describes a server per owner, session workers started on demand, permission
checks and idle shutdown. A shared session can involve multiple people and
agents. Capy's coordinator addresses the separate question of how to split
and supervise tasks. Both patterns could coexist in one Argo project.

**Hosting decision.** Prototype locally with two browser contexts and separate
identities. No paid hosting is necessary. A desktop or home server can serve
other devices while it stays reachable. Pi also offers optional Radius access
or a user-managed tunnel. Continuous remote work needs an always-on machine.
Defer a hosted relay and managed workers until access control is verified.
Exposing today's Argo server through a tunnel would give users operator access.

| Proposed increment | Check before remote use |
|---|---|
| Project invitations, per-session membership, viewer and contributor roles | Race revocation with reconnect, search and queued approvals. Require zero unauthorized reads, tool calls or billing actions. |
| Shared activity with author identity, comments and explicit handoff | Two users steer one thread. Replay out-of-order comments and competing decisions. Each effect has one authorized actor and payer. |
| Worker per active session with idle shutdown | Crash one worker and resume others. Measure isolation, wake latency and memory per idle session against today's daemon. |
| Connectors scoped to a project or session | Repeat a request after membership removal. Never inherit the owner's secrets or subscription implicitly. |

Viewer and commenter roles have a local preview. Broader sharing stays in Phase 4. Local provider management remains restricted
to the single operator. No Pi Roam service or hosted relay was deployed.
