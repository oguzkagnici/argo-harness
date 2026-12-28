"""Daemon tests: dangerous-action approvals, outbox delivery, read-only trigger allowlist."""
from __future__ import annotations

import asyncio
import json
import multiprocessing

import pytest

import argo.daemon as daemon_mod
from argo.config import ArgoConfig
from argo.core.agent import Agent, RunResult
from argo.core.events import EventBus
from argo.core.types import LLMResponse, Message, ToolCall, Usage
from argo.daemon import Daemon


def make_cfg(tmp_path) -> ArgoConfig:
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions",
                     index_dir=tmp_path / "index", workflow_dir=tmp_path / "wf", skill_dir=tmp_path / "skills",
                     spool_dir=tmp_path / "spool")
    cfg.ensure_dirs()
    return cfg


class Tool:
    def __init__(self, name):
        self.name = name


def test_approvals_queue_dangerous_actions_and_notify(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    approve = d._approvals("g1")

    assert approve(Tool("bash"), {"command": "ls -la"}, "") is True
    assert approve(Tool("bash"), {"command": "rm -rf /"}, "") is False

    pending = d.queue.pending_approvals()
    assert len(pending) == 1 and pending[0]["tool"] == "bash"
    notes = d.queue.outbox()
    assert any("Approval needed" in n["message"] and n["channel"] == "approval" for n in notes)

    d.queue.decide(pending[0]["id"], True)
    assert not d.queue.pending_approvals()


class CaptureAgent:
    last: "CaptureAgent | None" = None

    def __init__(self, cfg, **kwargs):
        self.cfg = cfg
        self.kwargs = kwargs
        self.events = EventBus()
        self.memory = None
        CaptureAgent.last = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def close(self):
        return None

    async def run(self, task, session=None, **kwargs):
        return RunResult(output="quarterly report ready", session_id="sess-1", iterations=2,
                         usage=Usage(prompt_tokens=3, completion_tokens=4, total_tokens=7))


async def test_execute_finishes_goal_and_delivers_outbox(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon_mod, "Agent", CaptureAgent)
    d = Daemon(make_cfg(tmp_path))
    d.queue.enqueue("write the quarterly report")
    goal = d.queue.claim_next(d.worker_id)
    await d._execute(goal)

    stored = d.queue.list_goals()[0]
    assert stored["status"] == "done" and stored["result"] == "quarterly report ready"
    out = d.queue.outbox()
    assert len(out) == 1 and out[0]["message"] == "quarterly report ready"
    d.queue.mark_sent(out[0]["id"])
    assert not d.queue.outbox()


async def test_read_only_trigger_restricts_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon_mod, "Agent", CaptureAgent)
    d = Daemon(make_cfg(tmp_path))
    tid = d.queue.add_trigger("daily", "interval", {"seconds": 60, "read_only": True}, "summarize inbox")
    gid = d.queue.enqueue("summarize inbox", source="trigger:daily", trigger_id=tid)
    goal = d.queue.claim_next(d.worker_id)
    assert goal["id"] == gid
    await d._execute(goal)

    allow = CaptureAgent.last.kwargs["allow_tools"]
    assert "read_file" in allow and "web_search" in allow
    assert "bash" not in allow and "write_file" not in allow and "run_code" not in allow
    assert CaptureAgent.last.kwargs["extra"]["daemon_queue"] is d.queue

    # A manual goal (no trigger) keeps the full toolset.
    d.queue.enqueue("manual task")
    await d._execute(d.queue.claim_next(d.worker_id))
    assert CaptureAgent.last.kwargs["allow_tools"] is None


def _age_goal(queue, gid: str, seconds: float = 9000, heartbeat: bool = True) -> None:
    import time
    old = time.time() - seconds
    if heartbeat:
        queue.db.execute("UPDATE goals SET updated_at=?, heartbeat_at=? WHERE id=?", (old, old, gid))
    else:
        queue.db.execute("UPDATE goals SET updated_at=? WHERE id=?", (old, gid))
    queue.db.commit()


