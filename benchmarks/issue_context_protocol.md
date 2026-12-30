# Issue context and code localization

Baseline c4efd14. Following [SWE-bench](https://www.swebench.com/)
use original issue reports against pre-fix repository snapshots.
This tests retrieval only. Freeze the [manifest](issue_context_cases.json)
of 12 new issues before scoring. Each has a fenced example or diagnostic
and at most four changed existing functions. Labels come from inspected
src diffs, including secondary edits. Use no PRs, comments, attachments,
subsequent solution sections or code from the fix as search input.
Titles and opening posts may have been edited. Require the pinned digest
of title, newline and CRLF-normalized body. Keep issue text out of results.

Reuse the [navigation](navigation_protocol.md) Python index and score
four function slots. Take the first 600 characters of trimmed text
before the first triple-backtick block and the first 600 characters of
its trimmed contents excluding the language line. Remove URLs from
prose first. Empty fields contribute nothing. The block may be a
traceback, test, template, or output. Treat all reports as inert text.

Compare title alone with title plus prose, title plus block, and title
plus both (primary). Also test Argo's reciprocal rank fusion (RRF,
k=60, equal weights, first 20 results from each nonempty field in title,
prose, block order) as a secondary diagnostic. No model calls.
Measure complete and partial target coverage, individual target gains
and losses, top-one hits, query bytes and selected source bytes including
non-target bytes. Break out projects and multiple-target reports.

Require two additional complete cases on primary versus title, no
displaced target on any case and at most 25% more total non-target
source bytes before considering a live repair comparison. Secondary
outcomes cannot qualify the primary. No automatic runtime change.

## Rank-depth diagnostic

After the primary comparison, inspect ranks without changing the
four-function budget or eligibility decision. For title, title plus
first block and title plus both, record the first positive BM25 rank
of every target, using null if no terms match. Report cumulative
complete cases at 4, 10 and 20 and the number with an unmatched
target. Verify that the first four results are identical to the frozen
run. Deeper coverage cannot establish that presenting more context
would improve repairs.
