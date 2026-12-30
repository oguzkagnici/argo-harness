# Argo workspace

Argo is a desktop application. Design and evaluate changes in resizable
desktop windows with keyboard and pointer input.

## Local chat, projects and supervision

Run `argo serve --host 127.0.0.1 --port 3000 --approvals all` and visit
`/ui`. Configure a server API key for access control. All clients share one
operator workspace. The page keeps credentials in memory until lock or reload.
The static shell contains no records.

![Live workspace with fixture session data](live.png)

[Dark desktop](live-dark.png) · [Dark chat study](workspace-dark.png) · [Design sources and NanoCode comparison](REFERENCES.md)

In **Settings → Appearance**, enable **Show latest session activity · Preview**
to see the last recorded tool category under each session title. A pending
question or approval takes priority. Hover or focus for the request preview,
then open the row to review it. “Last seen” means the run has no recorded
end. It does not confirm a live worker. “Running” refers to a turn in this
window. Turn this option off to restore the original status labels.
Only the preference is stored in the browser.

Open **Settings** beside the sail. Appearance saves system, light or dark
mode and reduced transparency in this browser. Connections shows the server's
default model, wire protocol and configured MCP server names. The default
inventory is read-only. For provider selection, custom endpoint setup and
ChatGPT account checks, see [local connection management](../CONNECTIONS.md).
The operator can query a catalog, choose up to three model routes and
prefer an alternate for one task class. Save a named project preference
explicitly to restore it after reload. In Standalone, open a Captain task
from Goals to see the live dependency graph and navigate between workers.
See [operator previews](../OPERATIONS.md) for the cross-project decision
inbox, public review links, Captain sweeps and guest sessions.

Choose **+** beside Standalone or **Settings → Projects** to create a named
project. Switch with the folder picker. Reload opens Standalone and existing
projects stay available. Switching clears unsent text and search. One chat can
stream per tab. Switch back with **Return to active run** to see its output,
stop it or review a decision.

Each project has its own session history, memory database, index and spool.
All projects share workspace files, tools, credentials, spending limits and
operator access. They provide organization within a trusted local workspace.
Use separate servers and filesystem permissions for mutually untrusted users.
Standalone retains the original history, daemon goals and their approvals.
Project chat sessions currently appear in the live UI and scoped native API.
The CLI and trace viewer continue to show standalone history.

- **Sessions** opens the latest session. Use **New chat** to start separately.
  The composer sends a real task. While the response streams you can inspect
  approvals in the same tab. Stop, lock, reload or a broken connection can
  cancel the served run. Check the transcript before retrying. Effects already
  performed may persist. The browser never automatically repeats a submission.
- **Goals** follows the selected daemon goal, including child states and
  pending pauses. A running worker pauses at a safe boundary. Resume puts
  paused work back in the queue. Start a daemon worker separately to execute
  queued work. The event stream reconnects with its last sequence and replaces
  the timeline with a fresh page if the cursor falls outside the window.
  The detail view identifies unfinished Captain prerequisites by task number,
  active child goals by ID, approval waits and operator pauses.
