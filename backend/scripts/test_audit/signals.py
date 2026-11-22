"""Production functions under ``app/`` and ``scripts/`` that no test executed."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

MEASURED_DIRECTORIES = ("app", "scripts")

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class SourceFunction:
    """A function definition in a source file."""

    file: str
    line: int
    qualname: str
    statements: int


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _body(function: FunctionNode) -> list[ast.stmt]:
    body = function.body
    return body[1:] if body and _is_docstring(body[0]) else body


def _statement_lines(function: FunctionNode) -> list[int]:
    return [
        node.lineno
        for statement in _body(function)
        for node in ast.walk(statement)
        if isinstance(node, ast.stmt)
    ]


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(), filename=str(path))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return None


def iter_functions(tree: ast.AST, prefix: str = "") -> Iterator[tuple[str, FunctionNode]]:
    """Yield ``(qualname, node)`` for every function, nested ones included."""
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, FunctionNode):
            name = f"{prefix}{node.name}"
            yield name, node
            yield from iter_functions(node, f"{name}.<locals>.")
        elif isinstance(node, ast.ClassDef):
            yield from iter_functions(node, f"{prefix}{node.name}.")
        else:
            yield from iter_functions(node, prefix)


def _source_trees(root: Path) -> Iterator[tuple[str, ast.Module]]:
    for directory in MEASURED_DIRECTORIES:
        for path in sorted((root / directory).rglob("*.py")):
            tree = _parse(path)
            if tree is not None:
                yield path.relative_to(root).as_posix(), tree


def _is_stub(function: FunctionNode) -> bool:
    names = {
        decorator.attr if isinstance(decorator, ast.Attribute) else getattr(decorator, "id", "")
        for decorator in function.decorator_list
    }
    if names & {"overload", "abstractmethod"}:
        return True
    body = _body(function)
    if len(body) != 1:
        return not body
    only = body[0]
    if isinstance(only, ast.Pass):
        return True
    if isinstance(only, ast.Expr) and isinstance(only.value, ast.Constant):
        return True
    return isinstance(only, ast.Raise) and "NotImplementedError" in ast.unparse(only)


def unexecuted_functions(root: Path, executed: dict[str, set[int]]) -> list[SourceFunction]:
    """Return outermost functions under ``app/`` and ``scripts/`` that no context executed."""
    found = []
    for relative, tree in _source_trees(root):
        lines = executed.get(relative, set())
        skipped_inside: list[str] = []
        for qualname, function in iter_functions(tree):
            if any(qualname.startswith(f"{outer}.") for outer in skipped_inside):
                continue
            statement_lines = _statement_lines(function)
            if _is_stub(function) or not statement_lines:
                continue
            if lines.isdisjoint(statement_lines):
                skipped_inside.append(qualname)
                found.append(
                    SourceFunction(relative, function.lineno, qualname, len(statement_lines))
                )
    return found
