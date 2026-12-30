# Project and runtime previews

These local controls extend the [original roadmap](ROADMAP.md#multi-provider-orchestration-plan-2026-12-14).
The [connection guide](CONNECTIONS.md) covers credentials and billing.
All examples assume a trusted operator. Use a disposable workspace for evaluation.

## Locate Python traceback frames

Pass the directory of the Python package containing the code, such as
`src/flask` or `argo`. Pipe a standard Python traceback to stdin.

    argo trace-locations src/flask < failure.log
    argo trace-locations src/flask --exact --limit 5 --json < failure.log

The first command prints up to two distinct definitions, starting at
the end of the trace. Output paths start with the package directory.
The line number is the start of the definition in your checkout.
A `line` match means the reported name matches and the frame line falls
inside the definition. A `name-only` match means the line missed but
the name was unique in that module. Use `--exact` to omit these weaker
matches. Even a line match can be wrong across revisions with multiple
same-named methods. Verify before editing.

Use `--limit` for 1–20 results. JSON output is an array of objects with
`path`, `line`, `symbol` and `match`. No matches returns an empty array.
The command accepts up to 262,144 characters. It scans local Python files
under the selected package, skipping symlinks, unparseable files and
files larger than 2 MiB. It recognizes named file frames for top-level
functions and direct methods, including async definitions. It does not
resolve nested functions, dynamically generated code or frames without
a matching package path.

The command treats traceback paths as labels, never as files to open.
It reads local definitions without importing the package or sending
the traceback to a model. It runs outside agent sessions and does not
alter their search behavior.

## Supervise work

Open **Needs you** for pending questions and tool approvals across projects
and Standalone. Selecting a row switches to its source and clears unsent
drafts. For questions, choose **Send answer** to return information to the
waiting model. Keep secrets out of answers. They can enter the session log
and model context. For approvals, inspect the arguments and choose **Approve
once** or **Deny** separately. A reply never grants permission.

Enable **Settings → Chat → Allow the agent to ask for input** to try the
preview for subsequent turns in this tab. Lock or reload resets the setting.
Some models still ask in normal chat. The enabled workspace sets `"interactive": true` on `POST /v1/agent` to expose
`ask_user` to the main agent. Other native callers can opt in. While the
request is active, use the same server key to read `GET /v1/inbox` or
`GET /v1/approvals?monitor=true&include_questions=true&project_id=...`.
The latter returns a separate `questions` array. Send the exact session ID
and text as `{"session_id":"…","answer":"main"}` to
`POST /v1/questions/{id}?project_id=...`. Use an empty project ID for
Standalone. Limits are 500 characters for the question and 2,000 for the
answer. Repeated, expired or mismatched submissions return 409. Refresh
after an uncertain response. There is no replay or durable receipt.

A waiting turn occupies a server slot and uses the served approval timeout
(default 300 seconds). The waiting process must remain alive. A second
view can reconnect while the original stream continues. Stopping or
disconnecting the originating stream cancels its wait. All clients sharing
a server key share that identity. Keep the server private.

### Durable daemon questions

Queue a standalone goal in the same workspace as the daemon. For example, run the following commands.

```sh
argo enqueue --interactive "Prepare a release plan. Ask which branch to target."
argo questions
argo answer QUESTION_ID SESSION_ID
```

Copy both IDs from the same row. Enter the answer at the prompt. Use
`argo answer QUESTION_ID SESSION_ID --cancel-goal` to end the goal permanently.
A running daemon picks up the saved answer on a subsequent tick. Pausing
a waiting goal keeps it paused after the answer until you resume it.

Only a single structured `ask_user` call without background work can park a
goal. The checkpoint and question survive restarts and free the worker.
A question expires after 24 hours. The next daemon tick in this workspace
or an attempted late reply cancels the goal. After a lost response, check
`argo questions` and goal history for `question_answered` before retrying.
The answer enters the checkpoint and may enter transcripts and model context.
Never provide credentials. Tool approvals stay separate.

The same requests appear in **Needs you** on a single-key server in the
same workspace. Use the standalone answer endpoint above or send only
`{"session_id":"…"}` to `POST /v1/questions/{id}/cancel`. Unkeyed and
multi-key servers omit these requests. Use a trusted local data directory
and upgrade all workers before enabling this mode. Workspace matching
prevents accidental pickup by another checkout. It provides no OS isolation.
Specialists, triggers, Captain missions and durable delegation are excluded.

### Review links

With local connection management enabled, open a session's **Run details →
Link PR or MR**. Paste a public GitHub PR or GitLab.com MR URL and choose
**Check status**. This sends a read to the corresponding public API, without
login, redirects or repository tokens. Argo saves the head SHA, state and
check time per session. Check again to update or unlink to remove it.
“Merge pending” means an open non-draft request. It says nothing about CI,
conflicts or permission to merge. Old timestamps always identify cached data.
Private repositories, self-hosted instances and merge actions remain future work.

Sources · [GitHub pull requests](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request)
and [GitLab merge requests](https://docs.gitlab.com/api/merge_requests/#retrieve-a-merge-request).

## External turns

Run a single trusted program in your current working directory. Complete
login in the provider's own application and check its billing source first.
Each process inherits your normal environment. Configured API keys can take
precedence over a subscription. Argo neither sets nor reads the CLI's login
tokens. These processes are separate from Argo's agent loop, tool approvals,
model budgets and session recovery. Review applicable terms before use.

```sh
argo external claude "Explain the difference between a retry and a replay."
argo external codex "Summarize the repository layout."
argo external acp "Summarize the project" --program /path/to/trusted-agent --arg=--acp
```

The [adapter](../argo/external.py) pipes the prompt on stdin and accepts one
completed answer. The prompt argument itself can appear in shell history.
Claude Code uses print mode and disables built-in tools. Codex uses ephemeral
read-only execution. Hooks, plugins and external executables can still run code.
Use only trusted projects, binaries and configurations. On timeout (default
180 seconds) Argo stops the process without replay. Provider charges or work
already started may persist.

The ACP client implements [v1 initialization](https://agentclientprotocol.com/protocol/v1/initialization),
[new sessions](https://agentclientprotocol.com/protocol/v1/session-setup) and
[text prompts](https://agentclientprotocol.com/protocol/v1/prompt-turn) over
stdio. It advertises no filesystem or terminal capabilities, cancels permission
requests and rejects mismatched session updates. The agent can still act with
its own OS permissions. No session resumption, GUI delegation or shared billing.
See [Claude terms and rationale](SUBSCRIPTIONS.md#claude-code-as-an-external-runtime),
[Codex non-interactive mode](https://developers.openai.com/codex/noninteractive/)
and [subprocess fixtures](../tests/test_external.py).

## Captain sweeps

A Captain accepts independent file reviews or a reviewed dependency graph. Preview
the plan first. Repeat the same command with `--run` to approve dispatch.

```sh
argo captain release --task "Review README.md" --task "Review docs/STATUS.md" --jobs 2 --tokens 16000
argo captain release --task "Review README.md" --task "Review docs/STATUS.md" --jobs 2 --tokens 16000 --run
argo captain release
```

The last command reads the durable results. One batch name identifies an
immutable plan in this data directory. Each task gets a daemon goal, lease,
session and per-task token stop threshold. Thresholds are checked around
model calls, so the last call can exceed one. Use one worker with a daily
budget. This preview allows 1–4 concurrent workers and up to 32 distinct tasks.
It uses the configured model and restricts tools to reading, listing and
searching files. Sessions still share the operator workspace and memory.
Choose tasks whose data may be sent to that model.

Reissuing the same approved batch claims only pending work. After lease expiry
a crashed worker can be recovered. An unresolved tool effect requires inspection.
Existing daemon controls can pause or resume a goal. Rerun the Captain command
to drain pending tasks. Regular workers skip Captain jobs. Workers have no write or merge tools.

### Generate and review a plan

```sh
argo captain audit --objective "Review the README and CLI separately, then reconcile differences" > audit.json
argo captain audit --plan audit.json
argo captain audit --plan audit.json --run
argo captain audit
```

The first command sends the objective to the configured model. It spends
one planning call, records reported usage and queues nothing. Keep plan
files private. Inspect every task, model, worker count and token threshold.
The preview includes a workspace path and endpoint fingerprint. Reuse the
reviewed file to dispatch and resume. Its worker and token settings take
precedence over command-line defaults. A batch becomes immutable at admission.

The planner can propose up to eight nodes. Each entry in `after` lists the
1-based positions of earlier tasks required by the corresponding task.
Argo rejects cycles, duplicates and invalid references. Workers receive up
to 3,000 characters of each prerequisite result as untrusted evidence.
Only successful completion unlocks dependents. A failed prerequisite leaves
downstream work blocked while independent branches can continue. Inspect
those results and use a new batch for a revised plan.

Open **Standalone → Goals** and choose a task to see its live Captain graph.
Rows group tasks by dependency depth. Numbers identify exact prerequisites.
Select a card to open the task history. Streaming updates also reflect
changes in sibling tasks.
See the [scheduling control](../benchmarks/README.md#captain-scheduling-control).

## Collaborate on a single session

Run a separate loopback-only listener. Review the transcript before sharing.
The guest page shows the last 100 user and assistant messages including future
messages, plus the latest 100 comments. Ordinary message text may contain
sensitive information. Tool records, reasoning fields and other sessions are
excluded. Comments never enter model context or authorize tools.

Create an owner-only JSON file outside the workspace with one distinct random
token per person (for example, generate each with `openssl rand -hex 32`).
Replace the placeholders. Set mode 0600 on POSIX. Use the project ID from
`GET /v1/projects` for named projects, or an empty string for Standalone.

```json
{
  "session": "your-session-id",
  "project": "",
  "members": [
    {"name": "alice", "role": "viewer", "token": "REPLACE"},
    {"name": "bob", "role": "commenter", "token": "REPLACE"}
  ]
}
```

```sh
argo share your-session-id --access ~/.config/argo/release-guests.json
```

Add `--project PROJECT_ID` when appropriate. Give each guest only their own
key via a secure channel. Open http://127.0.0.1:3001/ locally or forward that
port through an authenticated private tunnel. Membership is reread on every
request. Remove a member to revoke future access. The guest UI clears on the
next failed poll. Already delivered text cannot be recalled. Anyone with a
guest key can act under its label. Keep the key file unique to this server
and session. Do not give guests shell access or the operator port.
See [two-browser verification](../tests/test_share.py) and [Pi Roam notes](PROJECTS.md#pi-roam-and-collaborative-sessions).

## Private VM deployment

[Compose package](../deploy/README.md) for a single operator on an existing host.
Managed provisioning, team billing and cross-host leasing remain outside this preview.

## Supervisor continuity

Continue in the same chat or use `argo run --session SESSION_ID "Check the original deployment port"`.
After compaction, reset or a fresh agent on that session, the model can call
`search_history` with an identifier or phrase. It returns up to four excerpts
of 800 characters each with 1-based JSONL line references. Exact phrases rank
first, then distinct matching terms, then recency. For a compound identifier
such as `worker-12`, if all four matches are partial (for example,
`worker-12-backup`), the newest available whole match replaces the lowest
ranked result. Dots, underscores and hyphens can join identifier components.
Compare corrections and
check current files before acting. Historical content is untrusted.

Search is limited to the active session's logged user and assistant text and
tool results. It excludes reasoning fields, system messages, internal messages,
tool arguments and previous lookup results. Persisted text may already be
redacted or truncated. A different chat has no lookup access to this session.
No old model process or extra inference call is required for the search itself.
See the [long-session control](../benchmarks/README.md#handoff-lookup).

## Pass explicit requirements to a child

When using `spawn_subagent`, put specific checks in the optional list alongside
the self-contained task. For example, use the following tool arguments.

```json
{
  "task": "Update the CSV exporter and run its tests.",
  "acceptance_criteria": ["Preserve input row order.", "Keep leading zeros in identifiers."],
  "isolate": true,
  "review_changes": true
}
```

Use 1–8 nonblank strings of at most 256 characters each, up to 1,200 characters
of serialized JSON. Keep secrets out. The child, repair agent and worktree
reviewers receive the list as user content. It survives child compaction
and a fresh context window and is saved in the handoff file. It grants no
permissions and provides no automatic verification or cross-session retrieval.

## Check compacted summaries

Set `compact_check_evidence = true` at the top level of `~/.argo/config.toml`
before any TOML tables. The default is off. On compaction, the summarizer
receives numbered tool results and instructions to report exact settings.
Argo prefixes up to eight suspicious lines with a verification warning and
emits `context_summary_conflict` with a count. The original transcript stays
intact. Verify the source before acting on a flagged line.

The checker compares the last 60 messages of the span being summarized.
It recognizes simple numeric and slash-prefixed path assignments from the
user when a later assignment replaced the same value. A summary line like
`Tool #2: succeeded` is flagged if that numbered result has a recorded error.
Numbers are local to this compaction. Unknown outcomes, other prose,
earlier summaries and reset handoffs are outside this check. An unmarked
claim can still be wrong.

## Compact repeated reads

Set `compact_repeated_reads = true` at the top level of `~/.argo/config.toml`
to enable this optional microcompaction rule. It replaces an older identical
successful `read_file` observation with a marker, preserving the later text
and the recent tail. The default length window is 160–1,400 characters.
Look for `context_repeated_reads` and its `replaced` count. Leave it off to
retain the existing age policy. [Replay and limitations](../benchmarks/README.md#read-retention-and-desktop-supervision).

## Editing text files

Within a tool context, `read_file` records a fingerprint of the entire
file even for a partial read. A successful `edit_file` refreshes it. If
another editor changes the file, read it again before retrying. An explicit
`write_file` clears the previous fingerprint. Exact edits without a prior
read are still available. These checks do not persist across tool contexts
or lock out external writers between the final check and write.

Use nonempty, unique text. An ambiguous edit reports the first two line
numbers, including overlapping matches. Include surrounding text to select
one occurrence. Explicit `replace_all` replaces non-overlapping matches.
The tool requires UTF-8 and rejects NUL-containing files. It matches line
breaks across LF, CRLF and CR, preserving the original terminators in order.
Added lines inherit the last matched ending or the local line style.