- **Requests** lists questions and approvals. Enable the optional question
  tool under **Settings → Chat** for new turns in this tab. **Needs answer** opens the
  question without changing the chat title. A reply goes to the waiting
  model. [Limits and expiry](../OPERATIONS.md#supervise-work) apply.
  [Interactive daemon goals](../OPERATIONS.md#durable-daemon-questions)
  also appear here on a single-key server. Select **Answer question** from
  the waiting goal or **View goal** from the request. **Cancel goal** asks
  for confirmation and ends that goal permanently.
  For approvals, Review request fetches the full arguments,
  which may contain sensitive data. Check the tool, source and arguments before
  selecting Approve once or Deny. Served requests have a timeout. Expired or
  previously decided requests return a conflict. For daemon approvals the
  workspace reads the recorded decision after submission, including after a
  lost response or conflict. If the decision is unconfirmed, Check status
  repeats only the read. An approval permits work. Follow Related goal to see
  whether it finished. If interrupted, inspect the external effect before a
  manual retry. Served approvals are transient and have no durable receipt.
  Keep this operator view private.
- **Run details** shows recorded tokens by model and an estimate using configured
  prices. Unknown prices stay unknown. Session figures exclude other sessions
  and any usage the provider did not report. Specialist transcripts stay private.

Search filters the loaded 30 sessions, 50 goals or pending requests. History
pages show up to 50 events. Sessions open at the latest reply and read
from oldest to newest. Load earlier events above the transcript. Expand
tool activity to inspect results. Errors remain visible outside the group.
Goals still show newest events first. Focus or hover over a mission task
to highlight its immediate prerequisites. Refresh reloads the lists. Idle session
and request lists refresh every 15 seconds outside review or drafting.

## Mission view

Open **Standalone → Goals** and choose a Captain task or a delegated goal.
Captain cards are grouped by dependency depth. The number on a blocked
card identifies the tasks it needs. Open a named prerequisite below the
card to inspect the blocker. Hover or focus highlights all direct inputs. A delegated group shows the parent and
its children together. Choose a card to inspect that goal. **Needs attention**
links to failed, interrupted and approval-blocked workers.

Expand **Dependency map** above the cards to follow prerequisites from
left to right. The **Delegation map** shows a parent and its assigned
children. Lines show declared relationships. Peer messages are experimental
and do not appear here. Focus a task with Tab to highlight its links, then
press Enter to open the goal. Use the internal scroll area for larger teams.
The map follows incoming goal snapshots and keeps the focused worker by ID.

Each task shows the sum of its known model estimates. **Partial** excludes
unpriced models. **Price unknown** means no recorded model has a price.
**No usage data** means no usage was available to this view. Inspect the
cards for per-model detail. A shared session can appear under multiple
tasks, so adding the displayed estimates may double-count usage.

![Desktop dependency map using synthetic release tasks](worker-map-light.png)

[Dark appearance](worker-map-dark.png) · [Map replay](../../benchmarks/README.md#desktop-worker-map)

**Session** opens an available conversation. **Review** opens a single
pending approval without deciding it. A removed request cannot redirect to
a different one. Specialist conversations stay private. A worker without
a recorded session or usage has no corresponding link or estimate.

Each worker shows the models and token usage recorded in its session.
Configure both input and output USD per million tokens in `pricing` to
show estimated cost beside each model. Unknown prices stay unknown. These
are local estimates. Provider discounts, quota and actual charges may differ.
Elapsed time starts at the latest claim, including time spent in that
attempt, and stops at the finish or last recorded state change. Active
clocks use the browser clock and can be affected by clock skew. This is
not cumulative execution time across retries. The graph uses the existing
goal stream and updates as the selected goal or its peers change.

![Mission view with one worker awaiting approval and another running](mission-light.png)

[Dark appearance](mission-dark.png) · [Browser comparison](../../benchmarks/README.md#mission-visibility-and-visual-regression).
Both screenshots use synthetic records.

### Desktop controls

Use **Next blocked** or **Alt + Shift + B** to focus the next blocked
mission task. Press **Enter** to open the focused task. The shortcut
leaves text fields and open dialogs alone.

Drag the sidebar's right edge or the left edge of Run details. You can also
Tab to either divider and use Left or Right for 8 px steps, or hold Shift
for 32 px. Home and End select the minimum and maximum widths. Enter or
double-click restores the default. Widths stay in this browser when storage
is available. Run details stacks at 1050 px and below, where its divider
disappears.

### Workspace design system

The shared variables in [workspace.css](../../argo/ui/workspace.css) use
a 4, 8, 12 and 16 px spacing scale. Start with a 12 px navigation inset,
10 px control radius, 16 px panel radius, 14 px body and 12 px caption.
Keep the system typeface and 18 px navigation icons. Use the
existing `--shadow` for the main surface, `--lift` for cards, and `--tint`
for nested actions. Preserve keyboard outlines, status text alongside color,
and reduced transparency. The [visual checks](../../benchmarks/README.md#mission-visibility-and-visual-regression)
run in both themes and viewport sizes.

## Phase 0 · Offline design study

[Open the prototype source](index.html) · [White sailboat SVG](argo.svg)

Open `docs/gui/index.html` directly in a browser. Switch sessions, inspect a
run, approve or deny the sample command, or draft another task. Reload to
reset. The page contains only fixture data, makes no requests, and executes
no commands.

![Argo desktop concept with release review, approval and task inspector](workspace.png)

## Design

[Paseo](https://paseo.sh/) informs the session switcher and remote monitoring
workflow. [Turnstone](https://myturnstone.ai/facts) informs the specialist
identity and memory context. Keep the conversation in the center. The left
rail shows work that needs attention. The right inspector explains which
agent, model, context budget and child tasks are involved.

![White sailboat at 152, 74, 37 and 24 pixels](sailboat-sizes.png)

The approved white mark uses a curved, freestanding sail and a rising hull.
The sidebar uses a theme-aware mark and the conversation avatar uses 24 px. Status always has a text label.
Amber is reserved for decisions and blue for primary actions. Show the
exact proposed operation and its consequences beside the decision buttons.
Keep private and group memory visibly separate. The names, provider usage,
specialists and tasks in this example are illustrative.

See [Projects and Captains](../PROJECTS.md) for the remaining thread overview,
coordinator and decision inbox work across Phases 3 and 4.

## Delivery plan

The live client ships with `argo serve` at `/ui`.
Keep `/trace` and CLI workflows intact. Start with the existing FastAPI service
and a small static client. Package the assets with the wheel. Require the same
authentication as the API on all data endpoints. Keep bearer credentials in
memory only. Never put credentials in URLs, local storage or traces. Render
agent output and untrusted tool arguments as text.

| Milestone | Implementation | Acceptance check |
|---|---|---|
| 0 · Interaction concept (shipped) | Local sample sessions and sailboat mark in this folder | Playwright at 390, 820, 1120 and 1440 px. Zero external requests or page errors. Verify drafts and both decision paths. |
| 1 · Read-only workspace (shipped) | Fetch `/v1/sessions`, session details, `/v1/goals`, goal history and `/v1/approvals`. Show child links, lease recovery and pending decisions. Paginate long histories. | Replay daemon chaos fixtures. Match every status and child ID. Exercise empty, loading, offline and 401 responses. Verify no secret or cross-session content after switching. |
| 2 · Run and supervise (local delivery, hardening ongoing) | Stream `POST /v1/agent` using fetch. Add pause, resume and one-shot approval decisions. Show explicit pending, expired and disconnected states. | Disconnect during tool output, reload during approval, double click and race two tabs. Verify a single decision and a single effect. Never automatically resubmit a run on reconnect. |
| 3 · Local projects shipped, specialists and routing planned | Add server-authorized specialist selection and scoped session APIs. Show actual model routes, usage and group revisions. Require confirmation before publishing shared text. | Replay the memory canaries and stale-edit tests in two tabs. Compare displayed token totals against recorded usage. Require zero private content in unrelated views. |
| 4 · Remote access | Evaluate installable web app and desktop packaging after the web workflow stabilizes. | Keyboard and screen reader audit, touch controls, reconnection on a slow link and authenticated multi-device approval race. |

The prototype is disposable. Its local selection and mock approval state have
no authority in the live client. Use the daemon as the source of truth. A
specialist is a memory namespace under one operator. Before supporting multiple
users, enforce per-user authorization on the server for every resource.

### Session attention

The original task stays visible. An amber dot and **Needs input** identify
a pending tool approval. Hover or focus for its reason. Touch layouts expose
the explanation directly. Open the row to inspect the exact request before
deciding. The sidebar does not display its argument payload. Other rows can
show a bounded preview of the latest task on hover or focus. Free-text
questions are not inferred from assistant output.

## Quick Switch and execution timeline

Use **⌘K** or **Ctrl+K**, or the magnifier in the toolbar. Search loaded
chats, goals and requests by title or ID. Use the arrow keys and Enter
to open a result. Escape returns focus. Finish a draft or active action
before switching. Opening Models and connections leaves routing unchanged.

![Quick Switch with local fixture data](switch.png)

Expand **Execution timeline** under a mission to compare worker overlap.
The left edge marks the earliest recorded start. Each row shows its offset
and elapsed time. Running spans use the desktop clock. Missing or invalid
intervals are omitted. The bars include waiting time within each recorded
interval and cannot identify provider latency or CPU consumption.

![Overlapping workers in the dark desktop theme](timeline-dark.png)

## Upstream blockers

Open a pending Captain goal with indirect dependencies. **Upstream
blockers** lists the unfinished tasks at the start of those chains.
Hover or focus a row to highlight its path. Select it to open that goal.
When two branches share a blocker, the list shows one shortest path.
Use the individual task cards to explore other branches. The view updates
as workers finish.

![Shared upstream failure in a six-task mission](paths-light.png)

## Search transcripts and inspect memory

Open Quick Switch with **Ctrl+K** or **⌘K**. Type a phrase and choose
**Search transcripts**, or open search first and press Enter to submit.
Typing in Quick Switch alone filters only the loaded list. Results show
one excerpt per conversation. Opening one goes to the latest messages
in that chat. An older match can require loading previous messages.

![Searching a project transcript](search-960.png)

Search matches a literal phrase of 2–100 characters, ignoring case, in
saved tasks, user and assistant text and tool results. It skips internal
messages, reasoning and tool arguments. By default it reads at most 200 recent files
and 16 MiB, with a 512 KiB line limit, and returns up to 20 chats.
**Partial results** means a limit or unreadable data prevented a complete
scan. A missing result in that case does not rule out an older match.

Enable **Search up to 500 sessions** for a larger archive. The same
16 MiB total and 20-chat result limits apply. The first query can be
slower. The server reuses an in-memory index.
SQLite 3.43 and newer can replace just the changed sessions. Older versions
rebuild on transcript changes. A project or redaction change forces a rebuild. Short terms and
systems without SQLite trigram support use a direct scan. The checkbox
resets when you close the dialog. The server can retain its latest index
until a rebuild or shutdown. No index file is written.

Choose **Inspect memory** to see up to 100 recently updated active and
superseded entries in the current generation. Filter by status and expand
a note to see text, ID, layer, kind, update time, source and any available
replacement. Text previews are limited to 2,000 characters. An unavailable
replacement may be archived, deleted or outside the current generation.

![A superseded note and its source](notes-1360.png)

The scope label identifies the selected project. Standalone uses the
operator's shared storage. Projects organize a single operator's data and
share the server's authorization policy. Use a server key and keep the
service local. Redaction covers known secrets and recognized patterns
only. Closing the dialog clears the displayed records.

## Usage dashboard

Choose **Usage** from Quick Switch (⌘K or Ctrl+K). Switch between models,
providers and sessions to compare their shares of recorded tokens. The
dashboard reads up to 30 recent sessions in the current scope, within
16 MiB. Partial coverage indicates a limit, malformed record or read error.
When a response ID appears in several chats, its first occurrence in the
newest file gets credit. Per-session detail pages still show all responses
in that individual session. Rows without IDs count individually.

![Recorded provider usage on a synthetic project](usage-dark.png)

Provider labels identify the connection that delivered the response.
**Default route** means the configured default. **Unattributed** covers
older records without a usable connection name. Model names can include
route selectors. Prices use the current local model price configuration.
**Priced only** excludes unpriced responses. This view cannot determine
subscription quotas, actual invoices or work absent from the transcripts.

## Edit, archive and undo

Open **Inspect memory** from Quick Switch. Changes require a loopback
connection and a single configured server API key. Keyless, remote and
multi-key clients retain the read-only inspector. A reverse proxy that
connects over loopback may look local to the server. Keep the operator
service private.

![Editing a release checklist in a fixture project](edit-light.png)

Expand an active entry and select **Edit** to update the title and text.
Use **Archive** to remove an entry from active recall. **Archived** shows
archived entries among the latest 100 records in this generation. Choose
**Restore** to reactivate one. Superseded, redacted and truncated entries
cannot be changed from the inspector.

**Undo** reverses the most recent successful change while the dialog stays
open. Closing the dialog clears that history. A newer change, generation
switch or duplicate active note can prevent an undo. Reopen memory and
inspect the current state after a conflict or unconfirmed save. Original
sources and evidence stay attached. The inspector does not rewrite prior
transcripts or messages already sent to a model.

## Automations

In **Standalone**, press **Ctrl+K** or **⌘K** and choose **Automations**.
A loopback connection with a single configured server key is required.
Run `argo daemon` alongside `argo serve` with the same data directory and
workspace. Use the same updated Argo version for all workers. The desktop
does not start a worker. An active schedule can be overdue if no daemon
is polling.

![Desktop schedule with simulated successful and failed runs](automations-light.png)

* Choose **New schedule** and enter a unique name and goal. Choose a one-time
  delay, a repeating interval in minutes, a daily daemon-local time or a
  seven-day period starting at creation. Runs use the daemon's model and
  can spend credits. Restricted tools include web access. Keep credentials
  out of the instructions.
* **Pause** stops future scheduling. **Resume** calculates a fresh delay or
  the next daily time. A completed one-time schedule stays disabled.
  Daily schedules skip missing local times and run at the first occurrence
  of a repeated time. A late poll combines missed occurrences into one run.
  Removing a schedule requires confirmation and retains its existing goals.
* **Refresh** reloads schedules and up to five recent runs per schedule.
  Failed, interrupted and approval-waiting runs contribute to **Needs
  attention**. Select a run to inspect its goal. A schedule's enabled
  state is independent of the outcome of a particular run.
* The scheduler combines overdue occurrences into one catch-up run.
  Desktop schedules do not appear in the CLI trigger list. Existing CLI
  and webhook triggers remain managed through their original interfaces.

## Worker health and notifications

Open **Automations** or choose **Refresh** to check workers in this workspace.
The daemon reports every 15 seconds, including during long tasks. After
45 seconds without contact the display can show **Stale**. A blocked event
loop can also delay contact. Check the daemon before intervening. **Busy**
means all reporting workers are occupied. A late schedule and the delay
between a scheduled time and a run starting are shown separately.

![Worker status and start delay](workers-dark.png)

**Needs you** counts pending decisions and, for the local operator, failed
or interrupted scheduled runs. The badge checks every 15 seconds while
the visible workspace has the inbox closed. Use **Refresh** inside the inbox.
Select a run to inspect it. Finish a draft first. **Dismiss** hides that run
revision across restarts. The run history and pending approvals stay intact.
These notifications stay inside Argo.

**Alt+Shift+J** opens the next pending question or approval across projects
in fresh inbox order. Press again to cycle. The shortcut skips automation
failures and never approves, denies or submits an answer. Leave text fields,
finish drafts and close dialogs first. A request resolved during navigation
shows “Request no longer pending”.

![Requests and automation runs](inbox-light.png)
