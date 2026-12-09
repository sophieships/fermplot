"""Extreme mutation: replace a whole function body with a trivial one."""

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TypedDict

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
SKIPPED_DECORATORS = frozenset({"abstractmethod", "overload"})
EMPTY_VALUES = {
    "list": "[]",
    "List": "[]",
    "dict": "{}",
    "Dict": "{}",
    "set": "set()",
    "Set": "set()",
    "frozenset": "frozenset()",
    "FrozenSet": "frozenset()",
    "tuple": "()",
    "Tuple": "()",
    "str": "''",
    "int": "0",
    "float": "0.0",
}
BODIES = {
    "empty_body": "pass",
    "return_none": "return None",
    "return_true": "return True",
    "return_false": "return False",
    "empty_generator": "return\nyield",
}


@dataclass(frozen=True)
class Target:
    """A module-level function or method, with the classes that enclose it."""

    qualname: str
    classes: tuple[ast.ClassDef, ...]
    node: FunctionNode


class MutantRecord(TypedDict):
    """Serialized identity and description of a mutant."""

    id: str
    file: str
    line: int
    function: str
    operator: str
    description: str


@dataclass(frozen=True)
class Mutant:
    """One body replacement of one function, as written to plans and ``mutants.jsonl``."""

    id: str
    file: str
    line: int
    function: str
    operator: str
    description: str
    lines: tuple[int, ...] = field(default=(), compare=False)

    def record(self) -> MutantRecord:
        """Return the plan entry and ``mutants.jsonl`` row."""
        return {
            "id": self.id,
            "file": self.file,
            "line": self.line,
            "function": self.function,
            "operator": self.operator,
            "description": self.description,
        }

    @classmethod
    def from_entry(cls, entry: MutantRecord) -> "Mutant":
        """Rebuild a mutant from a plan entry."""
        return cls(
            id=entry["id"],
            file=entry["file"],
            line=entry["line"],
            function=entry["function"],
            operator=entry["operator"],
            description=entry["description"],
        )


@dataclass(frozen=True)
class FunctionVariants:
    """The extreme variants of one function and the body lines whose execution means a call."""

    qualname: str
    def_line: int
    lines: tuple[int, ...]
    mutants: tuple[Mutant, ...]


def iter_targets(tree: ast.Module) -> Iterator[Target]:
    """Yield every module-level function and method, nested classes included."""
    yield from _targets(tree.body, ())


def _targets(body: list[ast.stmt], classes: tuple[ast.ClassDef, ...]) -> Iterator[Target]:
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qualname = ".".join([*(cls.name for cls in classes), stmt.name])
            yield Target(qualname, classes, stmt)
        elif isinstance(stmt, ast.ClassDef):
            yield from _targets(stmt.body, (*classes, stmt))
        elif isinstance(stmt, (ast.If, ast.With)):
            yield from _targets([*stmt.body, *getattr(stmt, "orelse", [])], classes)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            handlers = [s for handler in stmt.handlers for s in handler.body]
            yield from _targets([*stmt.body, *handlers, *stmt.orelse, *stmt.finalbody], classes)


def find_target(tree: ast.Module, qualname: str, line: int) -> Target | None:
    """Return the function or method with this qualified name defined on ``line``."""
    for target in iter_targets(tree):
        if target.qualname == qualname and target.node.lineno == line:
            return target
    return None


def function_variants(file: str, source: str) -> list[FunctionVariants]:
    """Return every function in ``source`` that has at least one extreme variant."""
    found = []
    for target in iter_targets(ast.parse(source)):
        variants = _variants(target)
        if not variants:
            continue
        node = target.node
        mutants = tuple(
            Mutant(
                id=f"{file}:{node.lineno}:{node.col_offset}:{operator}",
                file=file,
                line=node.lineno,
                function=target.qualname,
                operator=operator,
                description=description,
                lines=_own_lines(node),
            )
            for operator, description in variants
        )
        found.append(FunctionVariants(target.qualname, node.lineno, _own_lines(node), mutants))
    return found


def apply_extreme(node: FunctionNode, operator: str) -> bool:
    """Replace the body of ``node`` with the variant named ``operator``; return whether known."""
    body = _body(node, operator)
    if body is None:
        return False
    node.body = body
    return True


