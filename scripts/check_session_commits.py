#!/usr/bin/env python3
"""Fail when backend application code commits a database transaction outside the runners.

A session commit is any call ``<expr>.commit()`` with no arguments under ``backend/app``,
whatever the receiver is named: a ``Session``, a ``Connection``, a ``SessionTransaction``
from ``begin()`` or a raw driver connection. A ``commit`` that takes arguments, such as
the MCP draft journal's, is not one. A savepoint release is not one either: a commit on
a local name bound to ``<expr>.begin_nested()`` in the same function ends no transaction.
A ``with <expr>.begin():`` item commits when the block exits and counts as one commit.
Alembic lives in ``backend/alembic`` and is not scanned.

Commits inside the runner functions in ``RUNNERS`` are the sanctioned ones. Every other
site is keyed ``<path>::<qualified function>`` (``<module>`` at module level) and must
appear in ``ALLOWLIST`` once per commit call. A site missing from the list fails, and so
does an entry that matches fewer commits than it is listed for, so the list only shrinks.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "backend/app"
ALLOWLIST = "backend/session-commit-allowlist.txt"
RUNNERS = frozenset({
    "backend/app/services/command_receipts.py::_execute_command",
    "backend/app/services/command_transactions.py::execute_bounded_command",
})


def _savepoint_names(scope: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in own_nodes(scope):
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if _is_begin_nested(node.value):
                names.update(t.id for t in targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name):
            if _is_begin_nested(node.context_expr):
                names.add(node.optional_vars.id)
    return names


def _is_begin_nested(value: ast.expr) -> bool:
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr == "begin_nested"
    )


def own_nodes(scope: ast.AST) -> list[ast.AST]:
    """Return the nodes in a scope without descending into nested scopes."""
    found: list[ast.AST] = []
    pending = list(ast.iter_child_nodes(scope))
    while pending:
        node = pending.pop()
        found.append(node)
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            pending.extend(ast.iter_child_nodes(node))
    return found


def _is_commit_call(node: ast.AST, savepoints: set[str]) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "commit"
        and not node.args
        and not node.keywords
        and not (isinstance(node.func.value, ast.Name) and node.func.value.id in savepoints)
    )


def _is_begin_block(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.withitem)
        and isinstance(node.context_expr, ast.Call)
        and isinstance(node.context_expr.func, ast.Attribute)
        and node.context_expr.func.attr == "begin"
        and not node.context_expr.args
        and not node.context_expr.keywords
    )


def _commits(scope: ast.AST) -> int:
    savepoints = _savepoint_names(scope)
    return sum(
        1
        for node in own_nodes(scope)
        if _is_commit_call(node, savepoints) or _is_begin_block(node)
    )


def scopes(tree: ast.Module) -> list[tuple[str, ast.AST]]:
    """Return the module and its named scopes, with each parent before its children."""
    scopes: list[tuple[str, ast.AST]] = [("<module>", tree)]

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                name = f"{prefix}{child.name}"
                scopes.append((name, child))
                visit(child, f"{name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return scopes


def find_sites(root: Path) -> Counter[str]:
    """Return each commit site outside the runners with its number of commit calls."""
    sites: Counter[str] = Counter()
    for path in sorted((root / PACKAGE).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        for qualname, scope in scopes(tree):
            key = f"{relative}::{qualname}"
            count = _commits(scope)
            if count and key not in RUNNERS:
                sites[key] += count
    return sites


def read_allowlist(path: Path) -> Counter[str]:
    """Return each listed site with the number of lines that name it."""
    return Counter(
        stripped
        for line in path.read_text(encoding="utf-8").splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


def problems(root: Path, allowlist: Path) -> list[str]:
    """Return one message per commit site the allow-list does not account for exactly."""
    found = find_sites(root)
    listed = read_allowlist(allowlist)
    messages: list[str] = []
    for key in sorted(found.keys() | listed.keys()):
        if found[key] > listed[key]:
            messages.append(
                f"{key}: {found[key]} commit(s), {listed[key]} listed; commit through "
                "run_scoped_command or run_global_command instead of adding to the list"
            )
        elif found[key] < listed[key]:
            messages.append(
                f"{key}: {listed[key]} listed, {found[key]} commit(s); delete the stale line(s)"
            )
    return messages


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    messages = problems(args.root, args.root / ALLOWLIST)
    for message in messages:
        print(message, file=sys.stderr)
    if messages:
        print(f"session commits: {len(messages)} site(s) disagree with {ALLOWLIST}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
