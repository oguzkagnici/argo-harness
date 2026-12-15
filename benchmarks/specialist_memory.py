"""Specialist isolation, correction controls and a paired LongMemEval oracle retrieval check."""
import asyncio
import json
import sys
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from argo.config import ArgoConfig, Specialist
from argo.memory.shared import SharedNotes
from argo.memory.store import MemoryStore
from benchmarks.memory_delayed_correction import CASES


def profiles(root):
    return ArgoConfig(data_dir=root, workspace=root, specialists={
        "writer": Specialist("Research", "team"), "reader": Specialist("Review", "team"),
        "outside": Specialist("Other", "different"),
    })


async def isolation(root):
    cfg = profiles(root)
    writer, reader, outside = (cfg.for_specialist(n) for n in cfg.specialists)
    other = replace(cfg, workspace=root / "other").for_specialist("writer")
    token = "canary-albatross-1782"
    with closing(MemoryStore(writer.memory_db)) as private:
        note = await private.add(token)
        private.log("fixture", "user", token)
    with closing(MemoryStore(writer.memory_db)) as reopened:
        assert reopened.get(note).text == token
        assert token in (await reopened.retrieve(token))[0].text
    probes = 0
    for target in (cfg, reader, outside, other):
        with closing(MemoryStore(target.memory_db)) as db:
            assert not db.get(note) and not await db.retrieve(token)
            assert token not in db.inject_block() and not db.transcripts()
            probes += 4
    board = SharedNotes(writer)
    for case in CASES:
        board.publish(case.name, case.old_note)
        board.publish(case.name + ".control", case.control_note)
        assert case.old_value in SharedNotes(reader).search(case.name)[0]["text"]
        board.publish(case.name, case.late_update, revision=1)
        current, control = SharedNotes(reader).search(case.name)
        assert case.new_value in current["text"] and case.old_value not in current["text"]
        assert case.control_value in control["text"] and current["revision"] == 2
        for target in (outside, other):
            assert not SharedNotes(target).search(case.name)
            probes += 1
    assert not SharedNotes(reader).search(token)
    return dict(negative_probes=probes + 1, unauthorized_hits=0, corrected=len(CASES),
                preserved_controls=len(CASES), private_reopen=True)


async def evidence(path, case):
    with closing(MemoryStore(path)) as db:
        labels = {}
        for session in case["haystack_sessions"]:
            for turn in session:
                text = turn["content"].strip()
                if text:
                    mid = await db.add(text, embed_now=False)
                    labels[mid] = bool(turn.get("has_answer")) or labels.get(mid, False)
        if not any(labels.values()):
            return None
        hits = await db.retrieve(case["question"], k=3, quality_boost=False, rerank=False)
        return any(labels[h.id] for h in hits)


async def run(oracle):
    from benchmarks.longmemeval_pilot import ORACLE_HASH, verify

    verify(oracle, ORACLE_HASH)
    cases = json.loads(oracle.read_text())
    scored = baseline = specialist = regressions = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        checks = await isolation(root)
        for i, case in enumerate(cases):
            cfg = profiles(root / str(i))
            before = await evidence(cfg.memory_db, case)
            after = await evidence(cfg.for_specialist("writer").memory_db, case)
            if before is not None:
                scored += 1
                baseline += before
                specialist += after
                regressions += before and not after
    return {"isolation": checks, "oracle_sha256": ORACLE_HASH, "oracle_cases": len(cases),
            "labeled": scored, "baseline_hit_at_3": baseline, "specialist_hit_at_3": specialist,
            "regressions": regressions}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(Path(sys.argv[1]))), indent=2))
