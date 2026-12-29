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
