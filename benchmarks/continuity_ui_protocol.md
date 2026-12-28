# Delegation and conversation checks

Baseline f7d53b8. Run candidates from a separate directory before adoption.

## Explicit acceptance criteria

Follow the [long task comparison](long_review_protocol.md), the existing
worktree review brief and [LangGraph state](https://docs.langchain.com/oss/python/langgraph/graph-api#state).
Compare a long plain-text assignment with the same requirements supplied
as a bounded list on spawn_subagent. Move the original list to the start,
middle or end. Use temporary Git repositories, the real child and reviewer,
and deliberately lossy scripted summaries. Check exact criteria delivery
on initial delegation, repair, review, compaction, handoff artifact and
resumed context. Require full coverage and improvement over the plain
baseline. Check invalid input, cross-task leakage, authority and duplicate
insertion separately. No model-quality claim. Do not infer requirements
or automatically pin arbitrary messages.

## Conversation layout

Follow [Apple materials](https://developer.apple.com/design/human-interface-guidelines/materials),
the [desktop comparison](../docs/gui/REFERENCES.md) and
[WAI disclosure guidance](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/).
Replay the same long tool-heavy session in Chromium at desktop and phone
sizes in light and dark appearance. Compare reading order, distance to
reply from the latest message, transcript height, error visibility, older
page insertion, draft retention, and tool result access. Require chronological
order, the latest reply and composer together in view, less vertical space,
and no missing errors or events, overflow or unintended writes. Keep the
goal feed newest first. Check mission navigation and live sends separately.
These are browser layout and interaction checks, not a user preference study.
