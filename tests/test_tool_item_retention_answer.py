import json

from benchmarks.tool_item_retention_answer import PROBES, Case, grade, run


async def test_answer_benchmark_preserves_balanced_exposure():
    prepared = await run(timeout=1, prepare=True)

    assert prepared["exposure"] == PROBES
    assert list(prepared["exposure"].values()).count((True, False)) == 2
    assert list(prepared["exposure"].values()).count((False, True)) == 2


def test_answer_grader_requires_visible_evidence_and_exact_citation():
    quote = "The approval code for Oak is AC-12345."
    case = Case("grep-oak", "grep_files", "Oak", "AC-12345", "register.txt:14", quote,
                f"register.txt:14: {quote}")
    supported = json.dumps({"answer": case.answer, "source": case.source, "quote": quote})
    wrong_source = json.dumps({"answer": case.answer, "source": "register.txt:1", "quote": quote})
    abstention = json.dumps({"answer": None, "source": None, "quote": None})

    assert grade(case, case.evidence, supported)["passed"]
    assert grade(case, case.evidence, wrong_source)["unsupported_answer"]
    guessed = grade(case, "No matching evidence.", supported)
    assert guessed["exact_answer"] and guessed["unsupported_answer"] and not guessed["passed"]
    assert grade(case, "No matching evidence.", abstention)["passed"]
    assert not grade(case, case.evidence, abstention)["passed"]
    assert grade(case, case.evidence, "{}")["status"] == "invalid_response"
