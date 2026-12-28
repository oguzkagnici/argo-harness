"""Compare actual managed HTTP dispatch with independently enumerated routes."""
import json
from pathlib import Path

from benchmarks.matched_routes import compare


async def test_matched_routes():
    expected = Path(__file__).resolve().parents[1] / "benchmarks/results/matched_routes_expected.json"
    actual = await compare()
    assert actual == json.loads(expected.read_text())
