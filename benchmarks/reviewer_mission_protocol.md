# Long instructions and mission visibility

Baseline 3f10775. Extend [criteria transfer](continuity_ui_protocol.md) and
[long review](long_review_protocol.md) through the actual read-only reviewer.
Use three Python diffs with test changes. Pair a valid and invalid contract
on each identical diff. Put the deciding sentence beyond character 2048,
including reversals of earlier instructions. Compare prefix alone with the
same prefix plus a model-selected exact final sentence from the full brief.
Select without access to the diff. Fall back to prose on invalid extraction.
Alternate review order. Require all six exact selections, fewer false approvals,
no lost correct approvals and at most twice the baseline estimated CR including
selection before considering a larger pilot. Incomplete runs cannot advance.
Evren DeepSeek Flash, temperature zero, up to 6 selections and 24 reviewer
calls (two iterations), 384 output tokens per call, six seconds between starts.
Stop on provider failure. Use the existing live_routes price estimate.

For GUI work follow [Apple layout](https://developer.apple.com/design/human-interface-guidelines/layout)
and [WAI buttons](https://www.w3.org/WAI/ARIA/apg/patterns/button/).
Replay identical mission data in desktop and phone Chromium in both themes.
Require visible reported cost and named blockers without opening another
page, keyboard navigation to the blocker, no invented totals on missing prices,
no horizontal overflow or writes, preserved session and approval navigation.
Check computed navigation spacing, icon dimensions, selection and focus,
and rerun the chat geometry baseline. Compare a separate candidate before adoption.

## Recovery after the first timeout

The initial run stopped in pair four after three complete pairs. Keep those
observations separate. For a descriptive follow-up, rerun pair four from
the beginning and run pairs five and six in the original order. Allow 150
seconds per call instead of 75, with at most 15 new calls. Stop on failure.
Neither partial file can advance a policy. Report only completed calls
and leave unreported charges unknown.

## Desktop scope clarification

Argo targets desktop only. Replace the narrow phone fixture for the new
visual gate with a 960 px desktop window. Keep the 1360 px desktop case,
both themes and all checks. Replay chat at 960 and 1440 px. Existing
historical runs retain their original measurements.

The 960 px initial screenshot placed blocker links below the fold. Compare
placing the inspector below the mission at compact desktop widths. Require
the first named blocker inside the main scrollport before keyboard focus
in all four layouts, with the other visibility checks unchanged.
