# Moonship, swarm coordination and runtime choices

Reviewed 2026-12-30 against the [product page](https://bgnresearch.com/moonship/),
[desktop film](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/film/need.webp), [light](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/images/chat-light.png)
and [dark](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/images/hero-dark.png) views, design records and source
at [0632d30](https://github.com/burakgon/moonship/tree/0632d301687bb0dcc786db5a68661a574e71e8c6).
This is a source and visual review. No Moonship binary or live account
was exercised. Its [AGPL-3.0-only license](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/LICENSE) matters. Implement
our own behavior and assets independently.

## Desktop attention

Moonship's [list](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/agents.md) separates identity, attention and
activity. A project groups agents. A named conversation keeps its name.
The second line can say what needs answering, what finished while away,
or why it failed. Ordinary activity is available on hover. Blue rings
indicate work, amber questions require action, green checks mean unseen
completion, and red marks indicate failure. A quiet age replaces activity.
A background shell can outlive a finished turn. Command-J visits waiting
agents. [Manual unread](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/crates/moonship/src/app/sidebar/unread.rs)
and [one row per schedule](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/crates/moonship/src/app/sidebar/task_lines.rs)
are distinct from run state.

The light desktop uses a pale continuous surround, a brighter central
conversation and restrained selection fills. The dark view keeps the
same geometry. A narrow changes pane gives the conversation more space
than either rail. Color concentrates on decisions, edits and outcomes.
Keep Argo's ship, navy accent, warm white and ash themes. Avoid moving
titles, decorative counters on every row or transfer of mobile controls.

[Argo today](../argo/ui/workspace.js) already has stable titles, project
scope, request previews on hover/focus, pending counts and exact request
navigation. The session list can show a local running turn, stop reason
or review state. The [monitor endpoint](../argo/server.py) exposes the
latest task and cumulative tool counts. Neither establishes the last
successful action or that a remote worker is still alive.

**First comparison.** Keep row height and order fixed. Compare current
rows with one bounded secondary line, for example “Waiting · Review edit”,
“Failed · Tests”, “Running · Reading files” or “Done · 3 files changed”.
Use counts only when backed by the corresponding event. A pending
decision wins over failure, current work, unseen result and age. Keep
review state separate. Provide details on focus as well as hover, with
text and shape alongside color. Check shortcut conflicts before choosing
a key. Jump to the next pending ID, never answer it automatically.

Use [structured signals](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/adr/0004-status-from-protocols-and-hooks-never-the-screen.md).
Moonship prefers explicit terminal reports, then hooks, then labelled
inference, with a narrow trust-prompt exception. Argo can use its own
events directly. Whitelist activity labels, omit raw arguments, paths,
logs and model summaries. Key by project, session and run. Invalidate
late events on restart. Keep read receipts distinct from approvals.
Recheck stale requests on selection.

Replay 30 sessions across two projects with duplicate titles, simultaneous
questions, stale pulses, background completion, a failed tool followed
by recovery, restart and a deleted request. Require zero wrong targets,
leaks or focus losses at compact and wide desktop sizes. Counterbalance
the two layouts with people. Measure time to open the right request,
wrong selections and accuracy identifying the last completed action.
Require faster median navigation with no accuracy loss before adoption.

## Claude connection

* [Sign-in](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/crates/moonship/src/core/signing.rs) invokes the installed
  agent's login in its profile environment. Claude uses `claude auth login`.
  [Profiles](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/crates/moonship/src/profiles.rs) can select different
  CLAUDE_CONFIG_DIR homes. [Remote setup](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/adr/0070-an-accounts-settings-go-to-another-computer-and-its-login-never-does.md)
  signs in separately on each computer.
* [Chat](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/crates/moonship/src/chat/drive/claude.rs) starts Claude Code
  in print mode with bidirectional stream-json, partial messages and
  permission requests over stdio. It can resume a known session or fork
  at a message. Its optional full-access capability is unnecessary here.
  The CLI owns inference and tools. This path does not turn a Claude
  subscription into a general-purpose model credential for Argo.
* [Usage](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/crates/moonship/src/usage/claude.rs) starts a separate
  nonpersistent process with settings and MCP loading restricted, sends
  initialize and get_usage control requests without a user prompt, and
  distinguishes missing sign-in, unsupported versions and plan windows.
  This is version-sensitive implementation evidence. It guarantees
  neither available balance nor how a particular account will be charged.
* [Switching accounts](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/adr/0083-all-of-a-conversation-goes-on-under-another-account-as-a-copy.md)
  copies a conversation and tracks its successor. That creates a data
  boundary. Defer automatic switching, cross-account history transfer
  and unattended retries. Prefer a visible pause and explicit resume.

[Argo's external turn](../argo/external.py) already checks auth on request
and runs a one-shot CLI with tools disabled. Preserve that default.
First test a read-only capability probe against scripted CLI versions,
including missing binaries, unsupported requests, malformed windows,
timeouts, plan vs API key and stale observations. Require zero prompts,
no retained identity or credentials, and unknown on ambiguity. Separately
test streaming, cancellation and request-ID matching before allowing
persistent sessions. Never replay a potentially executed tool on reconnect.

## More to borrow

| Idea | Argo experiment and evidence required |
|---|---|
| [Separate UI, Core and Keeper](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/adr/0005-keeper-holds-terminals-core-and-keeper-hand-off.md) | Extend daemon recovery tests with a [survival matrix](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/survives.md) for window exit, process death and upgrade. Check draft, queued text, pending decision and executed side effect separately. A surviving UI connection proves little about tool completion. |
| [Compare isolated attempts](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/projects.md) | Give two workers the same repair on clean worktrees. Compare tests, diff and total cost against one worker at equal total budget. Require explicit selection and preserve dirty work. |
| [Checkpoints](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/adr/0031-a-chats-turns-are-kept-as-checkpoints-in-gits-own-store.md) | Preview file diffs before restoring. Verify untracked files and unrelated edits survive. A Git restore cannot undo an external action. |
| [Interactive answers](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/chat.md) | Start with a trusted renderer for typed test results and worker timings linked to source events. Measure error localization against plain tool output. Avoid executing model-supplied HTML. |

## Worker collaboration

[Letta](https://www.letta.com/blog/studying-swarm-architectures/)
compared SwarmChat, DSH SuperAgent and Letta Code Dynamic Workflows with
the same model across roles within each run. Six-hour vLLM optimization
favored the message board across models. Changing harness moved Opus
mean speedup from 12.6% to 42.3%. On FrontierMemory, a separate agent
used synthesized memory on new tasks. Gemini achieved 57.8% at $32
with the board and 66.7% at $65 with dynamic workflows. Those costs differ.
The article reports workers sharing failed hypotheses and spotting bugs
early, plus workflow scripts missing entire input partitions. Harness,
persistence, coordination and budget vary together. The results do not
isolate messaging or predict Argo's performance.

1. Start with identical independent and interdependent repairs. Compare a
   single worker, coordinator-only pair and the same pair with a bounded
   project-local evidence feed. Within paired arms hold model, tools,
   task order distribution, aggregate spend, wall deadline and worker
   count fixed. Rotate arm order across seeds.
2. Permit one short finding, failed hypothesis or blocker per worker per
   stage, with evidence ID and expiry. Treat it as untrusted data. Deliver
   at existing checkpoints without waking agents. Compare hidden passes,
   duplicated tool calls, regressions, time, message tokens and cost per
   solved task. Reject cross-project delivery and stale evidence.
3. For memory synthesis compare fixed partitions with a validated workflow
   manifest. Require full trajectory coverage, deduplicate IDs, then give
   a fresh reader only the resulting memory and held-out questions.
   Measure recall, contradictory claims and token cost. Defer generated
   executable workflows until a simpler plan shows value.

## Runtime decision

Moonship's [Rust rationale](https://github.com/burakgon/moonship/blob/0632d301687bb0dcc786db5a68661a574e71e8c6/docs/adr/0001-rust-and-the-os-only.md)
targets binary size, native platform drawing, terminal throughput and
process ownership. Argo's desktop uses web rendering and a Python
harness. Rust could improve predictable CPU throughput, memory layout
and packaging of a standalone local service. It cannot remove provider
latency, quotas or redundant disk work. A second runtime adds interface,
build, signing and platform costs. A rewrite also risks changing event
ordering, approval recovery and benchmark comparability.

First measure [sidebar history cost](../benchmarks/README.md#sidebar-history-cost).
Prototype scoped incremental summaries in Python with rebuild on truncation,
replacement or invalidation. Verify equality under concurrent append,
project switch and restart. Profile cold startup, warm p95, CPU and peak
RSS on target desktops. Only if the optimized path still misses an agreed
budget should a Rust component compete on identical traces. Require a
material end-to-end win, equivalent recovery and disclosure behavior,
and reproducible installation on supported platforms. Keep the Python
harness and existing desktop for now.
