# Cross-project code navigation

Baseline 199bd6d. Extend the [localization pilot](localization_protocol.md)
with symbol and reference links inspired by [Aider's repository map](https://aider.chat/docs/repomap.html)
and [Agentless](https://arxiv.org/abs/2407.01489). No model calls.
Freeze these eight titles and targets before measuring ranks. Use all
Python functions and direct class methods in src/<package> at the parent
of each fix. The changed functions below are grading labels only.

| Source | Fix prefix | Changed functions |
| --- | --- | --- |
| [Flask 5258](https://github.com/pallets/flask/issues/5258) | 438edcdf | app.Flask.url_for |
| [Flask 5553](https://github.com/pallets/flask/issues/5553) | 4995a775 | app.Flask.create_url_adapter |
| [Flask 5916](https://github.com/pallets/flask/issues/5916) | e82db2ca | sansio.app.App.add_url_rule |
| [Flask 3358](https://github.com/pallets/flask/issues/3358) | 980168d0 | helpers.send_file |
| [Requests 7432](https://github.com/psf/requests/issues/7432) | 6404f345 | models.PreparedRequest.prepare_body |
| [Requests 6586](https://github.com/psf/requests/issues/6586) | 3fd309a5 | utils.super_len |
| [Requests PR 7309](https://github.com/psf/requests/pull/7309) | f0198e6d | utils._parse_content_type_header |
| [Requests PR 7671](https://github.com/psf/requests/pull/7671) | 411597ae | utils.guess_filename and models.RequestEncodingMixin._encode_files |

Compare Argo BM25 to exact symbol then one-hop callees and callers
then BM25. Also compare preserving the first two lexical slots and using
one slot for the first novel graph candidate. Prefer qualified matches
and ignore ambiguous bare symbols. For each original title also prepend
an unrelated symbol (Flask flash, Requests get_environ_proxies). Report
these synthetic controls separately. Group original titles by whether
they contain an exact changed name and by issue versus PR.

Record any and all changed symbols in the first three, top-one accuracy,
bytes outside labeled functions, index build time and median warm lookup
over 21 trials. Verify the imported guess_filename edge in both directions.
Require two additional complete top-three hits over BM25 on original
titles with no lost baseline hits on original or misleading queries,
both edge probes, at most 25% more non-target bytes on originals and
median warm lookup below 50 ms to consider live repairs. Keep defaults
unchanged. No claims about production latency or dynamic dispatch.

## Fourth-slot diagnostic

The first two graph policies both displaced useful lexical hits on
misleading names. Freeze the previous report. Reuse the eight snapshots
and distractors for a separate exploratory comparison. Keep the first
three BM25 results exactly. In slot four take the first novel exact
root, then a direct callee or caller, then the lexical fallback. Compare
to BM25 at four with the same metrics at that cutoff. Require two
additional complete original hits, no lost BM25 hits at four on either
set, both probes, at most 25% more original non-target bytes, and
median warm lookup below 50 ms. A pass only supports independent
replication on new examples. This is a post-hoc diagnostic.

## Independent fourth-slot replication

Freeze ranking and scoring from 1557f4c. Compare four BM25 hits with the
same fourth-slot policy. Use these eight original GitHub issue titles
from two new repositories, selected from changelogs and inspected diffs
before ranking. No PR titles. Use the parent of each pinned fix and all
functions and methods in src/jinja2 or src/werkzeug. Count every changed
existing function including docstring changes (3108). Ignore module-level
changes. Mark named titles by exact final function name as before.

| Issue | Fix | Changed functions |
| --- | --- | --- |
| [Jinja 1921](https://github.com/pallets/jinja/issues/1921) | 2eb4542 | filters.do_int |
| [Jinja 2021](https://github.com/pallets/jinja/issues/2021) | 4936e4d | compiler.CodeGenerator.pop_assign_tracking |
| [Jinja 1661](https://github.com/pallets/jinja/issues/1661) | ed5f762 | loaders.FileSystemLoader.get_source |
| [Jinja 1624](https://github.com/pallets/jinja/issues/1624) | d05bd38 | filters.prepare_select_or_reject |
| [Werkzeug 3108](https://github.com/pallets/werkzeug/issues/3108) | b913d68d | wrappers.response.Response._process_range_request and wrappers.response.Response.make_conditional |
| [Werkzeug 3142](https://github.com/pallets/werkzeug/issues/3142) | deab88f6 | sansio.utils.get_host |
| [Werkzeug 3121](https://github.com/pallets/werkzeug/issues/3121) | 23142a3c | routing.matcher.StateMachineMatcher.match and routing.rules.Rule.compile |
| [Werkzeug 3138](https://github.com/pallets/werkzeug/issues/3138) | 7d49189b | serving.WSGIRequestHandler.run_wsgi |

Prepend clear_caches or parse_list_header respectively for the separate
misleading-name controls. Probe both directions of the explicit call
from Response._process_range_request to http.parse_range_header in 3108.
Retain the fourth-slot thresholds above. Only advance to live repair
evaluation on a pass. Report case selection and ecosystem limitations.

## Separate location hints

The frozen replication tied on complete matches and displaced a changed
function on Werkzeug 3121. As a post-hoc diagnostic, leave four lexical
source results untouched. Compare two additional location-only hints
against the next two BM25 locations on all sixteen previously seen titles
and their distractor controls. Use at most 256 UTF-8 bytes per query
including newlines. Each hint gives file, definition line and symbol.
No extra function bodies. Use the same index and direct neighbors as
the fourth slot, restricted to identifiers with an underscore, dotted
names or explicit call syntax. Keep exact roots ahead of neighbors,
skip duplicates and lexical results. No lexical fallback for hints.

Track complete location coverage, incremental changed locations,
non-target hints, mean bytes and displaced baseline targets. Separate
each cohort and the synthetic controls. Count a location only as a
lead, never as retrieved source or a successful repair. Require an
additional complete location match over lexical hints in each cohort
on originals, no displaced source, and at most one non-target hint per
query on average in each original cohort to justify a fresh independent
evaluation. No automatic adoption from these data.
