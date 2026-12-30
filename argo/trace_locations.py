"""Resolve Python traceback text against an explicitly selected local package."""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

FRAME = re.compile(r'^[ \t|]*File "([^"\r\n]{1,2048}\.py)", line ([1-9][0-9]{0,8}), in (\w+)[ \t]*$', re.M)
MAX_TRACE = 256 * 1024
MAX_FILE = 2 * 1024 * 1024


def frames(text):
    for match in FRAME.finditer(text.replace("\r\n", "\n")):
        path, line, name = match.groups()
        parts = path.replace("\\", "/").split("/")
        if ".." not in parts and name.isidentifier():
            yield parts, int(line), name


def local_module(parts, package):
    if package not in parts[:-1]:
        return None
    start = len(parts) - parts[::-1].index(package)
    module = parts[start:-1] + [parts[-1][:-3]]
    if all(p.isidentifier() for p in module):
        return ".".join(module)
    return None


class Resolver:
    def __init__(self, package):
        self.package = package
        self.spans = defaultdict(list)

    def add(self, module, key, first, last):
        self.spans[module, key.split(".")[-1]].append((first, last, key))

    def match(self, frame, *, exact=False):
        parts, line, name = frame
        module = local_module(parts, self.package)
        candidates = self.spans.get((module, name), [])
        matching = [item for item in candidates if item[0] <= line <= item[1]]
        if len(matching) == 1:
            first, _, key = matching[0]
            return key, first, "line"
        if not exact and len(candidates) == 1:
            first, _, key = candidates[0]
            return key, first, "name-only"
        return None

    def resolve(self, frame, *, exact=False):
        match = self.match(frame, exact=exact)
        return match[0] if match else None


def locate(root: Path, text: str, *, exact=False, limit=2):
    """Only read enumerated local files. Treat trace paths as lookup keys."""
    if root.is_symlink() or not root.is_dir() or not root.resolve().name.isidentifier():
        raise ValueError("Choose a Python package directory with a valid package name and no symlink.")
    root = root.resolve()
    if len(text) > MAX_TRACE:
        raise ValueError("Traceback exceeds 256 Ki characters.")
    observed = list(frames(text))
    wanted = {local_module(parts, root.name) for parts, _, _ in observed} - {None}
    if not wanted:
        return []
    resolver = Resolver(root.name)
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).with_suffix("")
        module = ".".join(relative.parts)
        if module not in wanted or not all(s.isidentifier() for s in relative.parts):
            continue
        try:
            if not path.is_file() or path.resolve() != path:
                continue
            with path.open("rb") as stream:
                data = stream.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                continue
            tree = ast.parse(data)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        scopes = [(module, tree)] + [(f"{module}.{n.name}", n) for n in tree.body if isinstance(n, ast.ClassDef)]
        for owner, scope in scopes:
            for node in scope.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    resolver.add(module, f"{owner}.{node.name}", node.lineno, node.end_lineno)
    results = []
    seen = set()
    for frame in reversed(observed):
        match = resolver.match(frame, exact=exact)
        if not match or match[0] in seen:
            continue
        key, first, confidence = match
        seen.add(key)
        module = local_module(frame[0], root.name)
        results.append(dict(path=f"{root.name}/{module.replace('.', '/')}.py", line=first,
                            symbol=key, match=confidence))
        if len(results) == limit:
            break
    return results
