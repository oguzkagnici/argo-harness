"""Exercise the daemon's process-local time zone. Run in isolation."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from argo.daemon import GoalQueue


def run(root):
    checks = {}
    previous = os.environ.get("TZ")
    try:
        for zone, gap, fold, at in [
            ("America/New_York", "2026-03-08", "2026-11-01", "02:15"),
            ("Europe/Berlin", "2026-03-29", "2026-10-25", "02:15"),
            ("Australia/Lord_Howe", "2026-10-04", "2026-04-05", "02:15"),
        ]:
            os.environ["TZ"] = zone
            time.tzset()
            tz = ZoneInfo(zone)
            path = root / (zone.split("/")[1] + ".db")
            queue = GoalQueue(path, root)
            def stamp(day, clock, days=0):
                return (datetime.fromisoformat(day + "T" + clock) + timedelta(days=days)).replace(tzinfo=tz).timestamp()

            def next_at(now, clock):
                return queue._next_run("daily", {"at": clock}, now)

            checks[zone + "/gap"] = next_at(stamp(gap, "00:00"), at) == stamp(gap, at, 1)
            clock = "02:30" if zone == "Europe/Berlin" else "01:45"
            first = stamp(fold, clock)
            with patch("time.time", return_value=stamp(fold, "00:00")):
                tid = queue.add_trigger("Daily", "daily", {"at": clock}, "Review")
            snapshot = queue.get_trigger(tid)
            checks[zone + "/first"] = snapshot["next_run"] == first
            # Isolate restart and catch-up from an incorrect initial choice.
            with queue.db:
                queue.db.execute("UPDATE triggers SET next_run=? WHERE id=?", (first, tid))
            snapshot = queue.get_trigger(tid)
            with patch("time.time", return_value=first):
                gid = queue.fire_due(snapshot)
            queue.db.close()
            queue = GoalQueue(path, root)
            with patch("time.time", return_value=first + 3600):
                checks[zone + "/restart"] = bool(gid and not queue.fire_due(snapshot) and not queue.due_triggers())
            with patch("time.time", return_value=stamp(fold, "15:00", 4)):
                late = queue.fire_due(queue.get_trigger(tid))
                checks[zone + "/late"] = bool(late and len(queue.list_goals()) == 2 and
                    queue.get_trigger(tid)["next_run"] == stamp(fold, clock, 5))
            queue.db.close()
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()
    return checks


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(Path(directory)), indent=2))
