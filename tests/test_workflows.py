import json

import pytest
from typer.testing import CliRunner

from argo import cli
from argo.config import ArgoConfig
from argo.core.types import ToolResult
from argo.tools.base import ToolContext, ToolRegistry
from argo.workflows.core import Workflow, WorkflowStep, _substitute, preview_workflow, run_workflow


class FakeRegistry:
    def __init__(self):
        self.calls = []

    async def execute(self, name, args):
        self.calls.append((name, args))
        if args.get("fail"):
            return ToolResult("boom", is_error=True)
        if name == "echo":
            return ToolResult(f"echo: {args.get('text')}")
        return ToolResult("ok")


def test_substitution_recurses():
    out = _substitute({"a": "{{x}}", "b": ["{{y}}", "lit"], "c": "pre {{x}} post"},
                      {"x": "X", "y": 3})
    assert out == {"a": "X", "b": [3, "lit"], "c": "pre X post"}


@pytest.mark.asyncio
async def test_workflow_runs_saves_vars_and_asserts():
    wf = Workflow(name="t", params=[{"name": "who", "required": True}],
                  steps=[WorkflowStep(tool="echo", args={"text": "hi {{who}}"}, save_as="first"),
                         WorkflowStep(tool="echo", args={"text": "{{first}}"}, expect_contains="hi bob")])
    reg = FakeRegistry()
    run = await run_workflow(wf, {"who": "bob"}, reg)
    assert run.ok
    assert run.variables["first"] == "echo: hi bob"


@pytest.mark.asyncio
async def test_workflow_missing_param_and_retry():
    wf = Workflow(name="t", params=[{"name": "p", "required": True}],
                  steps=[WorkflowStep(tool="echo", args={"text": "{{p}}"})])
    run = await run_workflow(wf, {}, FakeRegistry())
    assert not run.ok and "missing required" in run.error

    wf2 = Workflow(name="t2", steps=[WorkflowStep(tool="echo", args={"text": "a", "fail": True}, retries=1)])
    reg = FakeRegistry()
    run2 = await run_workflow(wf2, {}, reg)
    assert not run2.ok
    assert len(reg.calls) == 2


def test_browser_trace_digest_keeps_page_url_and_healed_selector():
    from argo.workflows.synth import _trace_digest

    result = ("healed selector '#email-field' -> 'input[name=\"email\" i]'\n"
              "click ok. URL: http://127.0.0.1:8000/dashboard\nScreenshot: /tmp/x.png")
    digest = _trace_digest([{"type": "tool", "name": "computer",
                             "args": {"action": "click", "selector": "#email-field"},
                             "result": result, "is_error": False}])
    assert digest[0]["after_url"] == "http://127.0.0.1:8000/dashboard"
    assert digest[0]["healed_selector"] == 'input[name="email" i]'
    plain = _trace_digest([{"type": "tool", "name": "bash", "args": {}, "result": "ok"}])
    assert "after_url" not in plain[0] and "healed_selector" not in plain[0]


def test_preview_keeps_runtime_values_distinct_from_resolved_and_missing_inputs(tmp_path):
    cfg = ArgoConfig(workspace=tmp_path)
    reg = ToolRegistry(ToolContext(cfg), allow={"read", "write"})

    def unexpected_dispatch(*args, **kwargs):
        pytest.fail("preview dispatched a tool")

    reg.add("read", "Read", {}, unexpected_dispatch, read_only=True)
    reg.add("write", "Write", {}, unexpected_dispatch)
    reg.add("blocked", "Blocked", {}, unexpected_dispatch)
    wf = Workflow(name="preview", params=[
        {"name": "count", "default": 2}, {"name": "prior", "default": "default"},
        {"name": "api_key"},
    ], steps=[
        WorkflowStep("read", {"count": "{{count}}", "prior": "{{prior}}"}, save_as="prior"),
        WorkflowStep("write", {"payload": ["{{prior}}", "{{prior.path}}", "{{api_key}}", "{{unknown}}"]},
                     retries=1, on_error="continue"),
        WorkflowStep("blocked"),
        WorkflowStep("unregistered"),
    ])
    preview = preview_workflow(wf, {"count": 3, "api_key": "private-demo-value"}, reg)
    first, second, third, fourth = preview["steps"]
    assert preview["params"] == {"count": 3, "prior": "default", "api_key": "***"}
    assert first["args"] == {"count": 3, "prior": "default"}
    assert first["effect"] == "read_only"
    assert second["effect"] == "may_have_side_effects"
    assert second["args"]["payload"] == ["{{prior}}", "{{prior.path}}", "***", "{{unknown}}"]
    assert second["runtime_inputs"] == {"prior": 1, "prior.path": 1}
    assert second["unbound_inputs"] == ["unknown"]
    assert second["max_attempts"] == 2 and second["on_error"] == "continue"
    assert third["effect"] == "not_allowed" and fourth["effect"] == "unknown"
    assert preview_workflow(wf, {}, reg)["missing_params"] == ["api_key"]


def test_workflow_cli_preview_has_no_action_and_run_json_explains_failed_expectation(tmp_path, monkeypatch):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions",
                     workflow_dir=tmp_path / "workflows", skill_dir=tmp_path / "skills",
                     spool_dir=tmp_path / "spool", index_dir=tmp_path / "index")
    cfg.ensure_dirs()
    monkeypatch.setattr(cli, "_cfg", lambda *args: cfg)
    wf = Workflow(name="output", params=[{"name": "text"}], steps=[
        WorkflowStep("write_file", {"path": "output.txt", "content": "{{text}}"}),
        WorkflowStep("read_file", {"path": "output.txt"}, expect_contains="wrong text"),
        WorkflowStep("write_file", {"path": "later.txt", "content": "later"}),
    ])
    wf.save(cfg.workflow_dir)
    runner = CliRunner()
    args = ["output", "-p", "text=the supplied text"]
    result = runner.invoke(cli.app, ["workflow", "preview", *args])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["steps"][0]["args"]["content"] == "the supplied text"
    assert not (tmp_path / "output.txt").exists() and not list(cfg.session_dir.iterdir())
    missing = runner.invoke(cli.app, ["workflow", "preview", "output"])
    assert missing.exit_code == 1 and json.loads(missing.stdout)["missing_params"] == ["text"]

    applied = runner.invoke(cli.app, ["workflow", "run", *args, "--json"])
    assert applied.exit_code == 1, applied.output
    report = json.loads(applied.stdout)
    assert (tmp_path / "output.txt").read_text() == "the supplied text"
    assert report["steps"][1]["error"] == "output did not contain 'wrong text'"
    assert report["steps"][1]["attempts"] == 1
    assert report["remaining_steps"] == 1 and not (tmp_path / "later.txt").exists()
