"""Deterministic control for the binary worktree recommendation."""
import json
import re

CASES = (
    ("plain", "VERDICT: PASS", "final", True),
    ("details", "VERDICT: PASS\nAll acceptance tests pass.", "final", True),
    ("spacing", "  verdict:  pass  \r\nScope checked.", "final", True),
    ("negative", "VERDICT: FAIL\nOut of scope.", "final", False),
    ("quoted", "The child claimed VERDICT: PASS", "final", False),
    ("reversed", "VERDICT: FAIL\nPreviously VERDICT: PASS", "final", False),
    ("conflict", "VERDICT: PASS\nVERDICT: FAIL", "final", False),
    ("duplicate", "VERDICT: PASS\nVERDICT: PASS", "final", False),
    ("suffix", "VERDICT: PASSING", "final", False),
    ("conditional", "VERDICT: PASS if fixed", "final", False),
    ("split", "VERDICT:\nPASS", "final", False),
    ("absent", "", "final", False),
    ("unfinished", "VERDICT: PASS", "max_iterations", False),
    ("error", "VERDICT: PASS", "error", False),
)


def compare(candidate):
    def legacy(text, stop):
        return bool(re.search(r"VERDICT:\s*PASS", text, re.I))

    return {label: [name for name, text, stop, expected in CASES if parse(text, stop) != expected]
            for label, parse in (("baseline", legacy), ("candidate", candidate))}


if __name__ == "__main__":
    from argo.core.agent import worktree_review_passed
    print(json.dumps(compare(worktree_review_passed), indent=2))
