"""Compare whole-item retention with head/tail truncation at the same configured cap."""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from argo.config import load_config
from argo.core.tokens import estimate_tokens
from argo.tools import files, web
from argo.tools.base import ToolContext, ToolRegistry


async def run(budgets: list[int]) -> dict:
    with tempfile.TemporaryDirectory(prefix="argo-retention-") as directory:
        root = Path(directory)
        paths = [f"service-{i:02d}-{'x' * (25 + i % 5 * 20)}.dat" for i in range(50)]
        for path in paths:
            (root / path).touch()
        lines = [f"marker-{i:02d} " + "field " * (12 + i % 5 * 7) + f"end-{i:02d}" for i in range(42)]
        (root / "matches.txt").write_text("\n".join(lines), encoding="utf-8")
        search_rows = [{"title": f"Topic {i}", "url": f"https://example.org/fact/{i}",
                        "snippet": "evidence " * (12 + i % 5 * 8) + f"fact-{i:02d}"}
                       for i in range(18)]

        async def search(query, limit):
            return search_rows[:limit]

        cases = {
            "glob_files": ({"pattern": "*.dat"}, paths),
            "grep_files": ({"pattern": "marker", "path": "matches.txt"},
                           [f"matches.txt:{i}: {line}" for i, line in enumerate(lines, 1)]),
            "web_search": ({"query": "fixture", "provider": "duckduckgo", "max_results": len(search_rows)},
                           [f"[{i}] {r['title']}\n    {r['url']}\n    {r['snippet']}"
                            for i, r in enumerate(search_rows, 1)]),
        }
        rows = []
        with patch("argo.tools.web._ddg", search):
            for mode in ("head_tail", "whole_items"):
                cfg = load_config({"workspace": root, "data_dir": root / "data",
                                   "item_aware_retention": mode == "whole_items"})
                cfg.security.wrap_untrusted = True
                cfg.policy.network = "auto"
                registry = ToolRegistry(ToolContext(cfg))
                files.register(registry)
                web.register(registry)
                for tool, (arguments, expected) in cases.items():
                    for limit in budgets:
                        registry.tools[tool].max_output = limit
                        result = await registry.execute(tool, arguments)
                        if result.is_error:
                            raise RuntimeError(result.content)
                        complete = sum(item in result.content for item in expected)
                        truncation = result.truncation or {}
                        if mode == "whole_items" and truncation.get("retained_items", len(expected)) != complete:
                            raise ValueError("Retention count differs from complete rendered entries")
                        rows.append({
                            "tool": tool, "mode": mode, "limit_chars": limit,
                            "output_chars": len(result.content), "estimated_tokens": estimate_tokens(result.content),
                            "total_items": len(expected), "complete_items": complete,
                            "top_10_complete": sum(item in result.content for item in expected[:10]),
                            "reported_omitted_items": truncation.get("omitted_items"),
                        })
    return {"benchmark": "tool-item-retention", "schema_version": 1, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=int, action="append", help="Configured character cap; repeat as needed")
    args = parser.parse_args()
    budgets = args.budget or [1_200, 2_400]
    if any(limit < 1 for limit in budgets):
        parser.error("budgets must be positive")
    print(json.dumps(asyncio.run(run(budgets)), indent=2))


if __name__ == "__main__":
    main()
