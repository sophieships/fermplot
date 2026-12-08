#!/usr/bin/env python3
"""Fail on code forms that review kept correcting, so no reviewer has to catch them again.

``constant-assert``: a test under ``backend/tests`` asserts a module constant, an enum
member's ``.value`` or a model's field list against a literal: ``assert LIMIT == 5``,
``assert Mode.API_KEY.value == "api_key"``, ``assert "text/csv" in ALLOWED_TYPES``,
``assert set(Run.model_fields) == {...}``. A constant is a name or attribute in
``UPPER_CASE``; ``len``, ``set``, ``list``, ``sorted``, ``tuple`` and ``frozenset`` around it
count too. Such a test restates the code (AGENTS.md, "Tests assert behaviour").

``history-comment``: a comment in Python or TypeScript source narrates the code's history
("previously", "used to return", "the helper was removed", "now uses", "backward
compatibility") instead of the present code (AGENTS.md, "Comments" and "Removed means
gone"). ``HISTORY`` holds the phrases; it scans ``SOURCE_ROOTS``.

A ``constant-assert`` site is keyed ``<rule> <path>::<qualified function>``, a
``history-comment`` site ``<rule> <path>``. Every site must appear in
``ALLOWLIST`` once per finding. A site missing from the list fails, and so does an entry
that matches fewer findings than it is listed for, so the list only shrinks.
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import sys
import tokenize
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = "scripts/review-rules-allowlist.txt"
TESTS = "backend/tests"
CONSTANT = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
FIELD_LISTS = frozenset({"model_fields", "__fields__", "__annotations__", "__members__"})
WRAPPERS = frozenset({"len", "set", "list", "sorted", "tuple", "frozenset"})
SOURCE_ROOTS = (
    "backend/app",
    "backend/tests",
    "backend/scripts",
    "backend/alembic",
    "scripts",
    "frontend/src",
    "frontend/eslint-rules",
    "frontend/scripts",
)
SKIPPED_PARTS = frozenset({"generated", "node_modules", "__pycache__", "versions", "baseline"})
TS_SUFFIXES = frozenset({".ts", ".tsx", ".mjs", ".js"})
HISTORY = re.compile(
    r"\b(previously|formerly|used to (be|return|read|call|take|live|run|send|store)"
    r"|(code|function|helper|check|branch|test|module|field|column|method|class|endpoint|route"
    r"|parameter|argument|flag|shim) (was|were|has been|have been) "
    r"(removed|deleted|dropped|replaced|renamed|moved)"
    r"|old (code|implementation|helper|api|code path|behaviou?r)"
    r"|we now|now (uses|returns|reads|calls|goes through)"
    r"|backwards?[- ]compat\w*|kept for compat\w*"
    r"|after the (refactor|rewrite)|before (this|the) (change|refactor|rewrite))\b",
    re.IGNORECASE,
)
TS_COMMENT = re.compile(r"(?<![:\\])//[^\n]*|/\*.*?\*/", re.DOTALL)


def _literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(_literal(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None and _literal(key) for key in node.keys) and all(
            _literal(value) for value in node.values
        )
    if isinstance(node, ast.UnaryOp):
        return _literal(node.operand)
    return False


def _dotted(node: ast.expr) -> list[str] | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return parts[::-1]


def _restates_code(node: ast.expr) -> bool:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id in WRAPPERS and len(node.args) == 1 and _restates_code(node.args[0])
    parts = _dotted(node)
    if parts is None:
        return False
    if len(parts) >= 3 and parts[-1] == "value" and CONSTANT.match(parts[-2]):
        return True
    return any(part in FIELD_LISTS for part in parts) or bool(CONSTANT.match(parts[-1]))


def _constant_assert(node: ast.Assert) -> bool:
    if not isinstance(node.test, ast.Compare):
        return False
    operands = [node.test.left, *node.test.comparators]
    for left, operator, right in zip(operands, node.test.ops, operands[1:], strict=False):
        if isinstance(operator, ast.Eq | ast.NotEq):
            if (_literal(right) and _restates_code(left)) or (
                _literal(left) and _restates_code(right)
            ):
                return True
        elif isinstance(operator, ast.In | ast.NotIn):
            if _literal(left) and _restates_code(right):
                return True
    return False


def _scoped_nodes(tree: ast.Module) -> Iterator[tuple[str, ast.AST]]:
    def visit(node: ast.AST, scope: str) -> Iterator[tuple[str, ast.AST]]:
        for child in ast.iter_child_nodes(node):
            yield scope, child
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                prefix = "" if scope == "<module>" else f"{scope}."
                yield from visit(child, f"{prefix}{child.name}")
            else:
                yield from visit(child, scope)

    yield from visit(tree, "<module>")


def constant_asserts(root: Path) -> Counter[str]:
    """Return each ``constant-assert`` site with its number of findings."""
    sites: Counter[str] = Counter()
    for path in sorted((root / TESTS).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        for scope, node in _scoped_nodes(tree):
            if isinstance(node, ast.Assert) and _constant_assert(node):
                sites[f"constant-assert {relative}::{scope}"] += 1
    return sites


def _comments(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.suffix in TS_SUFFIXES:
        return TS_COMMENT.findall(text)
    return [
        token.string
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.COMMENT
    ]


def history_comments(root: Path) -> Counter[str]:
    """Return each ``history-comment`` file with its number of findings."""
    sites: Counter[str] = Counter()
    for base in SOURCE_ROOTS:
        for path in sorted((root / base).rglob("*")):
            if path.suffix not in TS_SUFFIXES | {".py"} or SKIPPED_PARTS & set(path.parts):
                continue
            relative = path.relative_to(root).as_posix()
            for comment in _comments(path):
                if HISTORY.search(comment):
                    sites[f"history-comment {relative}"] += 1
    return sites


ADVICE = {
    "constant-assert": "assert what the code does with the value, not the value itself",
    "history-comment": "say why the present code is as it is, or delete the comment",
}


def read_allowlist(path: Path) -> Counter[str]:
    """Return each listed site with the number of lines that name it."""
    return Counter(
        stripped
        for line in path.read_text(encoding="utf-8").splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


def problems(root: Path) -> list[str]:
    """Return one message per site the allow-list does not account for exactly."""
    found = constant_asserts(root) + history_comments(root)
    listed = read_allowlist(root / ALLOWLIST)
    messages: list[str] = []
    for key in sorted(found.keys() | listed.keys()):
        if found[key] > listed[key]:
            messages.append(
                f"{key}: {found[key]} finding(s), {listed[key]} listed; {ADVICE[key.split()[0]]}"
            )
        elif found[key] < listed[key]:
            messages.append(
                f"{key}: {listed[key]} listed, {found[key]} found; delete the stale line(s)"
            )
    return messages


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    messages = problems(args.root)
    for message in messages:
        print(message, file=sys.stderr)
    if messages:
        print(f"review rules: {len(messages)} site(s) disagree with {ALLOWLIST}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
