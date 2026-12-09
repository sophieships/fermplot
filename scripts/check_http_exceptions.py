#!/usr/bin/env python3
"""Reject raises of HTTPException outside the functions listed for migration."""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

from check_session_commits import PACKAGE, REPO_ROOT, own_nodes, read_allowlist, scopes

ALLOWLIST = "backend/http-exception-allowlist.txt"


def _is_http_exception(node: ast.expr | None, names: set[str], modules: set[str]) -> bool:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id in names
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "HTTPException"
        and ast.unparse(node.value) in modules
    )


def _bindings(
    nodes: list[ast.AST], inherited: tuple[set[str], set[str]]
) -> tuple[set[str], set[str]]:
    names, modules = (set(bindings) for bindings in inherited)
    for node in nodes:
        if isinstance(node, ast.Import):
            modules.update(
                alias.asname or alias.name
                for alias in node.names
                if alias.name in {"fastapi", "fastapi.exceptions"}
            )
        elif isinstance(node, ast.ImportFrom) and node.module in {"fastapi", "fastapi.exceptions"}:
            names.update(
                alias.asname or alias.name for alias in node.names if alias.name == "HTTPException"
            )
    for node in sorted(nodes, key=lambda node: getattr(node, "lineno", 0)):
        if isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if _is_http_exception(node.value, names, modules):
                names.update(target.id for target in targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            if _is_http_exception(node.type, names, modules):
                names.add(node.name)
    return names, modules


def find_sites(root: Path) -> set[str]:
    """Return one key per scope containing a raise of HTTPException."""
    sites: set[str] = set()
    for path in sorted((root / PACKAGE).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        bindings = {"": ({"HTTPException"}, {"fastapi", "fastapi.exceptions"})}
        for qualname, scope in scopes(tree):
            parent = qualname.rpartition(".")[0] or ("" if scope is tree else "<module>")
            nodes = own_nodes(scope)
            bindings[qualname] = _bindings(nodes, bindings[parent])
            if any(
                isinstance(node, ast.Raise) and _is_http_exception(node.exc, *bindings[qualname])
                for node in nodes
            ):
                sites.add(f"{relative}::{qualname}")
    return sites


def main(argv: list[str] | None = None) -> int:
    """Report raises without an allowlist key and allowlist keys without a raise."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    root = parser.parse_args(argv).root
    found = find_sites(root)
    listed = read_allowlist(root / ALLOWLIST)
    failed = False
    for key in sorted(found | listed.keys()):
        if key not in listed:
            print(f"{key}: raise a coded Refusal in place of HTTPException", file=sys.stderr)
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