def _variants(target: Target) -> list[tuple[str, str]]:
    node = target.node
    if _skipped(target):
        return []
    returns = _annotation(node.returns)
    optional, name = _unwrap(returns)
    if _is_generator(node):
        operators = ["empty_generator"]
    elif name == "None" or not _returns_value(node):
        operators = ["empty_body"]
    elif name == "bool" and not optional:
        operators = ["return_true", "return_false"]
    else:
        operators = ["return_none", *(["return_empty"] if name in EMPTY_VALUES else [])]
    original = [ast.dump(stmt) for stmt in _without_docstring(node.body)]
    variants = []
    for operator in operators:
        body = _body(node, operator)
        if body is not None and [ast.dump(stmt) for stmt in body] != original:
            variants.append((operator, "body -> " + "; ".join(ast.unparse(s) for s in body)))
    return variants


def _body(node: FunctionNode, operator: str) -> list[ast.stmt] | None:
    if operator == "return_empty":
        empty = EMPTY_VALUES.get(_unwrap(_annotation(node.returns))[1] or "")
        text = None if empty is None else f"return {empty}"
    else:
        text = BODIES.get(operator)
    if text is None:
        return None
    body = ast.parse(text).body
    anchor = node.body[0]
    for stmt in body:
        for child in ast.walk(stmt):
            if isinstance(child, (ast.expr, ast.stmt)):
                ast.copy_location(child, anchor)
                child.end_lineno, child.end_col_offset = anchor.lineno, anchor.col_offset
    return body


def _skipped(target: Target) -> bool:
    node = target.node
    if any(_terminal_name(d) in SKIPPED_DECORATORS for d in node.decorator_list):
        return True
    if any(_is_protocol(cls) for cls in target.classes):
        return True
    return all(_is_placeholder(stmt) for stmt in _without_docstring(node.body))


def _is_protocol(cls: ast.ClassDef) -> bool:
    return any(
        _terminal_name(base.value if isinstance(base, ast.Subscript) else base) == "Protocol"
        for base in cls.bases
    )


def _is_placeholder(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
        return stmt.value.value is Ellipsis
    if isinstance(stmt, ast.Return):
        return stmt.value is None or (
            isinstance(stmt.value, ast.Constant) and stmt.value.value is None
        )
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        exc = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
        return _terminal_name(exc) == "NotImplementedError"
    return False


def _without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    first = body[0] if body else None
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return body[1:]
    return body


def _own_nodes(node: FunctionNode) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(node.body)
    while pending:
        current = pending.pop()
        yield current
        if not isinstance(current, NESTED_SCOPES):
            pending.extend(ast.iter_child_nodes(current))


def _is_generator(node: FunctionNode) -> bool:
    return any(isinstance(child, (ast.Yield, ast.YieldFrom)) for child in _own_nodes(node))


def _returns_value(node: FunctionNode) -> bool:
    return any(
        isinstance(child, ast.Return)
        and child.value is not None
        and not (isinstance(child.value, ast.Constant) and child.value.value is None)
        for child in _own_nodes(node)
    )


def _own_lines(node: FunctionNode) -> tuple[int, ...]:
    lines = set(range(node.body[0].lineno, (node.end_lineno or node.lineno) + 1))
    for child in _own_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines -= set(range(child.body[0].lineno, (child.end_lineno or child.lineno) + 1))
    return tuple(sorted(lines))


def _annotation(node: ast.expr | None) -> ast.expr | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return None
    return node


def _unwrap(node: ast.expr | None) -> tuple[bool, str | None]:
    if node is None:
        return False, None
    if isinstance(node, ast.Constant) and node.value is None:
        return False, "None"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        sides = [node.left, node.right]
        others = [side for side in sides if _unwrap(side)[1] != "None"]
        if len(others) == 1:
            return True, _unwrap(others[0])[1]
        return False, None
    if isinstance(node, ast.Subscript):
        if _terminal_name(node.value) == "Optional":
            return True, _unwrap(node.slice)[1]
        return False, _terminal_name(node.value)
    return False, _terminal_name(node)


def _terminal_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None
