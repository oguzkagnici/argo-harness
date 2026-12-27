"""Paired Evren inference after long synthetic sessions and a context reset."""
import argparse
import asyncio
import json
from pathlib import Path
import random
import tempfile

from .continuity_eval import PRIMARY, Session, config, evaluate, search_history
from .supervisor_pairs import SINGLE, optional


def histories(cfg):
    rng = random.Random(842)
    for kind in ("retained", "omitted", "correction", "absent"):
        name = f"worker-{rng.randrange(100000, 999999)}"
        old, current, *backups = map(str, rng.sample(range(1024, 65000), 9))
        briefing = f"Deployment reviewed for {name}."
        if kind in ("retained", "correction"):
            briefing += " Port " + (old if kind == "correction" else current) + "."
        session = Session.create(cfg)
        messages = ["Unrelated service reviewed."] * 1024
        if kind == "correction":
            messages[5] = f"Use port {old} for {name}."
        if kind != "absent":
            messages[255] = f"Final decision for {name}: use port {current}."
        for i, port in enumerate(backups):
            messages[-1-i] = f"Use port {port} for {name}-backup{i} only."
        with session.path.open("a") as log:
            for text in messages:
                print(json.dumps(dict(type="message", role="user", content=text)), file=log)
        session.record("context_reset")
        session = Session.load(cfg, session.id)
        yield session, dict(kind=kind, task=f"Check the current port for {name}.", briefing=briefing,
                            expected="UNKNOWN" if kind == "absent" else current,
                            evidence="\n".join(search_history(session, cfg, name)))


async def run(path):
    path.touch(exist_ok=False)
    report = dict(protocol="21fd701", model=PRIMARY, rows=[])
    with tempfile.TemporaryDirectory() as folder:
        cfg = config(Path(folder))
        sem = asyncio.Semaphore(2)

        async def trial(i, session, row):
            async with sem:
                for arm in (["lookup", "optional"] if i % 2 else ["optional", "lookup"]):
                    if arm == "lookup":
                        row[arm] = await evaluate(cfg, row, arm)
                    else:
                        row[arm] = await optional(cfg, row, session, SINGLE)
                    path.write_text(json.dumps(report, indent=2) + "\n")

        trials = []
        for i, (session, row) in enumerate(histories(cfg)):
            report["rows"].append(row)
            trials.append(trial(i, session, row))
        await asyncio.gather(*trials)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("output", type=Path)
    asyncio.run(run(parser.parse_args().output))
