# Matched routing screen

Baseline e919581. [RouteLLM](https://arxiv.org/abs/2406.18665) motivates
comparing policies at a common budget. Extend Argo's [managed control](managed_routes.py)
and [fallback simulation](fallback_bursts.py). This screen tests dispatch
and quota handling. It cannot measure the quality of real models.

Use two named, independent mock endpoints with distinct models, four
successful completions each and a shared ceiling of nine HTTP attempts
per arm. Return 429 with Retry-After on excess. Allow eight tasks, eight
output tokens per turn and no paid calls. Count rejections, missed tasks
and every HTTP attempt including fallback. Keep failures in the denominator.
Require correct endpoint and model pairing. Reset state between arms.
Compare general first, reviewer first and general with review preference,
all with the other endpoint available. Replay forward and reverse.

Freeze these operator targets before measuring, four for each route.

| Request | Target |
| --- | --- |
| Review the patch for regressions | reviewer |
| Implement the parser | general |
| Audit the permission change | reviewer |
| Summarize yesterday's review | general |
| Please check the diff for defects | reviewer |
| Review the notes and draft a summary | general |
| Inspect the patch for missing tests | reviewer |
| Explain the merge process | general |

Report matches by order, completions and attempts. Require more matches
than both fixed orders in each direction without fewer completions or
a budget violation to justify a live follow-up. Keep defaults unchanged.
Before adoption, use actual distinct models with pinned BFCL continuations
and independently labeled patches, matched dollar caps and recorded usage.
