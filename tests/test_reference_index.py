"""Keep the reference index usable as benchmark scripts are added or moved."""
import re
from pathlib import Path


def test_reference_index():
    root = Path(__file__).resolve().parents[1]
    index = root / "docs/REFERENCES.md"
    links = re.findall(r"\]\(([^)]+)\)", index.read_text(encoding="utf-8"))
    targets = {index.parent / link.split("#", 1)[0] for link in links
               if not link.startswith(("#", "https://", "http://"))}
    assert not (missing := [str(path) for path in targets if not path.exists()]), missing
    scripts = {path for path in (root / "benchmarks").glob("*.py") if path.name != "__init__.py"}
    unlisted = scripts - {path.resolve() for path in targets}
    assert not unlisted, f"Add benchmark links to docs/REFERENCES.md: {sorted(unlisted)}"
