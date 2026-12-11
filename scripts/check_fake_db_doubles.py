#!/usr/bin/env python3
"""Reject new fake ORM doubles and imports of the legacy double modules."""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from backend_import_graph import imported_modules
from check_session_commits import REPO_ROOT

PACKAGE = "backend/tests"
ALLOWLIST = "backend/fake-db-allowlist.txt"
DOUBLE_MODULES = {"db_doubles", "identity_doubles"}
SHARED_DOUBLES = {f"{PACKAGE}/{name}.py" for name in DOUBLE_MODULES}
FAKE_CLASS = re.compile(r"_?Fake.*(?:DB|Database|Session|Query)")


def _violates(path: Path, tree: ast.Module) -> bool:
    if imported_modules(path, tree) & {f"tests.{name}" for name in DOUBLE_MODULES}:
        return True
    return any(
        (isinstance(node, ast.ClassDef) and FAKE_CLASS.fullmatch(node.name))
        or (isinstance(node, ast.ImportFrom) and node.module in DOUBLE_MODULES and not node.level)
        or (isinstance(node, ast.Import) and any(item.name in DOUBLE_MODULES for item in node.names))
        for node in ast.walk(tree)
    )


def find_files(root: Path) -> set[str]:
    """Find test files that define or import a legacy ORM double."""
    found = set()
    for path in (root / PACKAGE).rglob("*.py"):
        relative = path.relative_to(root)
        if relative.as_posix() in SHARED_DOUBLES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(relative))
        if _violates(REPO_ROOT / relative, tree):
            found.add(relative.as_posix())
    return found


def _entries(contents: str) -> Counter[str]:
    return Counter(
        stripped
        for line in contents.splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True)


def main(argv: list[str] | None = None) -> int:
    """Report new violations, stale entries, and growth since the base revision."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--base")
    args = parser.parse_args(argv)
    found = find_files(args.root)
    listed = _entries((args.root / ALLOWLIST).read_text(encoding="utf-8"))
    messages = [
        f"{path}: use PostgreSQL or a unit test without a fake ORM"
        for path in sorted(found - listed.keys())
    ]
    messages.extend(
        f"{path}: delete the stale allowlist entry" for path in sorted(listed.keys() - found)
    )
    messages.extend(
        f"{path}: delete the duplicate allowlist entries" for path in sorted(listed) if listed[path] > 1
    )
    if args.base and _git(args.root, "ls-tree", args.base, "--", ALLOWLIST):
        previous = _entries(_git(args.root, "show", f"{args.base}:{ALLOWLIST}"))
        messages.extend(
            f"{path}: delete the new allowlist entry and replace the fake ORM double"
            for path in sorted(listed.keys() - previous.keys())
        )
    for message in messages:
        print(message, file=sys.stderr)
    if messages:
        print(f"fake ORM doubles: {len(messages)} problem(s) in {ALLOWLIST}", file=sys.stderr)
    return int(bool(messages))


if __name__ == "__main__":
    raise SystemExit(main())
