"""Operator mutants: one small AST change inside a module-level function or method."""

import ast
import re
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

CODE_LIKE = re.compile(r"[A-Za-z0-9_.:/-]{2,64}")
LOGGING_METHODS = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}
)
UNMUTATED_FIELDS = frozenset({"annotation", "returns", "type_params", "type_comment"})

COMPARE_SWAPS: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}
ARITH_SWAPS: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
}
SYMBOLS: dict[type[ast.AST], str] = {
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Is: "is",
    ast.IsNot: "is not",
    ast.In: "in",
    ast.NotIn: "not in",
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.And: "and",
    ast.Or: "or",
}


@dataclass(frozen=True)
class Target:
    """A module-level function or method, with the classes that enclose it."""

    qualname: str
    classes: tuple[ast.ClassDef, ...]
    node: FunctionNode


@dataclass(frozen=True)
class Mutant:
    """One mutation of one function, as written to plans and ``mutants.jsonl``."""

    id: str
    file: str
    line: int
    col: int
    function: str
    def_line: int
    kind: str
    operator: str
    description: str
    lines: tuple[int, ...] = field(default=(), compare=False)

    def record(self) -> dict:
        """Return the ``mutants.jsonl`` row."""
        return {
            "id": self.id,
            "file": self.file,
            "line": self.line,
            "function": self.function,
            "kind": self.kind,
            "operator": self.operator,
            "description": self.description,
        }

    def plan_entry(self) -> dict:
        """Return the row plus what a worker needs to rebuild the mutation."""
        return {**self.record(), "def_line": self.def_line, "col": self.col}

    @classmethod
    def from_entry(cls, entry: dict) -> "Mutant":
        """Rebuild a mutant from a plan entry."""
        return cls(
            id=entry["id"],
            file=entry["file"],
            line=entry["line"],
            col=entry["col"],
            function=entry["function"],
            def_line=entry["def_line"],
            kind=entry["kind"],
            operator=entry["operator"],
            description=entry["description"],
        )


@dataclass
class _Site:
    line: int
    col: int
    operator: str
    description: str
    lines: tuple[int, ...]
    apply: Callable[[], None]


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


def find_target(tree: ast.Module, qualname: str, def_line: int) -> Target | None:
    """Return the function or method with this qualified name defined on ``def_line``."""
    for target in iter_targets(tree):
        if target.qualname == qualname and target.node.lineno == def_line:
            return target
    return None


def operator_mutants(file: str, source: str, per_line: int = 2) -> list[Mutant]:
    """Return the operator mutants of every function in ``source``, at most ``per_line`` a line."""
    by_line: dict[int, dict[str, Mutant]] = {}
    for target in iter_targets(ast.parse(source)):
        for site in _sites(target.node):
            mutant_id = f"{file}:{site.line}:{site.col}:{site.operator}"
            by_line.setdefault(site.line, {}).setdefault(
                mutant_id,
                Mutant(
                    id=mutant_id,
                    file=file,
                    line=site.line,
                    col=site.col,
                    function=target.qualname,
                    def_line=target.node.lineno,
                    kind="operator",
                    operator=site.operator,
                    description=site.description,
                    lines=site.lines,
                ),
            )
    chosen = [
        mutant
        for candidates in by_line.values()
        for mutant in sorted(candidates.values(), key=lambda m: zlib.crc32(m.id.encode()))[
            :per_line
        ]
    ]
    return sorted(chosen, key=lambda m: (m.line, m.col, m.operator))


def apply_operator(node: FunctionNode, mutant: Mutant) -> bool:
    """Apply ``mutant`` to ``node`` in place; return whether its site was found."""
    for site in _sites(node):
        if (site.line, site.col, site.operator) == (mutant.line, mutant.col, mutant.operator):
            site.apply()
            return True
    return False


def _sites(node: FunctionNode) -> list[_Site]:
    sites: list[_Site] = []
    for index, stmt in enumerate(node.body):
        _visit(stmt, node, "body", index, stmt, False, sites)
    return sites


def _visit(
    node: ast.AST,
    parent: ast.AST,
    name: str,
    index: int | None,
    stmt: ast.stmt,
    quiet: bool,
    sites: list[_Site],
) -> None:
    if isinstance(node, ast.stmt):
        stmt = node
    sites.extend(_node_sites(node, parent, name, index, stmt, quiet))
    quiet = quiet or isinstance(node, ast.JoinedStr) or _is_logging_call(node)
    for child_name, value in ast.iter_fields(node):
        if child_name in UNMUTATED_FIELDS:
            continue
        if isinstance(value, list):
            for child_index, child in enumerate(value):
                if isinstance(child, ast.AST):
                    _visit(child, node, child_name, child_index, stmt, quiet, sites)
        elif isinstance(value, ast.AST):
            _visit(value, node, child_name, None, stmt, quiet, sites)


