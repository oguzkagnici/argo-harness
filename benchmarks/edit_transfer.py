"""Cross-project edit format and paired diagnosis pilot."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from benchmarks.click_repair import ISSUES, fixture
from benchmarks.diagnostic_repair import digest
from benchmarks.live_routes import D, ENDPOINT, Q
from benchmarks.paired_repair import proposal
from benchmarks.shared_review import OneShot, ask
from benchmarks.targeted_edit import FORMAT, apply_edits

CASES = ("help", "sentinel")
ARMS = ("rewrite", "targeted", "qwen", "paired")


async def attempt(name, arm, context, evaluate, send, *, project="Click"):
    parent = {name: context["code"]}
    base = (f"Repair this {project} bug. Preserve the Python interface. The original snippet fails "
            "the visible test. Use top-level indentation. No markdown.\n"
            + json.dumps(dict(request=context["request"], file=context["file"], visible=context["visible"]))
            + "\nOriginal snippet by key: " + json.dumps(parent))
    row = dict(case=name, arm=arm, calls=[], original=digest(parent), scores=None)
    if arm == "paired":
        call, advice = await send(D, base + '\nExplain the root cause and exact fix. Return only a JSON '
                                  'object {"diagnosis":"short explanation"}.', 300)
        row["calls"].append(call)
        if not proposal(advice, ["diagnosis"]):
            return dict(row, invalid="diagnosis")
        base += "\nSuggested diagnosis: " + json.dumps(advice["diagnosis"])

    if arm == "rewrite":
        instructions = f'Return only a JSON object mapping "{name}" to the complete corrected snippet string.'
    else:
        instructions = FORMAT.replace("previous proposal below", "original snippet above") + f' Use method "{name}".'
    model = Q if arm in ("paired", "qwen") else D
    call, value = await send(model, base + "\n" + instructions, 900 if arm == "paired" else 1200)
    row["calls"].append(call)
    if arm == "rewrite":
        patch = proposal(value, [name])
        invalid = None if patch else "format"
    else:
        patch, invalid = apply_edits(parent, value)
    if patch:
        row.update(digest=digest(patch), scores=evaluate(patch[name]))
    return dict(row, invalid=invalid)


async def live(repo, path):
    if path.exists():
        raise ValueError("Use a new output path")
    fixtures = {k: fixture(repo, ISSUES[k]) for k in CASES}
    await compare_live(path, fixtures, ARMS, "803932e", "Click")


def paced_sender(root, timeout):
    provider = ProviderConfig(base_url=ENDPOINT, api_key=os.environ["LLM_API_KEY"])
    base = ArgoConfig(data_dir=Path(root), providers={"evren": provider})
    base.models.reasoning_effort = "none"
    count = 0

    async def send(model, prompt, limit):
        nonlocal count
        if count:
            await asyncio.sleep(6)
        count += 1
        cfg = managed_turn(base, dict(name="custom:evren", model=model), {})
        if cfg.provider.model != model:
            raise ValueError("Unexpected route")
        async with OneShot(cfg) as client:
            call, value = await ask(client, prompt, limit, model=model, timeout=timeout)
        return dict(call, model=model), value

    return send


async def compare_live(path, fixtures, arms, protocol, project, *, orders=(False, True), timeout=90):
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        rows = []
        send = paced_sender(root, timeout)
        for reverse in orders:
            for name in fixtures:
                for arm in reversed(arms) if reverse else arms:
                    row = await attempt(name, arm, *fixtures[name], send, project=project)
                    rows.append(dict(row, reverse=reverse))
                    out.seek(0)
                    json.dump(dict(protocol=protocol, rows=rows), out, indent=2)
                    out.write("\n")
                    out.truncate()
                    out.flush()
                    print(name, arm, row["scores"], row["invalid"], flush=True)
                    if any("error" in c for c in row["calls"]):
                        return


def summarize(rows):
    expected = [(name, reverse, arm) for reverse in (False, True) for name in CASES
                for arm in (reversed(ARMS) if reverse else ARMS)]
    if [(r["case"], r["reverse"], r["arm"]) for r in rows] != expected:
        raise ValueError("Missing or reordered trial")
    if any(len({r["original"] for r in rows if r["case"] == name}) != 1 for name in CASES):
        raise ValueError("Unmatched source")
    totals, wins = {}, {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        calls = [call for r in group for call in r["calls"]]
        for row in group:
            models = [c["model"] for c in row["calls"]]
            route = [D, Q] if arm == "paired" else [Q] if arm == "qwen" else [D]
            if models != route and not (arm == "paired" and models == [D] and row["invalid"] == "diagnosis"):
                raise ValueError("Unexpected route")
        if any("error" in c for c in calls):
            raise ValueError("Incomplete provider usage")
        wins[arm] = {(r["case"], r["reverse"]) for r in group
                     if r["scores"] == dict(visible=True, combined=True)}
        cost = round(sum(c["estimated_cr"] for c in calls), 9)
        totals[arm] = dict(solved=len(wins[arm]), calls=len(calls),
                           invalid=sum(bool(r["invalid"]) for r in group),
                           unchanged=sum(r.get("digest") == r["original"] for r in group),
                           tokens=sum(c["prompt"] + c["completion"] for c in calls),
                           estimated_cr=cost, cr_per_fix=cost/len(wins[arm]) if wins[arm] else None)

    def advances(arm, baseline):
        extra = wins[arm] - wins[baseline]
        repeat = any(all((key, order) in extra for order in (False, True)) for key in CASES)
        cheaper = totals[arm]["estimated_cr"] <= .85 * totals[baseline]["estimated_cr"]
        return (wins[arm] >= wins[baseline] and
                (repeat or (cheaper and bool(wins[arm]) and wins[arm] == wins[baseline])))

    # Post hoc only. Use a fresh paired attempt on the parent after a
    # visible failure. Never consult the hidden grade for routing.
    paired = {(r["case"], r["reverse"]): r for r in rows if r["arm"] == "paired"}
    replay = {}
    for arm in ("targeted", "qwen"):
        calls = []
        solved = 0
        for row in rows:
            if row["arm"] != arm:
                continue
            calls.extend(row["calls"])
            if row["scores"] and not row["scores"]["visible"]:
                row = paired[row["case"], row["reverse"]]
                calls.extend(row["calls"])
            solved += int(row["scores"] == dict(visible=True, combined=True))
        replay[arm] = dict(solved=solved, calls=len(calls),
                           estimated_cr=round(sum(c["estimated_cr"] for c in calls), 9))
    return dict(totals=totals, exploratory=replay, targeting=advances("targeted", "rewrite"),
                pairing=all(advances("paired", a) for a in ("targeted", "qwen")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())["rows"]), indent=2))
    elif args.repo:
        asyncio.run(live(args.repo, args.live))
    else:
        parser.error("--repo is required for live tests")
