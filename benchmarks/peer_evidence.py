"""Checkpoint-only evidence replay. See contract_protocol.md."""
import json
from dataclasses import dataclass
from itertools import permutations, product

from benchmarks import contract_repair as contract
from benchmarks import paired_helpers as b

CHECKS = {
    "validator": "assert validate('M00') == 'M00'",
    "parser": "assert parse(' m00 ') == 'M00'",
    "ascii": contract.PUBLIC["ASCII before upper"],
    "strict": "with pytest.raises(ValueError): validate('b12')",
}
FIRST = {"rules": "validator", "caller": "parser"}


@dataclass(frozen=True)
class Observation:
    project: str
    run: str
    stage: int
    worker: str
    check: str
    failed: bool


class Checkpoint:
    """One local observation per registered producer, for one exchange only."""

    def __init__(self, project, run, stage):
        self.scope = (project, run, stage)
        self.posts = {}
        self.closed = False

    def publish(self, sender, item):
        if (self.closed or (item.project, item.run, item.stage) != self.scope
                or type(item.stage) is not int or type(item.failed) is not bool
                or item.worker != sender or sender not in FIRST
                or FIRST[sender] != item.check or sender in self.posts):
            raise ValueError("Invalid peer observation")
        self.posts[sender] = item

    def exchange(self):
        if self.closed or self.posts.keys() != FIRST.keys():
            raise ValueError("Incomplete or closed checkpoint")
        self.closed = True
        result = {"rules": self.posts["caller"], "caller": self.posts["rules"]}
        self.posts.clear()
        return result


def fixtures():
    good = b.BIN.files(False) | {b.CALLER: b.BIN.caller}
    ascii_bug = b.BIN.caller.replace(" or not text.strip().isascii()", "")
    lenient = b.BIN.validator.replace("    if ", "    if isinstance(value, str):\n        value = value.upper()\n    if ", 1)
    return {
        "clean": (good, set()),
        "caller": (good | {b.CALLER: ascii_bug}, {"ascii"}),
        "helper": (good | {b.HELPER: lenient}, {"strict"}),
        "independent": (good | {b.CALLER: ascii_bug, b.HELPER: lenient}, {"ascii", "strict"}),
        "shared": (b.BIN.files(True) | {b.CALLER: b.BIN.caller}, {"validator", "parser"}),
    }


def schedule(arm, preferences, outcomes):
    if arm == "single":
        return list(CHECKS)
    if arm not in ("coordinator", "peer"):
        raise ValueError("Unknown arm")
    known = {}
    if arm == "peer":
        board = Checkpoint("fixture", "pair", 1)
        for worker, key in FIRST.items():
            board.publish(worker, Observation("fixture", "pair", 1, worker, key, bool(outcomes[key])))
        known = board.exchange()
    probes = list(FIRST.values())
    for worker, choices in zip(FIRST, preferences, strict=True):
        skip = known[worker].check if worker in known else None
        probes.append(next(key for key in choices if key != skip))
    return probes


def replay(outcomes):
    priorities = [list(permutations(k for k in CHECKS if k != initial)) for initial in FIRST.values()]
    totals = {arm: dict(schedules=0, duplicates=0, distinct=0, detections=0, flagged=0, losses=0)
              for arm in ("single", "coordinator", "peer")}
    for choices in product(*priorities):
        before = set()
        for arm, counts in totals.items():
            probes = schedule(arm, choices, outcomes)
            seen = set(probes)
            detected = {key for key in seen if outcomes[key]}
            if arm == "coordinator":
                before = detected
            counts["schedules"] += 1
            counts["duplicates"] += len(probes) - len(seen)
            counts["distinct"] += len(seen)
            counts["detections"] += len(detected)
            counts["flagged"] += bool(detected)
            counts["losses"] += len(before - detected)
    return totals


def run():
    rows = {}
    for name, (files, expected) in fixtures().items():
        outcomes = contract.inspect(files, CHECKS)
        if {k for k, v in outcomes.items() if v} != expected:
            raise ValueError((name, outcomes))
        rows[name] = dict(outcomes=outcomes, arms=replay(outcomes))
    return rows


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
