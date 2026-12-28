"""Black-box polling with synthetic time, worker snapshots and a real process exit."""
from contextlib import redirect_stdout
from io import StringIO
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from argo.config import ArgoConfig
from argo.daemon import Daemon


def daemon(root):
    return Daemon(ArgoConfig(workspace=root, data_dir=root))


def poll(worker, now):
    with patch("argo.daemon.time.time", return_value=now), redirect_stdout(StringIO()):
        worker._enqueue_due()


def crash(root):
    worker = daemon(root)

    def exit_before_advance(sql):
        if sql.strip().lower().startswith("update triggers set"):
            os._exit(73)

    worker.queue.db.set_trace_callback(exit_before_advance)
    poll(worker, 659)


def run(root):
    report = {}
    for case in ("restart", "interval", "stale", "late", "approval"):
        path = root / case
        worker = daemon(path)
        queue = worker.queue
        with patch("argo.daemon.time.time", return_value=570):
            key = queue.add_trigger("fixture", "interval" if case in ("interval", "late") else "once",
                                    {"seconds": 30}, "summarize changes")
        if case == "restart":
            queue.db.close()
            child = multiprocessing.get_context("spawn").Process(target=crash, args=(path,))
            child.start()
            child.join(30)
            if child.is_alive():
                child.kill()
                child.join()
            assert child.exitcode == 73
            worker = daemon(path)
            queue = worker.queue
            report["before_restart"] = len(queue.list_goals())
            poll(worker, 661)
        elif case == "interval":
            poll(worker, 600)
            poll(worker, 630)
        elif case == "stale":
            snapshot = queue.due_triggers(now=600)
            poll(worker, 600)
            goal = queue.claim_next("worker")
            assert queue.finish(goal["id"], result="done")
            with patch.object(queue, "due_triggers", return_value=snapshot):
                poll(worker, 661)
        elif case == "late":
            poll(worker, 701)
            report["next_due"] = queue.get_trigger(key)["next_run"]
        else:
            poll(worker, 600)
            gid = queue.list_goals()[0]["id"]
            aid = queue.request_approval(gid, "write_file", {}, "pending")
            with queue.db:
                queue.db.execute("UPDATE goals SET status='awaiting_approval' WHERE id=?", (gid,))
            poll(worker, 661)
            report["decision"] = queue.approval_status(aid)["status"]
            assert queue.list_goals()[0]["status"] == "awaiting_approval"
        report[case] = len(queue.list_goals())
        queue.db.close()
    return report


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(Path(directory)), indent=2))
