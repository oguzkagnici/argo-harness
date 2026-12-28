# Questions and wait reasons

Baseline 97c0a58. Use the [OpenBot attention review](../docs/OPENBOT.md),
[VS Code input boxes](https://code.visualstudio.com/api/references/vscode-api#window.showInputBox)
and [WCAG error prevention](https://www.w3.org/WAI/WCAG22/Understanding/error-prevention-all.html)
as design references. Test an isolated UI first. Keep chat titles stable.

In Chromium serve both versions with identical synthetic sessions. Compare the
old approval inbox plus normal chat with an explicit question in the inbox.
Alternate order across live, reconnect, stale and quoted-text cases. Put an
unrelated approval in another project. Count exact question targets reachable
from the inbox and time navigation to the target when available. Require both
live targets, improvement over baseline, no false target for quotes or stale
questions, no wrong-session POST, no duplicate reply or approval on answer.
Measure reachability, not human discovery speed or overall chat quality.

For goal detail compare generic status with snapshot-derived labels on pending
prerequisites, waiting children, review, pause and completed tasks. Replay
duplicates and out-of-order snapshots. Require more exact blocker descriptions,
no stale labels on terminal states and no actions triggered by rendering.
No provider label without authoritative task-level attribution.

Before shipping verify project, caller and session binding, duplicate submissions,
approval separation, expiry and cancellation against the server. Scope the first
version to opt-in active native turns. Keep durable daemon resumption separate.

## Model use check before enabling the workspace

Compare the isolated ask_user schema with plain text on Evren DeepSeek V4.1
Flash, temperature zero. Four synthetic cases, alternating arm order. A port
and a branch are each supplied once and withheld once. The user asks for the
literal or clarification without guessing. Count exact final answers, tool
requests and usage. Allow one clarification and a scripted reply only for a
missing value. No other tools. Limit both arms to 768 generated tokens total
(384 per step with tools), one attempt per step. Require both missing cases
to request exactly one question and finish correctly, no unnecessary calls
or regressions on supplied values and no incomplete calls. On failure keep
the workspace feature opt-in pending further trials. This is a small
schema check, separate from full prompt and natural usage evaluation.
