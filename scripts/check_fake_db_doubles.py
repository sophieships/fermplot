#!/usr/bin/env python3
"""Reject new fake ORM doubles, mocked sessions and mocked application internals in tests."""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from functools import cache
from pathlib import Path

from backend_import_graph import imported_modules
from check_session_commits import REPO_ROOT

PACKAGE = "backend/tests"
ALLOWLIST = "backend/fake-db-allowlist.txt"
MOCK_ALLOWLIST = "backend/mock-session-allowlist.txt"
DOUBLE_MODULES = {"db_doubles", "identity_doubles"}
MODELS = "backend/app/models"
MOCKS = {"AsyncMock", "MagicMock", "Mock", "NonCallableMagicMock", "SimpleNamespace"}
DATABASE_NAME = re.compile(r"(?:\w*_)?db")
SESSION_NAME = re.compile(r"(?:\w*_)?(?:db|database|session)")
SESSION_CLASSES = {"AsyncSession", "Session"}
SESSION_KEYWORDS = {"db", "scientific_db"}
SESSION_CALLS = {"execute", "query", "scalar", "scalars"}
# A patched path naming one of these replaces mail, object storage, a clock or a process.
BOUNDARIES = {
    "boto3",
    "clock",
    "database_now",
    "mail",
    "s3",
    "smtplib",
    "subprocess",
    "time",
    "utc_now",
}
FAKE_CLASS = re.compile(r"_?Fake.*(?:DB|Database|Session|Query)")
ORM_STATE = {"add", "add_all", "begin_nested", "expunge", "flush", "no_autoflush", "refresh"}
TRANSACTION = {"commit", "rollback"}
# A psycopg cursor or connection double, which tests driver plumbing, has one of these.
DRIVER_CALLS = {"cursor", "fetchall", "fetchmany", "fetchone"}
CREATED_TABLE = re.compile(
    r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`\[]?(\w+)",
    re.IGNORECASE,
)


@cache
def _production_tables() -> frozenset[str]:
    return frozenset(
        value.value
        for path in (REPO_ROOT / MODELS).rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        for targets, value in [_assignment(node)]
        if isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and any(_tail(target) == "__tablename__" for target in targets)
    )


def _creates_production_table_in_sqlite(tree: ast.Module) -> bool:
    created = {
        name.lower()
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for name in CREATED_TABLE.findall(node.value)
    }
    return bool(created & _production_tables()) and "sqlite" in ast.unparse(tree)


def _is_session_shaped(node: ast.ClassDef) -> bool:
    """Return whether a class answers the calls of an ORM session, whatever its name."""
    members = {
        name
        for item in node.body
        for name in (
            [item.name]
            if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
            else map(_tail, _assignment(item)[0])
        )
    }
    if members & {"scalar", "scalars"}:
        return True
    reads = members & {"execute", "query"}
    state = ORM_STATE if members & DRIVER_CALLS else ORM_STATE | TRANSACTION
    return len(reads) > 1 or bool(reads and members & state)


def _violates(path: Path, tree: ast.Module) -> bool:
    if imported_modules(path, tree) & {f"tests.{name}" for name in DOUBLE_MODULES}:
        return True
    if _creates_production_table_in_sqlite(tree):
        return True
    return any(
        (
            isinstance(node, ast.ClassDef)
            and (FAKE_CLASS.fullmatch(node.name) or _is_session_shaped(node))
        )
        or (isinstance(node, ast.ImportFrom) and node.module in DOUBLE_MODULES and not node.level)
        or (isinstance(node, ast.Import) and any(item.name in DOUBLE_MODULES for item in node.names))
        for node in ast.walk(tree)
    )


def _tail(node: ast.expr) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _is_mock(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Call) and _tail(node.func) in MOCKS


def _stands_in(node: ast.expr | None) -> bool:
    """Return whether an expression builds a mock or a bare ``object()``."""
    return _is_mock(node) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "object"
    )


def _arguments(call: ast.Call, names: set[str]) -> list[ast.expr]:
    """Return the first positional argument and the keyword arguments that ``names`` holds."""
    return [*call.args[:1], *(item.value for item in call.keywords if item.arg in names)]


def _specifies_session(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and _is_mock(node)
        and any(_tail(spec) in SESSION_CLASSES for spec in _arguments(node, {"spec", "spec_set"}))
    )


def _marks_integration(nodes: list[ast.expr]) -> bool:
    return any("mark.integration" in ast.unparse(node) for node in nodes)


def _assignment(node: ast.AST) -> tuple[list[ast.expr], ast.expr | None]:
    if isinstance(node, ast.Assign):
        return node.targets, node.value
    if isinstance(node, ast.AnnAssign | ast.NamedExpr):
        return [node.target], node.value
    return [], None


def _imported_names(tree: ast.Module) -> dict[str, str]:
    """Map each name an import binds to the dotted path it stands for."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                root = item.name.partition(".")[0]
                names[item.asname or root] = item.name if item.asname else root
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for item in node.names:
                names[item.asname or item.name] = f"{node.module}.{item.name}"
    return names


def _patched_path(node: ast.AST, names: dict[str, str]) -> str:
    """Return the dotted path that a ``patch`` or ``patch.object`` call replaces, or ``""``."""
    if not isinstance(node, ast.Call):
        return ""
    if _tail(node.func) == "patch":
        for target in _arguments(node, {"target"}):
            if isinstance(target, ast.Constant) and isinstance(target.value, str):
                return target.value
    elif ast.unparse(node.func).endswith("patch.object"):
        attributes = [*node.args[1:2], *(k.value for k in node.keywords if k.arg == "attribute")]
        for target in _arguments(node, {"target"}):
            root, *rest = ast.unparse(target).split(".")
            replaced = [a.value for a in attributes if isinstance(a, ast.Constant)]
            return ".".join(map(str, [names.get(root, root), *rest, *replaced]))
    return ""


def _patches_application(node: ast.AST, names: dict[str, str]) -> bool:
    path = _patched_path(node, names).split(".")
    return path[0] == "app" and not BOUNDARIES & set(path)


def _unit_patches(node: ast.AST, names: dict[str, str]) -> bool:
    """Return whether code outside an integration test patches an ``app`` name."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        if _marks_integration(node.decorator_list):
            return False
    return _patches_application(node, names) or any(
        _unit_patches(child, names) for child in ast.iter_child_nodes(node)
    )


def _names_session(target: ast.expr) -> bool:
    # An attribute called ``session`` is usually an HTTP client's.
    pattern = DATABASE_NAME if isinstance(target, ast.Attribute) else SESSION_NAME
    return pattern.fullmatch(_tail(target)) is not None


def _mocks_session(tree: ast.Module) -> bool:
    nodes = list(ast.walk(tree))
    mocked = {
        _tail(target)
        for node in nodes
        for targets, value in [_assignment(node)]
        if _stands_in(value)
        for target in targets
    }
    if any(
        _names_session(target)
        for node in nodes
        for targets, value in [_assignment(node)]
        if _stands_in(value)
        for target in targets
    ):
        return True
    return any(
        _specifies_session(node)
        or (
            isinstance(node, ast.keyword)
            and node.arg in SESSION_KEYWORDS
            and (_stands_in(node.value) or _tail(node.value) in mocked)
        )
        or (
            isinstance(node, ast.Attribute)
            and node.attr in {"return_value", "side_effect"}
            and isinstance(node.value, ast.Attribute)
            and node.value.attr in SESSION_CALLS
        )
        for node in nodes
    )


def _mocks_internals(_path: Path, tree: ast.Module) -> bool:
    if _mocks_session(tree):
        return True
    module_marks = [
        value
        for node in tree.body
        for targets, value in [_assignment(node)]
        if value is not None and any(_tail(target) == "pytestmark" for target in targets)
    ]
    return not _marks_integration(module_marks) and _unit_patches(tree, _imported_names(tree))


def _find(root: Path, violates: Callable[[Path, ast.Module], bool]) -> set[str]:
    found = set()
    for path in (root / PACKAGE).rglob("*.py"):
        relative = path.relative_to(root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(relative))
        if violates(REPO_ROOT / relative, tree):
            found.add(relative.as_posix())
    return found


def find_files(root: Path) -> set[str]:
    """Find test files with an ORM double or a SQLite copy of a production table."""
    return _find(root, _violates)


def find_mock_files(root: Path) -> set[str]:
    """Find test files that mock a session or, outside integration tests, an ``app`` name."""
    return _find(root, _mocks_internals)


def _entries(contents: str) -> Counter[str]:
    return Counter(
        stripped
        for line in contents.splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True)


def _problems(
    root: Path, base: str | None, allowlist: str, found: set[str], remedy: str
) -> list[str]:
    path = root / allowlist
    listed = _entries(path.read_text(encoding="utf-8")) if path.exists() else Counter()
    messages = [f"{name}: {remedy}" for name in sorted(found - listed.keys())]
    messages.extend(
        f"{name}: delete the stale allowlist entry" for name in sorted(listed.keys() - found)
    )
    messages.extend(
        f"{name}: delete the duplicate allowlist entries"
        for name in sorted(listed)
        if listed[name] > 1
    )
    if base and _git(root, "ls-tree", base, "--", allowlist):
        previous = _entries(_git(root, "show", f"{base}:{allowlist}"))
        messages.extend(
            f"{name}: delete the new allowlist entry and replace the double"
            for name in sorted(listed.keys() - previous.keys())
        )
    if messages:
        messages.append(f"{len(messages)} problem(s) in {allowlist}")
    return messages


def main(argv: list[str] | None = None) -> int:
    """Report new violations, stale entries, and growth since the base revision."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--base")
    args = parser.parse_args(argv)
    fakes = find_files(args.root)
    # A file with a fake ORM double is tracked once, by the list that is closest to empty.
    messages = [
        *_problems(
            args.root,
            args.base,
            ALLOWLIST,
            fakes,
            "use PostgreSQL or a unit test without a fake ORM or a SQLite copy of a table",
        ),
        *_problems(
            args.root,
            args.base,
            MOCK_ALLOWLIST,
            find_mock_files(args.root) - fakes,
            "use PostgreSQL or call the code without mocking its session or app internals",
        ),
    ]
    for message in messages:
        print(message, file=sys.stderr)
    return int(bool(messages))


if __name__ == "__main__":
    raise SystemExit(main())
