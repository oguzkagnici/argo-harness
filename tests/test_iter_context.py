import pytest

from benchmarks.iter_context import CASES, methods, replace, select, summarize


SOURCE = """
class Example:
    def __init__(self):
        self.data = 1

    def __len__(self):
        return self.size

    @property
    def size(self):
        return self.data

    def compare(self):
        return len(self)

    def peek(self):
        return next(self)

    def __next__(self):
        return self.peek()

    def unrelated(self):
        return len([1])
"""


def test_dependencies_follow_builtin_and_property():
    nodes = methods(SOURCE, "Example")
    assert select(nodes, ["compare"]) == ["__init__", "__len__", "size", "compare"]
    assert select(nodes, ["peek"]) == ["__init__", "peek", "__next__"]
    assert select(nodes, ["unrelated"]) == ["__init__", "unrelated"]


def test_shared_edits_preserve_neighbors():
    nodes = methods(SOURCE, "Example")
    patched = replace(SOURCE, nodes, {"compare": "def compare(self): return 5",
                                      "peek": "def peek(self):\n    value = 1\n    return value"})
    assert list(methods(patched, "Example")) == list(nodes)
    assert "return next(self)" not in patched and "return self.peek()" in patched


def test_method_context_gate():
    good = dict(visible=0, upstream=0)
    rows = [dict(case=case, arm=arm, reverse=reverse, codes=good,
                 call=dict(prompt=100, completion=20, estimated_cr=cost))
            for reverse in (False, True) for case in CASES
            for arm, cost in (("full", .001), ("selected", .0007))]
    assert summarize(rows)["passed"]
    with pytest.raises(ValueError):
        summarize(rows[:-1])
    rows[0]["codes"] = rows[1]["codes"] = dict(visible=0, upstream=1)
    assert not summarize(rows)["passed"]
    rows[0]["codes"] = rows[1]["codes"] = good
    rows[-1]["codes"] = None
    result = summarize(rows)
    assert not result["passed"] and result["totals"]["selected"]["malformed"] == 1
    rows[-1]["codes"] = good
    rows[-1]["call"]["estimated_cr"] = .003
    assert not summarize(rows)["passed"]
