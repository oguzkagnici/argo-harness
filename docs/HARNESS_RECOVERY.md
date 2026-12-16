# Context ownership and recovery under faults

[Reference index · source review notes](REFERENCES.md#source-review-notes)

## What to test in Argo

| Reference | Implementation difference | Proposed comparison |
|---|---|---|
| [FreeHand runtime](https://github.com/microsoft/FreeHand/blob/31462c92fb9125e97dcdfd32da294c522831ac06/src/freehand/runtime/agent.py) and [configuration](https://github.com/microsoft/FreeHand/blob/31462c92fb9125e97dcdfd32da294c522831ac06/docs/config.md) | A short prompt and one shell tool give the model control of its working transcript. It can edit transcript.json between calls. Rejected edits can be rolled back. Automatic compaction is optional, with a last-resort window fallback. [Argo](../argo/core/context.py) proactively spills large results, retains recent tool pairs and uses a fact ledger, compaction and handoff. | Compare a model-requested prune of selected old tool outputs with automatic retention. Preserve original records, instructions, approval state and tool pairings outside the editable view. At 16, 24 and 32 steps reverse policy order and measure recall, stale answers, cache loss, cost of pruning and overflow recovery. |
| [fx ledger](https://github.com/vercel-labs/fx/blob/4c697a3c35c16d1f68ea14743265e2973d1fb370/src/core/compactor/ledger.zig) and [linter](https://github.com/vercel-labs/fx/blob/4c697a3c35c16d1f68ea14743265e2973d1fb370/src/core/compactor/lint.zig) | fx anchors notes to turns and tool calls, records replacements and flags unsupported literal values, nonverbatim rules and claims that a failed call succeeded. Full turns remain available for lookup. Argo already extracts facts and stores [session events](../argo/core/session.py). | First try references to original events and deterministic checks on paths, numbers and failed calls. Mark questionable notes for rereading. Seed corrections and false success summaries. Measure false positives, recovered facts and tokens reread, including after two compactions. |
| [fx embedding](https://github.com/vercel-labs/fx/tree/4c697a3c35c16d1f68ea14743265e2973d1fb370/sdk) | fx supports embedding and the Agent Client Protocol. Argo has an HTTP API, streams and daemon state. | Treat ACP as a Stage 8 adapter candidate. Replay disconnects and approval conflicts against the same authoritative state used by the web client. |

These are source comparisons. Neither alternative context policy is enabled in Argo. The first experiment to run is the fx-style check because it can be scored offline without granting a model control of durable history.

## Chaos Monkey for Coding Agents

Daniel Ávila Arias, [Zenodo record 25136683](https://doi.org/10.5281/zenodo.25136683) ([registered abstract](https://api.datacite.org/dois/10.5281/zenodo.25136683)). The [project PDF](https://www.chaos-monkey.tech/paper/cmca-paper.pdf) available at review time reported the original 3,011 trials. The [revised source](https://github.com/davila7/chaos-monkey-coding-agents/tree/49e91b2c33b619583c9341b703d0ad11b3c3412e/paper/sections) and [corrected release report](https://github.com/davila7/chaos-monkey-coding-agents/blob/49e91b2c33b619583c9341b703d0ad11b3c3412e/reports/2026-12-12-m6-corrected-release.md) describe nine rerun tasks. Use the corrected 3,014 trial release below.

The MCP service track injects faults in mock services. Native hooks target built-in tools with supported injections. The fixed-model comparison holds the main model constant. Below are successful trials over counted trials under moderate faults. The paper uses a per-task mean for its headline rate when denominators differ.

| Configuration | Service (37 tasks) | Native (36 tasks) |
|---|---:|---:|
| Claude Code | 77/111 | 86/107 |
| Codex CLI | 80/111 | 92/108 |
| fx / fxh | 90/111 | 95/108 |
| OpenCode | 82/111 | 90/108 |
| Pi | 84/111 | 89/108 |

Native fxh is the author's hook-enabled fork. Tool choices change exposure to faults. Prompts, gateways, bridges and available hooks differ. No pairwise difference survived Holm correction. These results cannot establish that a particular context policy caused the ordering. On failed trials receiving faults, configurations still reported success about 50–94% of the time.

The most actionable comparison concerns discoverability of authoritative data. After the audit added explicit pointers to fresher evidence, three service tasks together moved from 16/45 to 44/45 moderate successes. Neither rerun native task improved. A pointer can make verification feasible. Its presence alone cannot establish that the agent used it.

## Application to the delivery sequence

1. Stage 7 should require observable behavior change on an operator-supplied reproducer. Check the unmodified base separately, distinguish an invalid check from a surviving bug and keep hidden grading independent. Count false recommendations, rejected correct patches and abstentions.
2. GUI Phase 2 should exercise ambiguous success. Drop the response after the server records a decision. Race two operators, restart the worker and reconcile from the journal. Count decisions and external effects separately. After an uncertain effect, show interruption and prohibit automatic replay.
3. Extend the daemon chaos suite later with seeded stale reads, empty results and false failures. Include clean controls and count faults actually delivered, truthful completion claims, contaminating values, repeated effects and recovery tokens. A local fault test is not a CMCA leaderboard submission.