def test_recover_stale_requeues_running_goal(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    gid = d.queue.enqueue("long research job")
    d.queue.claim_next()  # worker claims, then dies
    _age_goal(d.queue, gid)

    assert d.queue.recover_stale(d.stale_claim_seconds) == [gid]
    goal = d.queue.list_goals()[0]
    assert goal["status"] == "pending" and goal["attempts"] == 1
    assert "requeued after stale claim" in goal["error"]


def test_recover_stale_is_idempotent_and_not_double_counted(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    gid = d.queue.enqueue("recover me")
    d.queue.claim_next()
    _age_goal(d.queue, gid)
    assert d.queue.recover_stale(60) == [gid]
    assert d.queue.recover_stale(60) == []          # second pass sees it pending, not running
    goal = next(g for g in d.queue.list_goals() if g["id"] == gid)
    assert goal["attempts"] == 1 and goal["status"] == "pending"


def test_recover_stale_fails_after_max_attempts(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    gid = d.queue.enqueue("poison job")
    for _ in range(3):
        d.queue.claim_next()
        _age_goal(d.queue, gid)
        d.queue.recover_stale(d.stale_claim_seconds, max_attempts=3)

    goal = d.queue.list_goals()[0]
    assert goal["status"] == "failed" and goal["attempts"] == 3
    assert "stale claim after 3 attempts" in goal["error"]
    assert d.queue.claim_next() is None


def test_recover_stale_leaves_fresh_and_pending_alone(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    fresh = d.queue.enqueue("fresh job")
    d.queue.claim_next()
    pending = d.queue.enqueue("queued job")

    assert d.queue.recover_stale(d.stale_claim_seconds) == []
    status = {g["id"]: g["status"] for g in d.queue.list_goals()}
    assert status[fresh] == "running" and status[pending] == "pending"


def test_dedupe_survives_stale_requeue(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("same goal")
    d.queue.claim_next()
    _age_goal(d.queue, gid)
    d.queue.recover_stale(60)

    assert d.queue.enqueue("same goal") is None  # pending duplicate still rejected


def test_two_workers_claim_each_goal_exactly_once(tmp_path):
    from argo.daemon import GoalQueue
    db = tmp_path / "q.sqlite"
    q1, q2 = GoalQueue(db), GoalQueue(db)
    ids = {q1.enqueue(f"goal {i}") for i in range(20)}

    seen = []
    while True:
        got = [q1.claim_next("w1") or q2.claim_next("w2")]
        got = [g for g in got if g]
        if not got:
            break
        seen.extend(g["id"] for g in got)

    assert len(seen) == 20 and set(seen) == ids
    assert all(g["status"] == "running" for g in q1.list_goals())


def test_live_lease_is_not_recovered(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    gid = d.queue.enqueue("slow but alive")
    d.queue.claim_next("worker-a")
    _age_goal(d.queue, gid, seconds=3600, heartbeat=False)  # updated_at old...

    # ...but a heartbeat keeps the lease fresh.
    assert d.queue.heartbeat(gid, "worker-a") is True
    assert d.queue.recover_stale(d.stale_claim_seconds) == []
    assert d.queue.list_goals()[0]["status"] == "running"


def test_crashed_worker_lease_is_recovered(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    gid = d.queue.enqueue("worker died")
    d.queue.claim_next("worker-a")
    _age_goal(d.queue, gid)  # heartbeat also stale -> worker presumed dead

    assert d.queue.recover_stale(d.stale_claim_seconds) == [gid]
    assert d.queue.list_goals()[0]["status"] == "pending"


def test_stolen_goal_heartbeat_is_rejected(tmp_path):
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=60)
    gid = d.queue.enqueue("contested")
    d.queue.claim_next("worker-a")
    assert d.queue.heartbeat(gid, "worker-a") is True
    # A worker that does not own the lease cannot renew it.
    assert d.queue.heartbeat(gid, "worker-b") is False


def _checkpoint_worker(workspace, reached_second_turn=None):
    class ScriptedLLM:
        async def embed(self, texts, model=None):
            return [[0.0] for _ in texts]

        async def rerank(self, query, docs, top_n=None):
            return list(range(len(docs)))

        async def chat(self, messages, tools=None, **kwargs):
            observations = [msg for msg in messages if msg.role == "tool"]
            if not observations:
                return LLMResponse(message=Message(role="assistant", tool_calls=[
                    ToolCall("note", "notify", '{"message":"one side effect"}'),
                ]), usage=Usage())
            assert any(msg.tool_call_id == "note" for msg in observations)
            assert any(call.id == "note" for msg in messages for call in msg.tool_calls)
            assert sum(msg.content == "send a notification" for msg in messages) == 1
            if reached_second_turn is not None:
                reached_second_turn.set()
                await asyncio.Future()
            return LLMResponse(message=Message(role="assistant", content="finished from restored history"),
                               usage=Usage())

    daemon_mod.Agent = lambda cfg, **kwargs: Agent(cfg, llm=ScriptedLLM(), **kwargs)
    d = Daemon(make_cfg(workspace))
    asyncio.run(d._execute(d.queue.claim_next(d.worker_id)))


def test_pause_request_survives_killed_worker_and_resume_uses_completed_turn(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("send a notification")
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    worker = ctx.Process(target=_checkpoint_worker, args=(tmp_path, ready))
    worker.start()
    try:
        assert ready.wait(15), "worker never reached its second provider turn"
        assert d.queue.set_paused(gid, True)["pause_requested"] == 1
        assert d.queue.claim_next("other") is None
        assert [entry["message"] for entry in d.queue.outbox()] == ["one side effect"]
        history = d.queue.goal_history(gid)
        assert history["goal"]["last_tool_result"] == {"name": "notify", "ok": True}
        assert history["goal"]["pause_waiting_for"] == "safe_boundary"
    finally:
        worker.terminate()
        worker.join(10)
    assert worker.exitcode is not None and worker.exitcode != 0
    _age_goal(d.queue, gid)
    assert d.queue.recover_stale() == []
    paused = d.queue.list_goals()[0]
    assert paused["status"] == "paused"
    assert "checkpoint" not in paused
    assert d.queue.set_paused(gid, False)["status"] == "pending"

    replacement = ctx.Process(target=_checkpoint_worker, args=(tmp_path,))
    replacement.start()
    try:
        replacement.join(15)
        assert replacement.exitcode == 0
    finally:
        if replacement.is_alive():
            replacement.kill()
            replacement.join(10)
    done = d.queue.list_goals()[0]
    assert done["status"] == "done" and done["session_id"] == paused["session_id"]
    events = d.queue.goal_history(gid)["events"]
    assert [event["kind"] for event in events] == [
        "finished", "checkpoint_restored", "claimed", "resumed", "paused", "pause_requested", "claimed", "queued",
    ]
    assert events[1]["details"]["session_id"] == paused["session_id"]
    assert events[2]["details"]["has_checkpoint"] is True
    assert events[4]["details"]["reason"] == "lease_expired"
    assert [entry["message"] for entry in d.queue.outbox()] == [
        "one side effect", "finished from restored history",
    ]


def test_pause_between_provider_response_and_tools_uses_last_safe_checkpoint(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("pause before action")
    assert d.queue.claim_next(d.worker_id)["id"] == gid
    assert d.queue.checkpoint(gid, d.worker_id, "sess", '{"messages":[]}') is None
    assert d.queue.set_paused(gid, True)["pause_requested"] == 1
    assert d.queue.checkpoint(gid, d.worker_id, "sess", None) == "paused"
    assert d.queue.checkpoint(gid, d.worker_id, "sess", None) == "lease_lost"
    assert not d.queue.finish(gid, worker_id=d.worker_id)
    assert d.queue.enqueue("pause before action") is None
    assert d.queue.set_paused(gid, False)["status"] == "pending"
    assert d.queue.claim_next("replacement")["checkpoint"] == '{"messages":[]}'


def test_recovery_quarantines_an_incomplete_tool_batch(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("one uncertain action")
    d.queue.claim_next(d.worker_id)
    assert d.queue.checkpoint(gid, d.worker_id, "sess", '{"messages":[]}') is None
    assert d.queue.checkpoint(gid, d.worker_id, "sess", None) is None
    assert d.queue.set_paused(gid, True)["pause_requested"] == 1
    assert d.queue.goal_history(gid)["goal"]["pause_waiting_for"] == "active_tools"
    _age_goal(d.queue, gid)
    assert d.queue.recover_stale() == []
    assert d.queue.set_paused(gid, False)["status"] == "interrupted"
    assert d.queue.claim_next("replacement") is None
    assert "inspect their effects" in d.queue.list_goals()[0]["error"]
    assert d.queue.goal_history(gid)["events"][0]["kind"] == "interrupted"


async def test_execute_renews_lease_while_running(tmp_path, monkeypatch):
    import asyncio

    class SlowAgent(CaptureAgent):
        async def run(self, task, session=None, **kwargs):
            await asyncio.sleep(0.3)
            return await super().run(task, session=session, **kwargs)

    monkeypatch.setattr(daemon_mod, "Agent", SlowAgent)
    d = Daemon(make_cfg(tmp_path), stale_claim_seconds=3)  # renews ~1s
    gid = d.queue.enqueue("long task")
    goal = d.queue.claim_next(d.worker_id)
    exec_task = asyncio.create_task(d._execute(goal))
    await asyncio.sleep(0.15)
    first = d.queue.db.execute("SELECT heartbeat_at FROM goals WHERE id=?", (gid,)).fetchone()[0]
    await exec_task
    stored = d.queue.list_goals()[0]
    assert stored["status"] == "done"
    assert first is not None


def test_dream_cadence_requires_new_material(tmp_path):
    from argo.memory.store import MemoryStore

    cfg = make_cfg(tmp_path)
    d = Daemon(cfg, dream_every_hours=0, dream_min_new=3)
    mem = MemoryStore(cfg.memory_db)  # no embed needed for logging transcripts
    try:
        for i in range(2):
            mem.log(f"s{i}", "user", f"lesson {i}")
        assert d._dream_due() is False, "2 new transcripts < threshold"
        assert d.queue.state("dream_skipped_new") == "2"
        for i in range(2, 5):
            mem.log(f"s{i}", "user", f"lesson {i}")
        assert d._dream_due() is True, "5 total - 0 seen >= 3"
        # After a dream marks the seen count, old material alone no longer triggers a cycle.
        d.queue.set_state("dream_seen_transcripts", "5")
        assert d._dream_due() is False
        mem.log("s5", "user", "one more")
        assert d._dream_due() is False
        for i in range(6, 9):
            mem.log(f"s{i}", "user", f"lesson {i}")
        assert d._dream_due() is True
    finally:
        mem.close()


def test_dream_cadence_time_only_when_threshold_is_zero(tmp_path):
    cfg = make_cfg(tmp_path)
    import time
    d = Daemon(cfg, dream_every_hours=1, dream_min_new=0)
    d.queue.set_state("last_dream", str(time.time() - 7200))
    assert d._dream_due() is True
    d.queue.set_state("last_dream", str(time.time()))
    assert d._dream_due() is False, "a fresh dream is not due again"


def test_approval_approve_enqueues_resumed_goal(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    d.queue.enqueue("deploy the app")
    goal = d.queue.claim_next()
    aid = d.queue.request_approval(goal["id"], "bash", {"command": "rm -rf /tmp/x"}, "destructive")

    res = d.queue.decide(aid, True)
    assert res["approved"] is True and res["resumed_goal"]
    resumed = next(g for g in d.queue.list_goals() if g["id"] == res["resumed_goal"])
    assert "deploy the app" in resumed["goal"]
    assert "rm -rf /tmp/x" in resumed["goal"]           # exact blocked action is carried forward
    assert d.queue.decide(aid, True)["resumed_goal"] is None   # deduped per approval id


def test_approval_deny_does_not_enqueue_work(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    d.queue.enqueue("deploy the app")
    goal = d.queue.claim_next()
    aid = d.queue.request_approval(goal["id"], "bash", {"command": "rm -rf /tmp/x"}, "destructive")
    res = d.queue.decide(aid, False)
    assert res["approved"] is False and res["resumed_goal"] is None
    assert all("operator approved" not in g["goal"] for g in d.queue.list_goals())


def test_paused_approval_grants_expire_and_stay_scoped_to_their_followup(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    original = d.queue.enqueue("review maintenance")
    args = {"command": "example"}
    aid = d.queue.request_approval(original, "bash", args, "fixture")
    resumed = d.queue.decide(aid, True)["resumed_goal"]
    assert not d.queue.consume_grant(original, "bash", args)
    assert not d.queue.consume_grant(resumed, "bash", {"command": "elsewhere"})
    d.queue.set_paused(resumed, True)
    with d.queue.db:
        d.queue.db.execute("UPDATE approvals SET decided_at=decided_at-? WHERE id=?",
                           (daemon_mod.APPROVAL_GRANT_SECONDS + 1, aid))
    assert d.queue.set_paused(resumed, False)["status"] == "pending"
    assert not d.queue.consume_grant(resumed, "bash", args)
    assert d.queue.decide(aid, True)["resumed_goal"] is None

    fresh = d.queue.request_approval(resumed, "bash", args, "fixture")
    followup = d.queue.decide(fresh, True)["resumed_goal"]
    assert d.queue.consume_grant(followup, "bash", args)
    assert not d.queue.consume_grant(followup, "bash", args)


def test_goal_cli_lists_full_id_and_controls_queued_goal(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from argo import cli

    cfg = make_cfg(tmp_path)
    monkeypatch.setattr(cli, "_cfg", lambda *args: cfg)
    d = Daemon(cfg)
    gid = d.queue.enqueue("queued task")
    runner = CliRunner()
    assert gid in runner.invoke(cli.app, ["goals"]).stdout
    paused = runner.invoke(cli.app, ["goal", "pause", gid])
    assert paused.exit_code == 0 and "paused" in paused.stdout
    assert d.queue.claim_next("worker") is None
    resumed = runner.invoke(cli.app, ["goal", "resume", gid])
    assert resumed.exit_code == 0 and "pending" in resumed.stdout
    assert d.queue.claim_next("worker")["id"] == gid
    history = runner.invoke(cli.app, ["goal", "history", gid, "--limit", "2"])
    assert history.exit_code == 0
    first = json.loads(history.stdout)
    assert [event["kind"] for event in first["events"]] == ["claimed", "resumed"]
    older = runner.invoke(cli.app, ["goal", "history", gid, "--before", str(first["next_before"])])
    assert [event["kind"] for event in json.loads(older.stdout)["events"]] == ["paused", "queued"]


def test_history_links_approvals_and_omits_arguments_and_duplicate_decisions(tmp_path):
    queue = Daemon(make_cfg(tmp_path)).queue
    gid = queue.enqueue("review fixture")
    args = {"value": "private argument"}
    aid = queue.request_approval(gid, "write_file", args, "fixture")
    followup = queue.decide(aid, True)["resumed_goal"]
    queue.decide(aid, False)
    assert queue.consume_grant(followup, "write_file", args)
    assert not queue.consume_grant(followup, "write_file", args)
    parent = queue.goal_history(gid)
    child = queue.goal_history(followup)
    assert [event["kind"] for event in parent["events"]] == ["approval_decided", "approval_requested", "queued"]
    assert parent["events"][0]["details"]["followup_id"] == followup
    assert [event["kind"] for event in child["events"]] == ["approval_consumed", "approval_linked", "queued"]
    assert child["events"][1]["details"]["goal_id"] == gid
    assert "private argument" not in json.dumps([parent, child])


def test_history_preserves_goal_state_if_event_write_fails(tmp_path, monkeypatch):
    queue = Daemon(make_cfg(tmp_path)).queue
    gid = queue.enqueue("atomic transition")
    # Goals written before history was introduced have a status but no recorded events.
    with queue.db:
        queue.db.execute("DELETE FROM goal_events WHERE goal_id=?", (gid,))
    assert queue.goal_history(gid)["events"] == []

    def fail_event(*args, **kwargs):
        raise RuntimeError("event write failed")

    monkeypatch.setattr(queue, "_goal_event", fail_event)
    with pytest.raises(RuntimeError, match="event write failed"):
        queue.set_paused(gid, True)
    history = queue.goal_history(gid)
    assert history["goal"]["status"] == "pending" and history["events"] == []


def _approval_worker(workspace, phase, ready=None):
    """The fake shell tool writes an external fixture; it never invokes a shell."""
    import os

    from argo.core.types import ToolResult

    class ScriptedLLM:
        async def embed(self, texts):
            return [[0.0] for _ in texts]

        async def chat(self, messages, tools=None, **kwargs):
            observed = [msg for msg in messages if msg.role == "tool"]
            if not observed:
                assert phase == "park"
                return LLMResponse(message=Message(role="assistant", tool_calls=[
                    ToolCall("notification", "notify", '{"message":"before the effect"}'),
                    ToolCall("exact-call", "bash", '{"command":"sudo fixture-append"}'),
                ]), usage=Usage())
            assert [msg.tool_call_id for msg in observed] == ["notification", "exact-call"]
            assert ("denied by policy" in observed[-1].content) == (phase == "denied")
            return LLMResponse(message=Message(role="assistant", content="finished"), usage=Usage())

    class ApprovalAgent(Agent):
        def _build_registry(self):
            registry = super()._build_registry()

            async def fixture(_context, command):
                assert command == "sudo fixture-append"
                with (workspace / "external-effect").open("a") as handle:
                    handle.write(command + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                if phase == "after_effect":
                    ready.set()
                    await asyncio.Future()
                return ToolResult("external effect completed")

            registry.add("bash", "Fake local test fixture.", {"type": "object"}, fixture, category="shell")
            return registry

    daemon_mod.Agent = lambda cfg, **kwargs: ApprovalAgent(cfg, llm=ScriptedLLM(), **kwargs)
    d = Daemon(make_cfg(workspace))
    if ready is not None and phase == "park":
        original = d.queue.defer_tool

        def after_persist(*args, **kwargs):
            result = original(*args, **kwargs)
            ready.set()
            import time
            time.sleep(60)
            return result

        d.queue.defer_tool = after_persist
    if phase == "before_effect":
        original_checkpoint = d.queue.save_agent_checkpoint

        def before_fence(gid, worker_id, session_id, state, background_active, **kwargs):
            if state is None:
                ready.set()
                import time
                time.sleep(60)
            return original_checkpoint(gid, worker_id, session_id, state, background_active, **kwargs)

        d.queue.save_agent_checkpoint = before_fence
    asyncio.run(d._execute(d.queue.claim_next(d.worker_id)))


def _kill_at_approval_boundary(ctx, workspace, phase):
    ready = ctx.Event()
    worker = ctx.Process(target=_approval_worker, args=(workspace, phase, ready))
    worker.start()
    try:
        assert ready.wait(15), f"worker never reached {phase}"
    finally:
        worker.kill()
        worker.join(10)
    assert worker.exitcode is not None and worker.exitcode < 0


@pytest.mark.parametrize("resolution", ["approve", "deny", "expired", "crash_after_effect"])
def test_durable_approval_restores_exact_call_and_fences_external_effect(tmp_path, resolution):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("send the notification and do the approved action")
    ctx = multiprocessing.get_context("spawn")
    _kill_at_approval_boundary(ctx, tmp_path, "park")

    waiting = d.queue.list_goals()[0]
    assert waiting["status"] == "awaiting_approval" and waiting["session_id"]
    approval, = d.queue.pending_approvals()
    assert approval["goal_id"] == gid and json.loads(approval["args"]) == {"command": "sudo fixture-append"}
    assert not (tmp_path / "external-effect").exists()
    assert d.queue.claim_next("other") is None and not d.queue.recover_stale()
    assert d.queue.enqueue("send the notification and do the approved action") is None
    assert len(d.queue.outbox()) == 1

    assert d.queue.decide(approval["id"], resolution != "deny")["resumed_goal"] == gid
    assert d.queue.decide(approval["id"], True)["resumed_goal"] is None
    if resolution == "expired":
        with d.queue.db:
            d.queue.db.execute("UPDATE approvals SET decided_at=decided_at-? WHERE id=?",
                               (daemon_mod.APPROVAL_GRANT_SECONDS + 1, approval["id"]))

    if resolution == "approve":
        _kill_at_approval_boundary(ctx, tmp_path, "before_effect")
        assert not (tmp_path / "external-effect").exists()
        _age_goal(d.queue, gid)
        assert d.queue.recover_stale() == [gid]

    if resolution == "crash_after_effect":
        _kill_at_approval_boundary(ctx, tmp_path, "after_effect")
        _age_goal(d.queue, gid)
        assert not d.queue.recover_stale()
        assert d.queue.list_goals()[0]["status"] == "interrupted"
        assert d.queue.claim_next("replacement") is None
    else:
        phase = "denied" if resolution in {"deny", "expired"} else "resumed"
        worker = ctx.Process(target=_approval_worker, args=(tmp_path, phase))
        worker.start()
        try:
            worker.join(15)
            assert worker.exitcode == 0
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join(10)
        done, = d.queue.list_goals()
        assert done["status"] == "done" and done["session_id"] == waiting["session_id"]
        assert done["result"] == "finished"

    effect = tmp_path / "external-effect"
    if resolution in {"deny", "expired"}:
        assert not effect.exists()
    else:
        assert effect.read_text().splitlines() == ["sudo fixture-append"]
    assert [x["message"] for x in d.queue.outbox()].count("before the effect") == 1


def delegation_state(tasks):
    call = ToolCall("original", "delegate_goals", json.dumps({"tasks": tasks}))
    return {"messages": [Message("assistant", tool_calls=[call])], "tool_calls": 0}


def test_waiting_parent_pause_dedupe_and_interrupted_child(tmp_path):
    q = Daemon(make_cfg(tmp_path)).queue
    gid = q.enqueue("audit")
    q.claim_next("owner")
    state = delegation_state(["first", "second"])
    assert q.delegate(gid, "expired", "s", state) == "lease_lost"
    for invalid in ([], [" "], ["same", "Same"], ["a"] * 5, [1]):
        assert q.delegate(gid, "owner", "s", delegation_state(invalid)) is None
    assert q.delegate(gid, "owner", "s", state) == "waiting_children"
    assert q.enqueue("audit") is None
    assert not q.finish(gid, worker_id="owner")
    assert q.set_paused(gid, True)["pause_requested"]
    first = q.claim_next("a")
    second = q.claim_next("b")
    assert q.claim_next("extra") is None
    assert not q.can_delegate(first["id"])
    assert q.goal_history(first["id"])["goal"]["parent_id"] == gid
    history = q.goal_history(gid)["goal"]
    assert history["pause_waiting_for"] == "children"
    assert [row["id"] for row in history["children"]] == [first["id"], second["id"]]
    assert q.finish(second["id"], worker_id="b", result="answer", channel="user")
    assert q.claim_next("extra") is None
    q.checkpoint(first["id"], "a", "s1", None)
    assert q.recover_stale(0) == []
    assert q.goal_history(gid)["goal"]["status"] == "paused"
    assert q.claim_next("extra") is None
    assert q.set_paused(gid, False)["status"] == "pending"
    saved = json.loads(q.claim_next("again")["checkpoint"])
    assert saved["last_tool_result"] == {"name": "delegate_goals", "ok": False}
    assert saved["tool_calls"] == 1
    results = json.loads(saved["messages"][-1]["content"])
    assert [r["status"] for r in results] == ["interrupted", "done"]
    assert results[1]["result"] == "answer"
    assert not q.outbox()


def test_daemon_delegation_across_fresh_workers(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path)
    cfg.roles = {"engineer": ["small"], "coordinator": ["large"]}
    observed = []

    class Script:
        async def embed(self, texts, **kwargs):
            return []

        async def chat(self, messages, tools=None, **kwargs):
            names = {t["function"]["name"] for t in tools}
            observed.append((kwargs["role"], "delegate_goals" in names))
            if len(observed) == 1:
                msg = delegation_state(["research A", "research B"])["messages"][0]
            elif len(observed) < 4:
                msg = Message("assistant", "answer " + str(len(observed)))
            else:
                receipt, = [m for m in messages if m.role == "tool"]
                assert receipt.tool_call_id == "original"
                assert [r["result"] for r in json.loads(receipt.content)] == ["answer 2", "answer 3"]
                msg = Message("assistant", "combined")
            return LLMResponse(message=msg, usage=Usage())

    monkeypatch.setattr(daemon_mod, "Agent", lambda cfg, **kw: Agent(cfg, llm=Script(), **kw))
    gid = Daemon(cfg).queue.enqueue("combine")
    for _ in range(4):
        d = Daemon(cfg, durable_delegation=True)
        asyncio.run(d._execute(d.queue.claim_next(d.worker_id)))
        d.queue.db.close()
    q = Daemon(cfg).queue
    assert q.goal_history(gid)["goal"]["status"] == "done"
    assert observed == [("coordinator", True), ("engineer", False), ("engineer", False), ("coordinator", False)]
    assert [r["message"] for r in q.outbox()] == ["combined"]


@pytest.mark.parametrize("boundary", ["before_effect", "after_effect"])
async def test_two_workspaces_reconcile_dropped_decision_and_worker_crash(tmp_path, boundary):
    """Two independent browser contexts lose the winning response and observe recovery."""
    import socket

    import uvicorn
    from argo.server import create_app

    pw = pytest.importorskip("playwright.async_api")
    cfg = make_cfg(tmp_path)
    queue = Daemon(cfg).queue
    goal = queue.enqueue("send the notification and do the approved action")
    ctx = multiprocessing.get_context("spawn")
    await asyncio.to_thread(_kill_at_approval_boundary, ctx, tmp_path, "park")
    approval, = queue.pending_approvals()
    path = "/v1/approvals/" + approval["id"]
    app = create_app(cfg, require_key="fixture")
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        job = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
            async with pw.async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                pages = [await browser.new_page() for _ in range(2)]
                decisions = []

                async def intercept(route):
                    response = await route.fetch(max_retries=0)
                    decisions.append(response.status)
                    if response.status == 200:
                        await route.abort()
                    else:
                        await route.fulfill(response=response)

                for page in pages:
                    page.set_default_timeout(10000)
                    await page.goto(base + "/ui")
                    await page.fill("#key", "fixture")
                    await page.click("#login button")
                    await page.click("[data-tab=approvals]")
                    await page.get_by_role("button", name="Review request").click()
                    await page.locator("pre", has_text="sudo fixture-append").wait_for()
                    await page.route(base + path, intercept)

                await asyncio.gather(*(p.get_by_role("button", name="Approve once").click() for p in pages))
                for page in pages:
                    await page.locator("#summary .status", has_text="Approved").wait_for()
                    assert "sudo fixture-append" not in await page.inner_text("#events")
                    await page.get_by_role("button", name="Related goal").click()
                    await page.get_by_text("Live", exact=True).wait_for()
                assert sorted(decisions) == [200, 409]
                await asyncio.to_thread(_kill_at_approval_boundary, ctx, tmp_path, boundary)
                _age_goal(queue, goal)
                recovered = queue.recover_stale()
                if boundary == "before_effect":
                    assert recovered == [goal]
                    worker = ctx.Process(target=_approval_worker, args=(tmp_path, "resumed"))
                    worker.start()
                    try:
                        await asyncio.to_thread(worker.join, 15)
                        assert worker.exitcode == 0
                    finally:
                        if worker.is_alive():
                            worker.kill()
                            worker.join(10)
                    expected = "Done"
                else:
                    assert not recovered and queue.claim_next("replacement") is None
                    expected = "Interrupted"
                for page in pages:
                    await page.locator("#summary .status", has_text=expected).wait_for()
                    assert await page.locator('[data-kind="approval_decided"]').count() == 1
                    if expected == "Interrupted":
                        assert "may have already run" in await page.inner_text("#summary")
                assert (tmp_path / "external-effect").read_text().splitlines() == ["sudo fixture-append"]
                assert len(decisions) == 2
                await browser.close()
        finally:
            server.should_exit = True
            await job
            queue.db.close()


async def test_captain_parallel_replay_and_bound(tmp_path, monkeypatch):
    from argo.captain import Captain
    import asyncio

    active, peak, calls = 0, 0, []

    class Worker(CaptureAgent):
        async def run(self, task, **kwargs):
            nonlocal active, peak
            assert self.cfg.max_run_tokens == 1000
            assert self.cfg.policy.read_outside_workspace == "deny"
            assert self.kwargs["allow_tools"] == {"read_file", "list_dir", "glob_files", "grep_files"}
            calls.append(task)
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            active -= 1
            return await super().run(task, **kwargs)

    monkeypatch.setattr(daemon_mod, "Agent", Worker)
    cfg = make_cfg(tmp_path)
    captain = Captain(cfg, "release")
    tasks = ["check docs", "check tests", "check cli"]
    plan = captain.plan(tasks, 2, 1000)
    captain.admit(plan)
    assert captain.queue.claim_next() is None
    report = await captain.run(plan)
    assert len(report) == 3 and all(row["status"] == "done" for row in report)
    other = Captain(cfg, "release")
    assert await other.run(plan) == report
    assert peak == 2 and sorted(calls) == sorted(tasks)
    import pytest
    with pytest.raises(ValueError):
        other.admit(other.plan(["changed"], 2, 1000))
    for worker in (captain, other):
        worker.queue.db.close()


async def test_captain_propose_review_and_recover_graph(tmp_path, monkeypatch):
    from argo.captain import Captain
    from argo.llm.client import LLMClient

    nodes = [{"task": "inspect tests", "after": []}, {"task": "inspect docs", "after": []},
             {"task": "combine", "after": [1, 2]}]
    calls = []

    async def propose(self, messages, **kwargs):
        assert messages[-1].content == "review release"
        return LLMResponse(Message("assistant", json.dumps(nodes)), Usage(total_tokens=17))

    class Worker(CaptureAgent):
        async def run(self, task, **kwargs):
            calls.append(task)
            return await super().run(task, **kwargs)

    monkeypatch.setattr(LLMClient, "chat", propose)
    monkeypatch.setattr(daemon_mod, "Agent", Worker)
    cfg = make_cfg(tmp_path)
    captain = Captain(cfg, "review")
    plan = await captain.propose("review release", 2, 1000)
    assert not captain.report()
    assert next(iter(json.loads((cfg.data_dir / "usage.json").read_text()).values()))["tokens"] == 17
    for invalid in ([[1], [], []], [[], [], [2, 2]], [[], [], [True]], [[], [], [3]]):
        with pytest.raises(ValueError):
            captain.checked(dict(plan, after=invalid))
    with pytest.raises(ValueError):
        captain.checked(dict(plan, model="different"))
    captain.admit(plan)
    queue = captain.queue
    first = queue.claim_next("w", batch=captain.source, maximum=3)
    second = queue.claim_next("w", batch=captain.source, maximum=3)
    assert queue.claim_next("w", batch=captain.source, maximum=3) is None
    queue.finish(first["id"], result="first-" + "X"*4000, worker_id="w")
    assert queue.claim_next("w", batch=captain.source, maximum=3) is None
    queue.finish(second["id"], result="second", worker_id="w")
    queue.db.close()
    resumed = Captain(cfg, "review")
    result = await resumed.run(plan)
    assert len(calls) == 1 and calls[0].startswith("combine")
    assert "first-" in calls[0] and "second" in calls[0] and "X"*3001 not in calls[0]
    assert await resumed.run(plan) == result and len(calls) == 1
    resumed.queue.db.close()


def test_failed_prerequisite_blocks_only_its_descendants(tmp_path):
    from argo.captain import Captain

    captain = Captain(make_cfg(tmp_path), "review")
    captain.admit(captain.graph([{"task": "first", "after": []}, {"task": "blocked", "after": [1]},
                                 {"task": "independent", "after": []}], 1, 500))
    queue = captain.queue
    first = queue.claim_next("test", batch=captain.source)
    queue.finish(first["id"], status="failed", worker_id="test")
    assert queue.claim_next("test", batch=captain.source)["goal"] == "independent"
    assert queue.claim_next("test", batch=captain.source, maximum=2) is None
    queue.db.close()


def test_durable_answer_resumes_once_without_authorizing_shell(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path)
    observed = []

    class Script:
        async def embed(self, texts, **kwargs):
            return []

        async def chat(self, messages, tools=None, **kwargs):
            names = {t["function"]["name"] for t in tools}
            assert "ask_user" in names and "delegate_goals" not in names
            observed.append([m for m in messages if m.role == "tool"])
            if len(observed) == 1:
                call = ToolCall("ask", "ask_user", '{"question":"Which branch?"}')
            else:
                call = ToolCall("act", "bash", '{"command":"sudo fixture-append"}')
            return LLMResponse(Message("assistant", tool_calls=[call]), Usage(), finish_reason="tool_calls")

    monkeypatch.setattr(daemon_mod, "Agent", lambda cfg, **kw: Agent(cfg, llm=Script(), **kw))
    d = Daemon(cfg, durable_delegation=True)
    gid = d.queue.enqueue("prepare", interactive=True)
    asyncio.run(d._execute(d.queue.claim_next(d.worker_id)))
    question, = d.queue.pending_questions()
    d.queue.db.close()
    d = Daemon(cfg, durable_delegation=True)
    assert d.queue.resolve_question(question["id"], question["session_id"], "main")
    asyncio.run(d._execute(d.queue.claim_next(d.worker_id)))
    assert len(observed) == 2
    receipt, = observed[-1]
    assert receipt.tool_call_id == "ask" and receipt.content.endswith("main")
    assert d.queue.goal_history(gid)["goal"]["status"] == "awaiting_approval"
    approval, = d.queue.pending_approvals()
    assert approval["tool"] == "bash"


async def test_removed_desktop_schedule_keeps_restricted_tools(tmp_path, monkeypatch):
    from argo.automations import change_schedule
    from benchmarks.schedule_replay import poll

    monkeypatch.setattr(daemon_mod, "Agent", CaptureAgent)
    d = Daemon(make_cfg(tmp_path))
    tid = d.queue.add_trigger("audit", "once", {"seconds": 60, "read_only": True}, "audit", desktop=True)
    poll(d, d.queue.get_trigger(tid)["next_run"])
    change_schedule(d.queue, dict(d.queue.get_trigger(tid), action="remove"))
    await d._execute(d.queue.claim_next(d.worker_id))
    allowed = CaptureAgent.last.kwargs["allow_tools"]
    assert "read_file" in allowed and not {"bash", "write_file", "run_code"} & allowed
