# Workspace design and runtime references

[Reference index · terminals and orchestration](../REFERENCES.md#terminals-and-orchestration)

## How the layers work

The conversation is the brightest surface in light mode and a lifted blue-ash sheet in dark mode. The sidebar sits directly on the window background. A muted selection, spacing and a short shadow separate the inspector from the reading area. Only small controls and the toolbar need to stand out when content scrolls. Keep text opaque. Use navy for actions and a lighter blue for links on dark surfaces.

These observations come from public screenshots, demos and documentation. They describe the visual references, without a hands-on evaluation of installed clients.

| Reference | What informed Argo |
|---|---|
| Apple [materials](https://developer.apple.com/design/human-interface-guidelines/materials) and [sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars) | Reserve translucent material for navigation and controls. Keep a stable reading surface behind text and offer opaque surfaces for reduced transparency. |
| [Antigravity](https://antigravity.google/) and its [manager and editor](https://developers.googleblog.com/build-with-google-antigravity-our-new-agentic-development-platform/) | Keep the current task prominent. Put execution context near the composer when live input arrives. A separate overview can manage concurrent work. |
| [ChatGPT desktop](https://openai.com/chatgpt/desktop/) | A compact floating input can carry the primary action. In the offline study a navy arrow sits inside the composer. |
| [Claude Cowork](https://claude.com/product/cowork) and [Claude Code desktop](https://code.claude.com/docs/en/desktop) | Use a warm, continuous reading area. Keep progress and supporting details in a secondary panel that can be hidden. |
| [Paseo](https://paseo.sh/) | Surface work that needs review alongside its workspace and current state. The live inspector links child goals by name when loaded and always includes their status and ID. |
| [Turnstone](https://myturnstone.ai/) and [product facts](https://myturnstone.ai/facts) | Use a quiet rail and compact specialist identity. Keep memory scope visible when specialist controls ship. |

## What to borrow from NanoCode

Source review pinned to [217e037](https://github.com/nanocodexyz/nanocode/tree/217e037f7f57de4a8bcc052fb97a5f1bec06b101). These proposals need local measurements. No cross-product speed or quality comparison was run.

### 1. Resume the live view before adding decisions

NanoCode's [live state](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/crates/core/live-fold/src/live.rs) retains a bounded history of changes. An expired cursor or a different partition calls for a snapshot. Its [replica](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/crates/core/live-fold/src/replica.rs) detects gaps.

Argo's [monitor](../../argo/ui/workspace.js) refreshes every 15 seconds when idle at the top. Paging backward through history is useful for reading, but cannot tell a reconnecting reader which events it missed. Start with the [daemon's](../../argo/daemon.py) sequenced goal events. Return a snapshot and its high-water mark together, scope each cursor to its goal, deduplicate on sequence, and reload on a gap or invalid cursor. Preserve the selected goal and scroll position. Keep approval execution on the existing server path.

**Check** two clients against the same recorded run. Disconnect before and after an approval, duplicate a batch, drop an event, expire the cursor and switch goals. Require both views to converge to the server snapshot, no cross-goal events and one external effect. Compare bytes transferred and p95 update delay with polling.

### 2. Make parallel work legible

NanoCode's [coordination layer](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/crates/runtime/subagents/src/coordination.rs) watches agents under a root session and reconciles finished work. Its [child journal](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/crates/runtime/durability/src/child_journal.rs) records child claims. Argo already persists parent links, leases and a bounded batch of child goals. Keep that queue as the authority. [In-process jobs](../../argo/core/background.py) have different restart guarantees.

Try a Paseo-inspired **Needs attention** list above active and finished work. Selecting a parent expands its children in place. Each row shows a status word, task, assigned model if known and elapsed time. Selecting a child opens the corresponding event history. Show explicit dependencies only when recorded. Keep the last known state visible with a stale indicator during reconnects.

**Check** one parent with four children, including a blocked approval, a failure and a retry. Restart a worker and reconnect. Require one row per child, correct parentage and no duplicate launch. Compare time and clicks to find the blocked child with today's inspector on desktop and phone.

### 3. Attribute usage before showing a team total

NanoCode's [cost ledger](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/crates/core/cost-fold/src/lib.rs) recognizes duplicate steps and rolls up usage by agent and turn. Argo [records usage](../../argo/core/observability.py) and enforces [run budgets](../../argo/core/agent.py). Shared provider limits describe capacity. They cannot establish which child incurred a charge.

Add stable usage IDs per billable attempt and parent links. Count a replay once and a genuinely billed retry separately. Keep unpriced usage visible as unknown. Reconcile totals against a fixture with two providers, a failed candidate, a reviewer, a replay and missing prices. Require exact token totals and no duplicate charges before displaying a combined price.

### 4. Evaluate code-driven tool batches separately

NanoCode exposes [execution and waiting](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/crates/runtime/code-mode/src/code_mode/description.rs) for programmatic orchestration. Argo can already [run code](../../argo/tools/shell.py). A script that can call registered tools also needs per-call policy, approval, cancellation, budget and trace handling. Start with a read-only experiment on matched multi-step lookup tasks. Compare answer accuracy, model turns, tokens and wall time with normal tool calls. Reject any policy bypass or unrecorded call. Keep this experiment outside the GUI delivery path.

## Spacing and navigation audit

The [design audit post](https://x.com/sloppenheimer/status/2137316206050963861)
asks for consistent margins, padding and borders, with consultation on changes
to typography and icons. The [quoted dashboard video](https://x.com/yasirahmadnoori/status/2137165745285153208)
shows spacing guides at 1–2 seconds, corner and alignment checks at 3–5
seconds and a more legible sidebar hierarchy by 8–9 seconds.

Argo uses a common sidebar inset, a shared icon column, quieter selection
backgrounds, a persistent session title and subtle rules between inspector
groups. The phone header prioritizes the session title over the last refresh
time. We kept the sail, existing typeface and palette. The [browser
comparison](../../benchmarks/README.md#delegated-requirements-and-conversation-layout)
tests the combined layout. It cannot isolate the effect of a particular radius or color.

## Hermes One and desktop density

Reviewed the [Hermes One site](https://hermesone.org/) and its linked
[community desktop README](https://github.com/fathah/hermes-desktop#readme).
The companion and [Hermes Agent](https://github.com/NousResearch/hermes-agent)
are separate projects. These are documented capabilities. We did not run
the binary or verify claims about learning quality.

| Hermes pattern | Argo overlap and next comparison |
|---|---|
| SQLite FTS5 session search and date groups | Quick Switch covers loaded titles and IDs. Compare it with opt-in local transcript search when a clue appears only in an older tool result. Score top-five recall, latency, deleted records and cross-project leaks. Require zero unauthorized hits, including snippets and counts. |
| Memory browser, capacity, editable profile and skills | Argo already stores scoped notes and has a learning loop. Start with a read-only inspector showing provenance, scope and size. Compare time to identify a stale note against CLI inspection. Require correct attribution before adding edits. |
| Usage footer and slash commands | Keep model usage on mission cards. Compare an on-demand session breakdown with a persistent footer on long chats. Test whether operators distinguish unknown prices from free runs. |
| Scheduled jobs and delivery | A durable goal queue handles work once submitted. A schedule also needs missed-run, timezone, approval and duplicate delivery rules. Replay restarts and daylight saving changes before adding unattended delivery. |

### Three supplied desktop clips

* In the first dashboard edit (1–5 s), navigation and content are realigned
  before typography and icon contrast change (7–9 s). Use a common inset
  for the search field, rows and keyboard hints.
* In the second (1–4 s), guides isolate uneven gutters and corners. Small
  colored bars appear at 7–9 s alongside readable values. Keep numeric
  times visible beside the bars.
* The third separates row hit areas and section labels (5–10 s), then
  measures column and control dimensions (17–27 s). Test both compact and
  wide windows. Keep the same row structure when the inspector closes.

### Component references

Public catalogues informed the following choices. Argo uses its own HTML,
CSS and JavaScript. No templates, paid assets or runtime libraries were imported.

| Catalogue | Decision or test |
|---|---|
| [Affect UI](https://affectui.com/) | Agent traces and parallel lanes informed the optional execution timeline. Keep dependencies and approvals visible independently. |
| [Arc UI](https://uiarc.dev/) | Command palette example. Use one keyboard path to open destinations, with no automatic approval or model change. |
| [BoardUI](https://boardui.com/) | Sidebar and dashboard navigation. Align secondary labels at the right and keep selection distinct from hover. |
| [Bencho](https://bencho.dev/) | Uptime bars and chart interactions. Exact timestamps can be supplemental hover information. Offset and duration must remain readable without a pointer. |
| [HorizonX](https://horizonx.so/) | Kits, textures and shaders. Reserve material studies for empty surfaces where they cannot obscure traces. |
| [Grainient](https://grainient.supply/) | Grain and animated gradients. Defer decoration until a contrast and readability comparison supports it. |
| [Transitions](https://transitions.dev/) | Hover and stagger examples. Keep list filtering and live timeline changes immediate. Any motion trial should check reduced motion and focus stability. |

[Desktop comparison and limits](../../benchmarks/README.md#read-retention-and-desktop-supervision)
