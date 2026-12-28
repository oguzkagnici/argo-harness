"""Synthetic bounded lookup. The reference policies only handle these simple user messages."""
import json
from pathlib import Path
import re
import tempfile

from argo.config import ArgoConfig
from argo.core.history import search_history
from argo.core.session import Session


def fixtures():
    for length in (64, 256, 1024):
        for separator in ("-", "_", "."):
            for kind in ("retained", "corrected", "crowded", "absent", "prefix"):
                key = f"worker{separator}421"
                query = key[:-1] if kind == "prefix" else key
                messages = ["Unrelated progress report"] * length
                if kind != "absent":
                    messages[2] = f"Use port 8123 for {key}."
                if kind == "corrected":
                    messages[length // 2] = f"Correction for {key}: use port 9431"
                for i in range(2 if kind == "retained" else 7):
                    messages[-i-1] = f"Use port 520{i} for {key}{separator}backup{i}"
                target = None if kind in ("absent", "prefix") else messages[length // 2 if kind == "corrected" else 2]
                yield length, kind, query, messages, target


def reference(messages, query):
    pattern = re.compile(r"(?<![\w.-])" + re.escape(query) + r"(?![\w-]|\.\w)")
    hits = [(f"[turn-log:{i} user] {msg}", bool(pattern.search(msg)))
            for i, msg in enumerate(messages, 1) if query in msg][::-1]
    before = [line for line, _ in hits[:4]]
    after = before.copy()
    if len(after) == 4 and not any(exact for _, exact in hits[:4]):
        for line, exact in hits[4:]:
            if exact:
                after[-1] = line
                break
    return before, after


def run():
    records = []
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        cfg = ArgoConfig(workspace=root, session_dir=root)
        session = Session("fixture", root / "fixture.jsonl", cfg)
        for length, kind, query, messages, target in fixtures():
            session.path.write_text("".join(json.dumps(dict(type="message", role="user", content=m)) + "\n"
                                            for m in messages))
            before, after = reference(messages, query)
            observed = search_history(session, cfg, query)
            records.append(dict(length=length, kind=kind, query=query, changed=before != after,
                                before=None if not target else any(target in h for h in before),
                                after=None if not target else any(target in h for h in after),
                                baseline_chars=len("\n".join(before)), candidate_chars=len("\n".join(after)),
                                matches_baseline=observed == before, matches_candidate=observed == after))
    answerable = [r for r in records if r["before"] is not None]
    gain = sum(r["after"] - r["before"] for r in answerable) / len(answerable)
    ratio = sum(r["candidate_chars"] for r in records) / sum(r["baseline_chars"] for r in records)
    passed = (gain >= .2 and ratio <= 1.1 and all(not r["before"] or r["after"] for r in answerable)
              and all(not r["changed"] for r in records if r["before"] is None))
    return dict(protocol="a99ef91", gain=gain, char_ratio=ratio, passes=passed, records=records)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