def _node_sites(
    node: ast.AST, parent: ast.AST, name: str, index: int | None, stmt: ast.stmt, quiet: bool
) -> Iterator[_Site]:
    if isinstance(node, ast.Compare):
        for position, op in enumerate(node.ops):
            swap = COMPARE_SWAPS.get(type(op))
            if swap is not None:
                left = node.left if position == 0 else node.comparators[position - 1]
                yield _site(
                    left,
                    node,
                    stmt,
                    "compare",
                    f"{SYMBOLS[type(op)]} -> {SYMBOLS[swap]}",
                    partial(_set_item, node.ops, position, swap()),
                    end=True,
                )
    elif isinstance(node, ast.BoolOp):
        swap = ast.Or if isinstance(node.op, ast.And) else ast.And
        yield _site(
            node.values[0],
            node,
            stmt,
            "boolop",
            f"{SYMBOLS[type(node.op)]} -> {SYMBOLS[swap]}",
            partial(setattr, node, "op", swap()),
            end=True,
        )
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        yield _site(
            node,
            node,
            stmt,
            "remove_not",
            "remove not",
            partial(_replace, parent, name, index, node.operand),
        )
    elif isinstance(node, (ast.If, ast.While)) and not (
        isinstance(node.test, ast.UnaryOp) and isinstance(node.test.op, ast.Not)
    ):
        negated = ast.copy_location(ast.UnaryOp(op=ast.Not(), operand=node.test), node.test)
        yield _site(
            node.test,
            node.test,
            stmt,
            "negate_condition",
            f"negate {type(node).__name__.lower()} condition",
            partial(setattr, node, "test", negated),
        )
    elif isinstance(node, (ast.BinOp, ast.AugAssign)) and type(node.op) in ARITH_SWAPS:
        swap = ARITH_SWAPS[type(node.op)]
        left = node.left if isinstance(node, ast.BinOp) else node.target
        suffix = "=" if isinstance(node, ast.AugAssign) else ""
        yield _site(
            left,
            node,
            stmt,
            "arith" if not suffix else "augassign",
            f"{SYMBOLS[type(node.op)]}{suffix} -> {SYMBOLS[swap]}{suffix}",
            partial(setattr, node, "op", swap()),
            end=True,
        )
    elif isinstance(node, ast.Constant):
        yield from _constant_sites(node, parent, stmt, quiet)
    elif isinstance(node, ast.Return) and not (
        node.value is None or (isinstance(node.value, ast.Constant) and node.value.value is None)
    ):
        none = ast.copy_location(ast.Constant(value=None), node.value)
        yield _site(
            node,
            node,
            stmt,
            "return_none",
            "return <expr> -> return None",
            partial(setattr, node, "value", none),
        )
    elif isinstance(node, ast.Expr) and _is_call(node.value):
        call = node.value.value if isinstance(node.value, ast.Await) else node.value
        yield _site(
            node,
            node,
            stmt,
            "call_to_pass",
            f"{_short(call.func)}(...) -> pass",
            partial(_replace, parent, name, index, ast.copy_location(ast.Pass(), node)),
        )


def _constant_sites(
    node: ast.Constant, parent: ast.AST, stmt: ast.stmt, quiet: bool
) -> Iterator[_Site]:
    value = node.value
    if isinstance(value, bool):
        yield _site(
            node,
            node,
            stmt,
            "bool",
            f"{value} -> {not value}",
            partial(setattr, node, "value", not value),
        )
    elif isinstance(value, (int, float)):
        changed = 1 if value == 0 else 0 if value == 1 else value + 1
        if changed != value:
            yield _site(
                node,
                node,
                stmt,
                "number",
                f"{value!r} -> {changed!r}",
                partial(setattr, node, "value", changed),
            )
    elif (
        isinstance(value, str)
        and not quiet
        and not isinstance(parent, ast.Expr)
        and CODE_LIKE.fullmatch(value)
    ):
        yield _site(
            node,
            node,
            stmt,
            "string",
            f"{value!r} -> {value + '_x'!r}",
            partial(setattr, node, "value", value + "_x"),
        )


def _site(
    anchor: ast.AST,
    node: ast.AST,
    stmt: ast.stmt,
    operator: str,
    description: str,
    apply: Callable[[], None],
    *,
    end: bool = False,
) -> _Site:
    line, col = (
        (anchor.end_lineno, anchor.end_col_offset) if end else (anchor.lineno, anchor.col_offset)
    )
    covered = {*range(node.lineno, (node.end_lineno or node.lineno) + 1), stmt.lineno}
    return _Site(line or 0, col or 0, operator, description, tuple(sorted(covered)), apply)


def _set_item(items: list, index: int, value: object) -> None:
    items[index] = value


def _replace(parent: ast.AST, name: str, index: int | None, value: ast.AST) -> None:
    if index is None:
        setattr(parent, name, value)
    else:
        getattr(parent, name)[index] = value


def _is_call(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) or (
        isinstance(node, ast.Await) and isinstance(node.value, ast.Call)
    )


def _is_logging_call(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    receiver = node.func.value
    name = getattr(receiver, "id", None) or getattr(receiver, "attr", None) or ""
    return node.func.attr in LOGGING_METHODS and ("log" in name.lower() or name == "warnings")


def _short(node: ast.expr) -> str:
    text = ast.unparse(node)
    return text if len(text) <= 40 else text[:37] + "..."
