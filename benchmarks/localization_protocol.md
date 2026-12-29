# Issue-only localization

Baseline 411a7ce. Follow [Agentless](https://arxiv.org/abs/2407.01489)
in separating localization from repair. Use Argo's BM25 on top-level
Python function source including docstrings in more.py and recipes.py,
the two implementation modules at each [regression](escalation.py)
parent. Search only the four existing request strings. No case keys,
test text, file hints or changed code in the query. Record file and
exact file-qualified function recall at one and three. As a separate
dependency check, follow explicit relative imports called from replace,
spy, intersperse and partitions in the replace parent. Expect consume,
take, flatten and powerset respectively in recipes.py. These are
known-caller probes, not multi-file repairs.

Compare the first three retrieved functions to the known target alone.
Show only the request and candidate sources keyed by path and function,
in lexical key order. Require one edited function per arm with the
existing targeted edit format. Grade the actual edited location even
on a retrieval miss using the same isolated visible and upstream suites.
Count malformed edits and abstentions as unsolved. Alternate arm order
by task in escalation order starting with known. Use DeepSeek V4.1 Flash
at temperature zero, 1200 completion tokens and 240 seconds per call.
Stop on provider error or missing usage. No retries, eight calls maximum.

For a larger trial require at least three exact top-three hits, all four
dependency edges, at least three retrieved repairs passing both suites,
no fewer successes than known locations and at most twice the estimated
known cost. Count all calls. No runtime changes from this small pilot.

## Public API hint diagnostic

The initial issue-only search hit one exact function in the top three.
Keep that result separate. For a no-call diagnostic, append the public
API name (replace, one, chunked_even, running_min) to each request.
These are synthetic hints chosen with task knowledge. Compare BM25 on
the enriched request against exact public function lookup followed by
same-module calls to top-level functions in source order, then the same
BM25 results to fill three unique slots. Measure file and exact symbol
recall only. Never supply the private helper name. No inferences about
unassisted search, repair success or runtime adoption.

## Short-key follow-up

After four consecutive scope failures including two known-location
calls, run a separate complete comparison using unique unqualified
function names as the edit keys. Give an explicit list of valid keys.
Keep qualified identity internally, reject ambiguous names before any
calls and never apply unknown keys. Retain file paths as metadata.
Reverse arm order per task relative to the first comparison. Use the
same issue-only rankings, eight-call cap, stop conditions, model,
budget and thresholds as the original. No API hints. Score separately.
The changed prompt and order do not isolate the cause of scope errors.
