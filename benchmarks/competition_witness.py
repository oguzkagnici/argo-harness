"""Retrospective public-contract checks on frozen Stage 7 selections. No model calls."""
import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from argo.core.competition import reproduce
from argo.core.worktree import _git

ARCHIVE = Path(__file__).parent / "results/worktree_competition_20261216.json"

# These probes intentionally stop at the public request. They are not substitutes for hidden tests.
PROBES = {
    "pallets__flask-4045": """
from flask import Blueprint
Blueprint("ok", "flask")
try:
    Blueprint("parent.child", "flask")
except ValueError:
    pass
else:
    raise SystemExit(10)
""",
    "pallets__flask-4992": """
import json, tempfile, tomllib
from pathlib import Path
from flask import Config
with tempfile.TemporaryDirectory() as root:
    config = Config(root)
    Path(root, "old.json").write_text('{"BEFORE": 1}')
    config.from_file("old.json", json.load)
    assert config["BEFORE"] == 1
    Path(root, "settings.toml").write_text("PORT = 8080")
    try:
        config.from_file("settings.toml", tomllib.load, mode="b")
    except (TypeError, ValueError):
        raise SystemExit(10)
    if config.get("PORT") != 8080:
        raise SystemExit(10)
""",
}


# Post-hoc sensitivity analysis. These variants are known from inspecting the
# archived diffs. Never use this as an independent estimate of selection quality.
BINARY = PROBES["pallets__flask-4992"].split("    try:")[0] + """
    for options in ({"mode": "b"}, {"mode": "rb"}, {"text": False}):
        try:
            config.from_file("settings.toml", tomllib.load, **options)
        except (TypeError, ValueError):
            continue
        if config.get("PORT") == 8080:
            break
    else:
        raise SystemExit(10)
"""


async def replay(repo):
    rows = []
    for report in json.loads(ARCHIVE.read_text())["reports"]:
        issue = report["instance_id"]
        source = PROBES[issue]
        behavior = BINARY if issue.endswith("-4992") else source
        base = report["rows"][0]["base"]
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "work"
            await _git(repo, "worktree", "add", "--detach", str(tree), base)
            try:
                for probe in (source, behavior):
                    if await reproduce(tree, probe, 20) != "reproduced":
                        raise ValueError(f"Invalid baseline for {issue}")
                for item in report["rows"]:
                    assert item["base"] == base
                    outcome = functional = "no_patch"
                    if item["prediction"]:
                        await _git(tree, "restore", "--source=HEAD", "--", ".")
                        subprocess.run(["git", "apply", "-"], input=item["prediction"], cwd=tree,
                                       text=True, check=True)
                        outcome = await reproduce(tree, source, 20)
                        functional = await reproduce(tree, behavior, 20)
                        if "check_error" in (outcome, functional):
                            raise ValueError(f"Broken check on {issue}")
                    rows.append(dict(issue=issue, seed=item["seed"], candidates=len(item["candidates"]),
                                     literal=outcome, behavior=functional, held_out=item["held_out"]))
            finally:
                await _git(repo, "worktree", "remove", "--force", str(tree))
    return rows


if __name__ == "__main__":
    print(json.dumps(asyncio.run(replay(Path(sys.argv[1]))), indent=2))
