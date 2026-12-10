#!/usr/bin/env python3
"""Reject HTTPException raises and subclass declarations outside the migration allowlist."""

from __future__ import annotations

import argparse
import ast
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.util import resolve_name
from pathlib import Path

from backend_import_graph import module_name
from check_session_commits import PACKAGE, REPO_ROOT, own_nodes, read_allowlist, scopes

ALLOWLIST = "backend/http-exception-allowlist.txt"


@dataclass
class Scope:
    """A module, class, or function and the names visible from its body."""

    path: str
    label: str
    node: ast.AST
    namespaces: tuple[str, ...]
    owner: str | None


def _follow(name: str, bindings: dict[str, str]) -> str:
    seen: set[str] = set()
    while (target := bindings.get(name, name)) != name and name not in seen:
        seen.add(name)
        name = target
    return name


def _resolve(node: ast.expr | None, namespaces: tuple[str, ...], bindings: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        for namespace in namespaces:
            name = f"{namespace}.{node.id}"
            if name in bindings:
                return _follow(name, bindings)
        return node.id
    if isinstance(node, ast.Attribute):
        return _follow(f"{_resolve(node.value, namespaces, bindings)}.{node.attr}", bindings)
    return ""


def _http_type(name: str, subclasses: set[str]) -> bool:
    return (
        name in subclasses
        or name == "HTTPException"
        or (name.startswith(("fastapi.", "starlette.")) and name.endswith(".HTTPException"))
    )


def _bind_imports(node: ast.Import | ast.ImportFrom, package: str) -> dict[str, str]:
    if isinstance(node, ast.Import):
        return {
            item.asname or item.name.split(".")[0]: (
                item.name if item.asname else item.name.split(".")[0]
            )
            for item in node.names
        }
    source = node.module or ""
    if node.level:
        source = resolve_name("." * node.level + source, package)
    return {item.asname or item.name: f"{source}.{item.name}" for item in node.names}


def _package_scopes(root: Path) -> Iterator[tuple[Scope, str]]:
    for path in sorted((root / PACKAGE).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        module = module_name(path, backend=root / "backend")
        assert module is not None
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        parent_scopes = {"": (module,)}
        classes: set[str] = set()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        for label, node in scopes(tree):
            parent = label.rpartition(".")[0]
            parents = parent_scopes[parent]
            namespaces = parents if node is tree else (f"{module}.{label}", *parents)
            parent_scopes[label] = namespaces
            if isinstance(node, ast.ClassDef):
                classes.add(label)
            yield (
                Scope(
                    relative,
                    label,
                    node,
                    namespaces,
                    parents[0] if parent in classes else None,
                ),
                package,
            )


def _annotation(node: ast.expr | None) -> ast.expr | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return ast.parse(node.value, mode="eval").body
    return node


def find_sites(root: Path) -> Counter[str]:
    """Count old-form raises and class declarations by their allowlist key."""
    bindings: dict[str, str] = {}
    definitions: list[tuple[Scope, list[ast.expr | None]]] = []
    assignments: list[tuple[Scope, str, ast.expr, bool]] = []
    raises: list[tuple[Scope, ast.expr]] = []
    subclasses: set[str] = set()
    factories: set[str] = set()
    instances: set[str] = set()
    for scope, package in _package_scopes(root):
        namespace = scope.namespaces[0]
        bindings[namespace] = namespace
        if isinstance(scope.node, ast.ClassDef):
            definitions.append((scope, list(scope.node.bases)))
        if isinstance(scope.node, ast.FunctionDef | ast.AsyncFunctionDef):
            if scope.node.returns:
                definitions.append((scope, [_annotation(scope.node.returns)]))
            positional = scope.node.args.posonlyargs + scope.node.args.args
            if scope.owner and positional and positional[0].arg in {"self", "cls"}:
                bindings[f"{namespace}.{positional[0].arg}"] = scope.owner
        for node in own_nodes(scope.node):
            if isinstance(node, ast.Import | ast.ImportFrom):
                bindings.update(
                    {
                        f"{namespace}.{name}": destination
                        for name, destination in _bind_imports(node, package).items()
                    }
                )
            elif isinstance(node, ast.arg):
                key = f"{namespace}.{node.arg}"
                bindings.setdefault(key, key)
            elif isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        key = f"{namespace}.{target.id}"
                        bindings.setdefault(key, key)
                        assignments.append((scope, key, node.value, False))
            elif isinstance(node, ast.ExceptHandler) and node.name and node.type is not None:
                key = f"{namespace}.{node.name}"
                bindings.setdefault(key, key)
                assignments.append((scope, key, node.type, True))
            elif isinstance(node, ast.Raise) and node.exc is not None:
                raises.append((scope, node.exc))

    previous = -1
    while previous != len(subclasses) + len(factories) + len(instances):
        previous = len(subclasses) + len(factories) + len(instances)
        for scope, bases in definitions:
            if any(
                _http_type(_resolve(base, scope.namespaces[1:], bindings), subclasses)
                for base in bases
            ):
                group = subclasses if isinstance(scope.node, ast.ClassDef) else factories
                group.add(scope.namespaces[0])
        for scope, key, value, caught in assignments:
            called = isinstance(value, ast.Call)
            name = _resolve(
                value.func if isinstance(value, ast.Call) else value,
                scope.namespaces,
                bindings,
            )
            if _http_type(name, subclasses):
                (instances if called or caught else subclasses).add(key)
            elif name in factories:
                (instances if called else factories).add(key)
            elif name in instances and not called:
                instances.add(key)

    sites = Counter(
        f"{scope.path}::{scope.label}"
        for scope, _ in definitions
        if isinstance(scope.node, ast.ClassDef) and scope.namespaces[0] in subclasses
    )
    for scope, exc in raises:
        called = isinstance(exc, ast.Call)
        name = _resolve(exc.func if isinstance(exc, ast.Call) else exc, scope.namespaces, bindings)
        if _http_type(name, subclasses) or name in (factories if called else instances):
            sites[f"{scope.path}::{scope.label}"] += 1
    return sites


def main(argv: list[str] | None = None) -> int:
    """Report raises without an allowlist key and allowlist keys without a raise."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    root = parser.parse_args(argv).root
    found = find_sites(root)
    listed = read_allowlist(root / ALLOWLIST)
    failed = False
    for key in sorted(found.keys() | listed.keys()):
        if key not in listed:
            print(f"{key}: use a coded Refusal in place of HTTPException", file=sys.stderr)
        elif key not in found:
            print(f"{key}: delete the stale allowlist line", file=sys.stderr)
        elif listed[key] > 1:
            print(f"{key}: delete the duplicate allowlist lines", file=sys.stderr)
        else:
            continue
        failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
