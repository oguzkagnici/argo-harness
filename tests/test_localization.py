import pytest

from benchmarks import localization as loc


def sources():
    return {loc.SOURCE: "from .recipes import take as grab\n\ndef spy(items):\n    return grab(items)\n",
            loc.RECIPES: "def take(items):\n    return 'unusualword'\n\ndef spy():\n    pass\n"}


def test_qualified_symbols_and_relative_alias():
    files = sources()
    symbols = loc.functions(files)
    key = loc.RECIPES + ":take"
    assert len(symbols) == 3
    assert loc.retrieve(symbols, "unusualword") == [key]
    assert loc.dependencies(files, symbols, "spy") == [key]
    prompt = loc.request("problem", {key: symbols[key][2]})
    assert "grab" not in prompt and "spy" not in prompt and "test_visible" not in prompt


def test_grade_actual_candidate_location(monkeypatch):
    files = sources()
    symbols = loc.functions(files)
    snippets = {k: v[2] for k, v in symbols.items()}

    def grade(candidate, tests, source):
        assert source == files[loc.SOURCE]
        assert candidate[loc.RECIPES].endswith("def spy():\n    return 1\n")
        return dict(visible=1, upstream=1)

    monkeypatch.setattr(loc, "grade", grade)
    edit = dict(method=loc.RECIPES + ":spy", old_text="pass", new_text="return 1")
    result = loc.evaluate(files, symbols, "Tests", snippets, [edit])
    assert result["codes"]["visible"] == 1 and result["selected"] == edit["method"]
    other = dict(method=loc.SOURCE + ":spy", old_text="grab", new_text="take")
    assert loc.evaluate(files, symbols, "Tests", snippets, [edit, other])["invalid"] == "multiple"
    assert loc.evaluate(files, symbols, "Tests", snippets, [dict(edit, new_text="pass")])["invalid"] == "unchanged"


def report():
    rows = []
    for i, (name, task) in enumerate(loc.TASKS.items()):
        target = f"{task.module}:{name}"
        for arm in loc.ARMS[::-1] if i % 2 else loc.ARMS:
            rows.append(dict(case=name, arm=arm, ranked=[target], selected=target,
                             call=dict(model=loc.D, estimated_cr=1, ms=10, prompt=10, completion=20),
                             codes=dict(visible=0, upstream=0)))
    edges = {k: [loc.RECIPES + ":" + v] for k, v in loc.EDGES.items()}
    return dict(protocol=loc.PROTOCOL, rows=rows, edges=edges)


def test_compared_costs_and_recall():
    data = report()
    assert loc.summarize(data)["passed"]
    for row in data["rows"][:2]:
        row["ranked"] = [loc.SOURCE + ":other"]
    row["selected"] = row["ranked"][0]
    row["codes"]["upstream"] = 1
    result = loc.summarize(data)
    assert result["recall"]["file1"] == 4 and result["recall"]["symbol3"] == 3
    assert result["totals"]["retrieved"]["solved"] == 3 and not result["passed"]
    row.pop("selected")
    row.pop("codes")
    row["invalid"] = "format"
    assert loc.summarize(data)["totals"]["retrieved"]["tokens"] == 120


def test_invalid_or_unmatched_run():
    data = report()
    row = data["rows"][1]
    row["call"]["estimated_cr"] = 6
    assert not loc.summarize(data)["passed"]
    row["selected"] = "out of scope"
    with pytest.raises(ValueError, match="outside"):
        loc.summarize(data)
    row["call"]["error"] = "timeout"
    with pytest.raises(ValueError, match="usage"):
        loc.summarize(data)
    data["rows"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        loc.summarize(data)


def test_public_wrapper_expansion_is_local_bounded_and_ordered():
    files = sources()
    files[loc.SOURCE] += ("\ndef run():\n    return helper(), helper(), spy(), take()\n"
                          "\ndef helper():\n    return None\n")
    symbols = loc.functions(files)
    ranked = [loc.RECIPES + ":take"]
    assert loc.expand(symbols, "run", ranked) == [loc.SOURCE + ":" + k for k in ("run", "helper", "spy")]
    assert loc.expand(symbols, "spy", ranked) == ranked
    assert loc.expand(symbols, "missing", ranked) == ranked


def test_short_keys_keep_file_scope(monkeypatch):
    files = sources()
    symbols = loc.functions(files)
    with pytest.raises(ValueError, match="Ambiguous"):
        loc.short_keys(symbols)
    key = loc.RECIPES + ":take"
    snippets = {key: symbols[key][2]}
    assert 'Allowed method values: ["take"]' in loc.short_request("issue", snippets)
    edit = dict(method="take", old_text="unusualword", new_text="newword")

    def grade(candidate, tests, source):
        assert "newword" in candidate[loc.RECIPES] and source == files[loc.SOURCE]
        return dict(visible=0, upstream=0)

    monkeypatch.setattr(loc, "grade", grade)
    assert loc.evaluate(files, symbols, "Tests", snippets, [edit], short=True)["selected"] == key
    edit["method"] = "spy"
    assert loc.evaluate(files, symbols, "Tests", snippets, [edit], short=True)["invalid"] == "scope"


def test_short_order_is_reversed():
    data = report()
    data["protocol"] = loc.SHORT
    with pytest.raises(ValueError, match="reordered"):
        loc.summarize(data)
    rows = data["rows"]
    for i in range(0, len(rows), 2):
        rows[i:i+2] = rows[i:i+2][::-1]
    assert loc.summarize(data)["passed"]
