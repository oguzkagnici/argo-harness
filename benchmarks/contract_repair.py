"""Controlled public probes on selected label tasks. See contract_protocol.md."""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from textwrap import indent

from benchmarks import paired_helpers as b

PRIOR = Path(__file__).parent / "results/paired_helpers_rerun_20261230.json"
ORDER = [(b.CASES[i], arm) for i, arm in (
    (3, "baseline"), (3, "probes"), (1, "probes"), (1, "baseline"))]
PUBLIC = {
    "example": b.BIN.example,
    "ASCII before upper": "with pytest.raises(ValueError): parse('ı42')",
    "zero suffix": "assert parse('m00') == validate('M00') == 'M00'",
    "type": "with pytest.raises(ValueError): parse(False)",
}
DIAGNOSTICS = {
    "valid": """for label in ('Z00', 'A01', 'X99'):
    assert validate(label) == label
    assert parse(' ' + label.lower() + ' ') == label""",
    "strict": """for text in ('b12', ' B12 ', ' x00 '):
    with pytest.raises(ValueError): validate(text)""",
    "delegation": """import sys
seen = []
def observe(frame, event, arg):
    if event == 'call' and frame.f_code is validate.__code__:
        seen.append(True)
sys.setprofile(observe)
try:
    assert parse(' b12 ') == 'B12'
finally:
    sys.setprofile(None)
assert seen""",
}
for category, values in {
    "format": ("", "A1", "B001", "C-1", "C 2", "101"),
    "letters": ("ß1", "ſ10"), "digits": ("Q２２",), "type": (None, 123),
}.items():
    DIAGNOSTICS[category] = f"""for text in {values!r}:
    for fn in (parse, validate):
        with pytest.raises(ValueError): fn(text)"""


def inspect(files, checks):
    results = {}
    for key, body in checks.items():
        suite = b.PREAMBLE + "def test_case():\n" + indent(body, "    ") + "\n"
        results[key] = b.tr.grade(files, "", None, generated=suite)["generated"]
        if results[key] not in (0, 1):
            raise ValueError(f"Inconclusive {key}")
    return results


def controls():
    good = b.BIN.files(False) | {b.CALLER: b.BIN.caller}
    mutant = good | {b.CALLER: b.BIN.caller.replace(" or not text.strip().isascii()", "")}
    for files, expected in ((good, set()), (mutant, {"letters"})):
        failures = {k for k, code in inspect(files, DIAGNOSTICS).items() if code}
        public = {k for k, code in inspect(files, PUBLIC).items() if code}
        if (failures != expected or public != ({"ASCII before upper"} if expected else set())
                or b.grades(files, b.BIN) != dict(visible=0, hidden=int(bool(expected)))):
            raise ValueError((failures, public))
    print("Reference and normalization controls passed", flush=True)


class ProbeWorker(b.Worker):
    description = "Run the example and public ASCII, zero-suffix and type checks in a sandbox."

    def example(self, ctx):
        results = inspect(b.workspace(self.cfg.workspace), PUBLIC)
        self.actions[-1]["probes"] = results
        failed = [k for k, code in results.items() if code]
        return b.ToolResult("Failed: " + ", ".join(failed) if failed else "All public checks passed",
                            metadata={"code": int(bool(failed))}, is_error=bool(failed))


async def attempt(root, case, arm):
    work = root / "work"
    work.mkdir()
    files = case.pair.files(case.coupled)
    for key, source in files.items():
        (work / key).write_text(source)
    worker = ProbeWorker if arm == "probes" else b.Worker
    row = await b.tr.execute(root, case, arm, case.pair.prompt(), [], None, b.tr.Meter, worker)
    if "error" not in row:
        final = b.workspace(work)
        row.update(changed=[k for k in files if files[k] != final[k]], patch=b.tr.digest(final),
                   codes=b.grades(final, b.BIN), diagnostics=inspect(final, DIAGNOSTICS))
    return row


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
            json.dump(dict(protocol="a72d5d1", rows=rows), out, indent=2)
            out.write("\n")
            out.truncate()
            out.flush()
            print(case.symbol, arm, row.get("error"), row.get("codes"), row.get("diagnostics"), flush=True)
            if "error" in row:
                return
            b.measure(row, case)


def score(data):
    if data["protocol"] != "a72d5d1" or len(data["rows"]) != len(ORDER):
        raise ValueError("Incomplete or incompatible block")
    prior = {r["case"]: r["patch"] for r in json.loads(PRIOR.read_text())["rows"]}
    results = {"baseline": {}, "probes": {}}
    totals = {arm: {} for arm in results}
    for row, (case, arm) in zip(data["rows"], ORDER, strict=True):
        if (row["case"], row["arm"]) != (case.symbol, arm):
            raise ValueError("Unexpected case or arm")
        counts = b.measure(row, case)
        categories = row["diagnostics"]
        if (categories.keys() != DIAGNOSTICS.keys() or set(categories.values()) - {0, 1}
                or max(categories.values()) != row["codes"]["hidden"]):
            raise ValueError("Diagnostic mismatch")
        for event in row["actions"]:
            if event["tool"] == "check_example" and arm == "probes":
                probes = event.get("probes", {})
                if (probes.keys() != PUBLIC.keys() or set(probes.values()) - {0, 1}
                        or max(probes.values()) != event["code"]):
                    raise ValueError("Missing or inconsistent public checks")
        results[arm][case.symbol] = dict(solved=counts["solved"], prior_match=row["patch"] == prior[case.symbol],
                                        failed=[key for key, code in categories.items() if code])
        for key, value in counts.items():
            totals[arm][key] = totals[arm].get(key, 0) + value
    before, after = totals.values()
    regressions = [key for key, item in results["baseline"].items()
                   if item["solved"] and not results["probes"][key]["solved"]]
    ratio = after["estimated_cr"] / before["estimated_cr"]
    advance = (not regressions and after["solved"] > before["solved"] and ratio <= 1.1
               and after["unnecessary"] <= before["unnecessary"])
    return dict(totals=totals, results=results, regressions=regressions, cost_ratio=ratio, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(score(json.loads(args.score.read_text())), indent=2))
    else:
        controls()
        if args.live:
            asyncio.run(live(args.live))
