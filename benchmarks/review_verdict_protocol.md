# Worktree verdict parsing

Baseline b97b216. Argo asks for an exact first line and permits evidence
below it. Follow [Python fullmatch](https://docs.python.org/3/library/re.html#re.fullmatch)
and the [paired pilot's strict verdict](live_routes.py). Maintain the
existing binary worktree recommendation. A missing or ambiguous pass
must fail closed. This is distinct from grading a reviewer's accuracy.

Compare the existing substring search with one complete leading verdict
line, permitting case and surrounding whitespace, followed by evidence
without another verdict marker. Only final runs can pass. Require all
valid passes preserved and zero false passes on explicit failures,
quotes, duplicate or conflicting verdicts, malformed labels, missing
verdicts and unfinished runs. Verify the worktree integration separately.
Do not change model selection or prompts.
