"""Single-budget feedback pilot. See checkpoint_protocol.md."""
import argparse
import asyncio
import json
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from benchmarks import paired_helpers as b
from benchmarks.contract_repair import inspect

PAIR = replace(b.BIN, name="rack",
               contract=b.BIN.contract.replace("two ASCII digits", "three ASCII digits").replace("00", "777"),
               example="assert parse(' k451 ') == 'K451'",
               validator=b.BIN.validator.replace("== 3", "== 4"),
               boundary=tuple(s.replace("00", "777") for s in b.BIN.boundary),
               checks="""def test_contract():
    for value in ('Z777', 'A000', 'X999'):
        assert validate(value) == value
        assert parse(' ' + value.lower() + ' ') == value
    for value in ('a137', ' X011 ', 'x777'):
        with pytest.raises(ValueError):
            validate(value)
    for value in ('', 'A01', 'B0011', 'C-22', 'ſ123', 'Q２２２', '1010', None, 5):
        for fn in (parse, validate):
            with pytest.raises(ValueError):
                fn(value)
""")
PUBLIC = {"example": PAIR.example, "ASCII before upper": "with pytest.raises(ValueError): parse('ı421')",
          "boundary": "assert parse('m777') == validate('M777') == 'M777'",
          "type": "with pytest.raises(ValueError): parse(False)"}
ORDER = [(b.Case(PAIR, coupled), arm) for coupled, arm in
         [(False, "manual"), (False, "automatic"), (True, "automatic"), (True, "manual")]]


def controls():
    good = PAIR.files(False) | {b.CALLER: PAIR.caller}
    mutant = good | {b.CALLER: PAIR.caller.replace(" or not text.strip().isascii()", "")}
    for files, expected, failures in (
        (PAIR.files(False), (1, 1), {"example", "boundary"}),
        (good, (0, 0), set()),
        (mutant, (0, 1), {"ASCII before upper"}),
        (PAIR.files(True) | {b.CALLER: PAIR.caller}, (0, 1), {"boundary"}),
    ):
        if tuple(b.grades(files, PAIR).values()) != expected or {
                k for k, v in inspect(files, PUBLIC).items() if v} != failures:
            raise ValueError("Unexpected control outcome")
    print("Rack controls passed", flush=True)


class Manual(b.Worker):
    description = "One use only. Check example, ASCII before uppercasing, 777 boundary and type."
    used = False

    def example(self, ctx):
        if self.used:
            return b.ToolResult("Public check budget exhausted.", is_error=True, metadata={"code": 1})
        self.used = True
        start = time.monotonic()
        results = inspect(b.workspace(self.cfg.workspace), PUBLIC)
        self.actions[-1].update(probes=results, sandbox_ms=round(1000 * (time.monotonic() - start)))
        failed = [key for key, value in results.items() if value]
        return b.ToolResult("Public checks failed: " + ", ".join(failed) if failed else "Public checks passed",
                            is_error=bool(failed), metadata={"code": int(bool(failed))})


class Automatic(Manual):
    description = Manual.description + " Automatically used on first successful parser.py edit if still available."

    def track(self, name, handler):
        measured = super().track(name, handler)

        def run(ctx, **kwargs):
            result = measured(ctx, **kwargs)
            if (name == "edit_file" and not self.used and not result.is_error
                    and self.actions[-1].get("file") == b.CALLER):
                result.content += "\n" + self.example(ctx).content
            return result
        return run


async def attempt(root, case, arm):
    work = root / "work"
    work.mkdir()
    files = PAIR.files(case.coupled)
    for key, source in files.items():
        (work / key).write_text(source)
    row = await b.tr.execute(root, case, arm, PAIR.prompt(), [], None, b.tr.Meter,
                             Automatic if arm == "automatic" else Manual)
    if "error" not in row:
        final = b.workspace(work)
        row.update(changed=[k for k in files if files[k] != final[k]], patch=b.tr.digest(final),
                   codes=b.grades(final, PAIR))
    return row


def measure(row, case, arm):
    if row["case"] != case.symbol or row["arm"] != arm:
        raise ValueError("Invalid order")
    counts = b.measure(row, case)
    probes = [a for a in row["actions"] if "probes" in a]
    if len(probes) > 1 or any(a["probes"].keys() != PUBLIC.keys()
                              or set(a["probes"].values()) - {0, 1} for a in probes):
        raise ValueError("Invalid checks")
    first = probes[0]["step"] if probes else None
    return dict(solved=counts["solved"], calls=counts["calls"], estimated_cr=counts["estimated_cr"],
                feedback_step=first, sandbox_ms=probes[0]["sandbox_ms"] if probes else 0,
                later_edit=bool(first and any(a["tool"] == "edit_file" and not a["error"] and a["step"] > first
                                              for a in row["actions"])))


async def live(path):
    rows = []
    with path.open("x") as out:
        for case, arm in ORDER:
            if rows:
                await asyncio.sleep(6)
            with tempfile.TemporaryDirectory() as root:
                row = await attempt(Path(root), case, arm)
            rows.append(row)
            out.seek(0)
            json.dump(dict(protocol="384c09a", rows=rows), out, indent=2)
            out.write("\n")
            out.truncate()
            out.flush()
            if "error" in row:
                raise RuntimeError(row["error"])
            print(case.symbol, arm, measure(row, case, arm), flush=True)


def score(data):
    rows = data["rows"]
    if data["protocol"] != "384c09a" or len(rows) != len(ORDER):
        raise ValueError("Incomplete feedback block")
    arms = {"manual": {}, "automatic": {}}
    for row, (case, arm) in zip(rows, ORDER, strict=True):
        arms[arm][case.symbol] = measure(row, case, arm)
    costs = {arm: sum(r["estimated_cr"] for r in cases.values()) for arm, cases in arms.items()}
    solved = {arm: {k for k, r in cases.items() if r["solved"]} for arm, cases in arms.items()}
    ratio = costs["automatic"] / costs["manual"]
    return dict(arms=arms, cost_ratio=ratio, advance=solved["automatic"] > solved["manual"] and ratio <= 1.1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.score:
        print(json.dumps(score(json.loads(args.score.read_text())), indent=2))
    else:
        controls()
        if args.live:
            asyncio.run(live(args.live))
