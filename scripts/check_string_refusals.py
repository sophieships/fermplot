#!/usr/bin/env python3
"""Fail when backend application code refuses with a 422 whose detail is a plain string.

Every ``422`` answers a coded detail (see ``backend/app/kernel/refusals.py``). Under
``backend/app`` this check fails on:

- an ``HTTPException`` with status ``422`` (``422``, ``status.HTTP_422_...``) whose
  ``detail`` is a string literal, an f-string or a sum of them;
- a ``Refusal`` of kind ``RefusalKind.INVALID`` built without a code, or with
  ``None`` as its code.

A detail or code computed by a name or a call is left to the conformance lanes.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "backend/app"


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_422(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Constant):
        return node.value == 422
    return node is not None and _name(node).startswith("HTTP_422_")


def _is_text(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_text(node.left) or _is_text(node.right)
    return False


def _argument(call: ast.Call, position: int, keyword: str) -> ast.expr | None:
    for item in call.keywords:
        if item.arg == keyword:
            return item.value
    return call.args[position] if len(call.args) > position else None


def violations(source: str) -> list[tuple[int, str]]:
    """Return the line and description of each plain-string 422 refusal in ``source``."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        callee = _name(node.func)
        if callee == "HTTPException":
            status = _argument(node, 0, "status_code")
            if _is_422(status) and _is_text(_argument(node, 1, "detail")):
                found.append((node.lineno, "HTTPException(422) with a plain-string detail"))
        elif callee == "Refusal":
            kind = _argument(node, 0, "kind")
            code = _argument(node, 1, "code")
            no_code = code is None or (isinstance(code, ast.Constant) and code.value is None)
            if kind is not None and _name(kind) == "INVALID" and no_code:
                found.append((node.lineno, "Refusal(RefusalKind.INVALID) without a code"))
    return found


def main(argv: list[str] | None = None) -> int:
    """Scan the package and print each plain-string 422 refusal; return 1 if any exist."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    root = parser.parse_args(argv).root
    failures = [
        f"{path.relative_to(root)}:{line}: {message}"
        for path in sorted((root / PACKAGE).rglob("*.py"))
        for line, message in violations(path.read_text())
    ]
    for failure in failures:
        print(failure)
    if failures:
        print(
            "A 422 answers a coded detail; use Refusal(RefusalKind.INVALID, code=...) "
            "(see backend/app/kernel/refusals.py).",
            file=sys.stderr,
        )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
