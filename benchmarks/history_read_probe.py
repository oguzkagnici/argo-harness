"""Paired, offline LongMemEval-S probe. No changes to the agent tool surface."""
import argparse
import json
from pathlib import Path
import re
import tempfile

from argo.config import ArgoConfig
from argo.core.history import search_history
from argo.core.security import redact_text
from argo.core.session import Session
from argo.core.tokens import estimate_tokens
from benchmarks.longmemeval_pilot import DATASET, FULL_HASH, sessions, stratum, verify

CAP = 3400
ARMS = ("current", "read_hit", "read_previous")
# Screening thresholds only. A passing candidate still needs held-out answer grading.
MIN_GAIN = .05
MAX_OVERHEAD = .20


def views(hits, messages):
    """Keep the four search snippets. Charge any follow-up against the same cap."""
    base = {}
    for hit in hits:
        match = re.fullmatch(r"\[turn-log:(\d+) (\w+)\] (.*)", hit, re.S)
        base[int(match[1])] = match[3]
    context = "\n".join(hits)
    assert len(context) <= CAP
    yield "current", base, context
    for arm in ARMS[1:]:
        visible = base.copy()
        extended = context
        for line in base:
            target = line if arm == "read_hit" else line - 1
            if target not in messages:
                continue
            source, role, body = messages[target]
            if source != messages[line][0] or visible.get(target) == body:
                continue
            addition = f"\n[turn-log:{target} {role}] {body}"
            if len(context) + len(addition) <= CAP:
                extended += addition
                visible[target] = body
                break
        yield arm, visible, extended


def measure(case, cfg):
    # One synthetic conversation per question. Preserve upstream source boundaries
    # for previous-turn reads. Never pass answer annotations to retrieval.
    source_ids = set(case["answer_session_ids"])
    messages, gold = {}, set()
    s = Session("probe", cfg.session_dir / "probe.jsonl", cfg)
    with s.path.open("w", encoding="utf8") as log:
        for source, _, history in sessions(case):
            for turn in history:
                role = turn["role"]
                body = redact_text(turn["content"][:20000])
                line = len(messages) + 1
                messages[line] = (source, role, body)
                if source in source_ids and turn.get("has_answer") is True:
                    gold.add(line)
                print(json.dumps(dict(type="message", role=role, content=body), ensure_ascii=False), file=log)
    if not gold or stratum(case) == "abstention":
        return None
    hits = search_history(s, cfg, case["question"])
    record = dict(id=case["question_id"], category=stratum(case), labels=len(gold))
    for arm, visible, text in views(hits, messages):
        count = sum(visible.get(i) == messages[i][2] for i in gold)
        record[arm] = dict(complete=int(count == len(gold)), recovered=count,
                           tokens=estimate_tokens(text), chars=len(text))
    return record


def run(path):
    verify(path, FULL_HASH)
    cases = json.loads(path.read_text())
    with tempfile.TemporaryDirectory() as directory:
        cfg = ArgoConfig(session_dir=Path(directory))
        records = [row for case in cases if (row := measure(case, cfg))]
    scores = {}
    for arm in ARMS:
        scores[arm] = {k: sum(r[arm][k] for r in records) for k in ("complete", "recovered", "tokens")}
        scores[arm]["expanded"] = sum(r[arm]["chars"] > r["current"]["chars"] for r in records)
    control = scores["current"]
    for name in ARMS[1:]:
        arm = scores[name]
        arm["passes_screen"] = (arm["complete"] - control["complete"] >= MIN_GAIN * len(records)
                                and arm["tokens"] <= (1 + MAX_OVERHEAD) * control["tokens"])
    return dict(revision=DATASET, sha256=FULL_HASH, cap=CAP, minimum_gain=MIN_GAIN,
                max_overhead=MAX_OVERHEAD, total=len(cases), scored=len(records),
                labels=sum(r["labels"] for r in records), scores=scores, records=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = run(args.dataset)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print({k: v for k, v in report.items() if k != "records"})
