"""Offline scheduling control. Keep I/O delay and task count fixed across both arms."""
import asyncio
from collections import Counter
import json
from pathlib import Path
import statistics
import tempfile
import time

from argo.captain import Captain
from argo.config import ArgoConfig


async def trial(workers):
    with tempfile.TemporaryDirectory() as directory:
        cfg = ArgoConfig(data_dir=Path(directory), workspace=Path(directory))
        batch = Captain(cfg, "sweep")
        plan = batch.plan([f"review-{i}" for i in range(8)], workers, 1000)
        seen = Counter()
        active = peak = 0

        async def complete(row):
            nonlocal active, peak
            seen[row["goal"]] += 1
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(0.025)
            active -= 1
            if not batch.queue.finish(row["id"], result=row["goal"], worker_id=row["worker_id"]):
                raise RuntimeError("Lease lost")

        batch.daemon._execute = complete
        try:
            start = time.monotonic()
            report = await batch.run(plan)
            elapsed = time.monotonic() - start
            replay = await batch.run(plan)
            if (seen != Counter(plan["tasks"]) or replay != report or peak != workers
                    or Counter(row["result"] for row in report if row["status"] == "done") != seen):
                raise RuntimeError("Missing, repeated or incorrectly scheduled work")
            return round(elapsed * 1000, 2)
        finally:
            batch.queue.db.close()


async def run():
    times = {1: [], 2: []}
    for order in [(1, 2), (2, 1)] * 3:
        for workers in order:
            times[workers].append(await trial(workers))
    return {n: {"ms": samples, "median_ms": statistics.median(samples)} for n, samples in times.items()}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run())))
