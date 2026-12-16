import asyncio
import json
import shutil
import subprocess

import pytest

from argo.core.competition import compete
from argo.core.types import LLMResponse, Message, Usage
from argo.core.worktree import _git


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.org")
    (tmp_path / "main.py").write_text("answer = 0\n\n")
    (tmp_path / "check.py").write_text(
        "import os\nfrom main import answer\nassert answer == 42 and 'TEST_SECRET' not in os.environ\n")
    (tmp_path / "link").symlink_to("main.py")
    git("add", ".")
    git("commit", "-m", "fixture")
    return tmp_path


class Models:
    def __init__(self, answers, verdict=1):
        self.answers = iter(answers)
        self.verdict = verdict
        self.review = ""

    async def chat(self, messages, role, **kw):
        if role == "engineer":
            answer = next(self.answers)
            await asyncio.sleep(0)
            if answer is None:
                raise TimeoutError()
            obj = {"edits": [{"file": "main.py", "old": "answer = 0", "new": f"answer = {answer}"}]}
        else:
            assert role == "reviewer"
            self.review = messages[1].content
            obj = {"winner": self.verdict}
        return LLMResponse(Message("assistant", json.dumps(obj)), Usage(total_tokens=12))


async def test_select_clean_patch_and_keep_dirty_parent(repo):
    (repo / "main.py").write_text("local edits")
    result = await compete(repo, "solve", ["main.py"], Models([41, 42], 2))
    assert result["winner"] == 1 and "+answer = 42" in result["patch"]
    assert sum(c["cap"] for c in result["calls"]) <= 6000
    assert sum(c["tokens"] for c in result["calls"]) == 36
    assert (repo / "main.py").read_text() == "local edits"
    assert (await _git(repo, "worktree", "list")).count(str(repo)) == 1
    subprocess.run(["git", "apply", "--cached", "--check"], input=result["patch"], text=True,
                   cwd=repo, check=True)


@pytest.mark.parametrize("vote", [0, -1, 2, True, "1"])
async def test_reviewer_can_abstain_or_fail_closed(repo, vote):
    result = await compete(repo, "solve", ["main.py"], Models([None, 42], vote))
    assert result["candidates"][0]["status"] == "TimeoutError"
    assert not result["patch"] and result["winner"] is None


async def test_invalid_edits_and_path_filters(repo):
    models = Models(["(", 0])
    result = await compete(repo, "solve", ["main.py"], models)
    assert result["verdict"] == "no_valid_candidates" and not models.review
    for invalid in ("link", "../other", ".git/config", "/other", "missing"):
        with pytest.raises(ValueError):
            await compete(repo, "solve", [invalid], models)
    assert len((await _git(repo, "worktree", "list")).splitlines()) == 1


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires bubblewrap")
async def test_sandbox_check_eliminates_wrong_solution(repo, monkeypatch):
    monkeypatch.setenv("TEST_SECRET", "fixture")
    models = Models([41, 42])
    result = await compete(repo, "solve", ["main.py"], models, verify=["python", "check.py"])
    assert result["winner"] == 1 and result["candidates"][0]["status"] == "check_failed"
    assert "answer = 41" not in models.review


async def test_cancel_cleans_worktrees(repo):
    entered = asyncio.Event()

    class Wait:
        async def chat(self, *args, **kwargs):
            entered.set()
            await asyncio.Future()

    job = asyncio.create_task(compete(repo, "solve", ["main.py"], Wait()))
    await asyncio.wait_for(entered.wait(), 5)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert len((await _git(repo, "worktree", "list")).splitlines()) == 1


async def test_shared_budget_rejects_before_dispatch(repo):
    report = await compete(repo, "solve", ["main.py"], Models([]), token_budget=100)
    assert not report["patch"] and not report["calls"]
    assert all(c["status"] == "BudgetExceeded" for c in report["candidates"])


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires bubblewrap")
async def test_reproducer_requires_actual_change_before_review(repo):
    models = Models([41, 42])
    source = """
from main import answer
from pathlib import Path
try:
    Path("main.py").write_text("answer = 42")
except OSError:
    pass
else:
    raise RuntimeError("writable checkout")
raise SystemExit(0 if answer == 42 else 10)
"""
    report = await compete(repo, "solve", ["main.py"], models, reproducer=source, verify=["python", "check.py"])
    assert report["baseline"] == "reproduced" and report["winner"] == 1
    assert report["candidates"][0]["status"] == "reproduced"
    assert "answer = 41" not in models.review
    for bad in ("pass", "import missing_fixture_module", "raise SystemExit(1)"):
        with pytest.raises(ValueError, match="HEAD"):
            await compete(repo, "solve", ["main.py"], Models([]), reproducer=bad)
    assert len((await _git(repo, "worktree", "list")).splitlines()) == 1


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires bubblewrap")
async def test_check_crash_does_not_reach_reviewer(repo):
    models = Models([41, 42])
    report = await compete(repo, "solve", ["main.py"], models, reproducer="""
from main import answer
if answer == 0:
    raise SystemExit(10)
raise RuntimeError("broken candidate")
""")
    assert [row["status"] for row in report["candidates"]] == ["check_error", "check_error"]
    assert not models.review and not report["patch"]
