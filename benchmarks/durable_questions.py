"""Offline interruption and duplicate-delivery screen for clarification receipts."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

from argo.core.types import Message, ToolCall
from argo.daemon import GoalQueue
from argo.questions import Questions


async def transient():
    ctx = SimpleNamespace(session=SimpleNamespace(id="session"))
    results = {}
    for case in ("normal", "restart", "cancel", "expiry", "lost_ack"):
        manager = Questions(.01 if case == "expiry" else 60)
        task = asyncio.create_task(manager.handler("key", "")(ctx, "Which branch?"))
        await asyncio.sleep(0)
        qid, = manager.pending
        delivered = False
        assert not manager.answer(qid, "key", "", "other", "wrong")
        if case == "expiry":
            assert (await task).is_error
        elif case in ("restart", "cancel"):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        else:
            assert manager.answer(qid, "key", "", "session", "main")
            assert not manager.answer(qid, "key", "", "session", "duplicate")
            delivered = (await task).content.endswith("main")
            assert delivered
        assert not Questions(60).answer(qid, "key", "", "session", "late")
        reopened = Questions(60) if case in ("restart", "lost_ack") else manager
        results[case] = int(delivered and reopened is manager)
    return results


def open_queue(root):
    return GoalQueue(root / "queue.db", root)


def park(q, ttl=86400):
    gid = q.enqueue("Review", interactive=True)
    assert q.claim_next("worker")["id"] == gid
    call = ToolCall("original", "ask_user", '{"question":"Which branch?"}')
    state = dict(messages=[Message("assistant", tool_calls=[call])], tool_calls=0)
    assert q.park_question(gid, "worker", "session", state, ttl) == "awaiting_answer"


def crash(root, stage):
    q = open_queue(root)
    park(q)
    if stage == "lost_ack":
        item, = q.pending_questions()
        assert q.resolve_question(item["id"], "session", "main")
    os._exit(73)


def durable(root, case):
    if case in ("restart", "lost_ack"):
        proc = multiprocessing.get_context("spawn").Process(target=crash, args=(root, case))
        proc.start()
        proc.join(30)
        if proc.is_alive():
            proc.kill()
            proc.join()
        assert proc.exitcode == 73
    q = open_queue(root)
    try:
        if case not in ("restart", "lost_ack"):
            park(q, -1 if case == "expiry" else 86400)
        qid = q.db.execute("SELECT json_extract(details,'$.question_id') FROM goal_events "
                           "WHERE kind='question_requested'").fetchone()[0]
        if case != "lost_ack":
            assert q.claim_next("early") is None
        assert not q.resolve_question(qid, "other", "wrong")
        if case == "expiry":
            q.expire_questions()
        elif case == "cancel":
            assert q.resolve_question(qid, "session", cancel=True)
        elif case != "lost_ack":
            def answer(_):
                other = open_queue(root)
                try:
                    return other.resolve_question(qid, "session", "main")
                finally:
                    other.db.close()
            with ThreadPoolExecutor(max_workers=2) as pool:
                assert sum(pool.map(answer, range(2))) == 1
        assert not q.resolve_question(qid, "session", "duplicate")
        assert not q.pending_questions() and not q.db.execute("SELECT count(*) FROM approvals").fetchone()[0]
        row = q.claim_next("fresh")
        assert q.claim_next("extra") is None
        if case in ("cancel", "expiry"):
            assert row is None
            return 0
        state = json.loads(row["checkpoint"])
        assert state["tool_calls"] == 1
        receipt, = [m for m in state["messages"] if m["role"] == "tool"]
        assert receipt["tool_call_id"] == "original" and receipt["content"].endswith("main")
        return 1
    finally:
        q.db.close()


def run():
    control = asyncio.run(transient())
    with tempfile.TemporaryDirectory() as folder:
        candidate = {case: durable(Path(folder) / case, case) for case in control}
    return dict(protocol="e518899", transient=control, durable=candidate)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
