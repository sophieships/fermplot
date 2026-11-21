"""Cheap signals read from source: weak tests, never-executed and duplicated functions."""

from __future__ import annotations

import ast
import copy
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

ASSERTING_PREFIXES = ("assert", "expect", "check", "verify")
PYTEST_ASSERTIONS = {"raises", "warns", "fail", "deprecated_call"}
MOCK_CALL_PREFIXES = (
    "assert_called",
    "assert_not_called",
    "assert_any_call",
    "assert_has_calls",
    "assert_awaited",
    "assert_not_awaited",
    "assert_any_await",
    "assert_has_awaits",
)
MOCK_ATTRIBUTES = {
    "call_count",
    "called",
    "call_args",
    "call_args_list",
    "await_count",
    "awaited",
    "await_args",
    "await_args_list",
    "mock_calls",
}
MEASURED_DIRECTORIES = ("app", "scripts")
MIN_DUPLICATE_STATEMENTS = 5

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class SourceFunction:
    """A function definition in a source file."""

    file: str
    line: int
    qualname: str
    statements: int


@dataclass(frozen=True)
class WeakTest:
    """A test function a static signal flagged."""

    test: str
    line: int
    kind: str


def _helper_call(node: ast.Call, helpers: set[str]) -> bool:
    if isinstance(node.func, ast.Name):
        return node.func.id in helpers
    return (
        isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in ("self", "cls")
        and node.func.attr in helpers
    )


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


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


def _evidence(function: FunctionNode, helpers: set[str]) -> list[bool]:
    """Return one flag per assertion in ``function``: ``True`` when it only checks a mock."""
    found = []
    for node in ast.walk(function):
        if isinstance(node, ast.Assert):
            found.append(
                any(
                    isinstance(part, ast.Attribute) and part.attr in MOCK_ATTRIBUTES
                    for part in ast.walk(node.test)
                )
            )
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            bare = name.lstrip("_")
            if name.startswith(MOCK_CALL_PREFIXES):
                found.append(True)
            elif (
                bare.startswith(ASSERTING_PREFIXES)
                or name in PYTEST_ASSERTIONS
                or name == "golden"
                or _helper_call(node, helpers)
            ):
                found.append(False)
    return found


def _visible_names(tree: ast.Module) -> dict[str, str]:
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, FunctionNode) and not node.name.startswith("__"):
            names[node.name] = node.name
        elif isinstance(node, ast.ImportFrom):
            names.update((alias.asname or alias.name, alias.name) for alias in node.names)
    return names


def asserting_helpers(trees: Iterable[ast.Module]) -> dict[int, set[str]]:
    """Return, per module ``id``, the names its code can call that assert.

    A helper is a non-test function that asserts directly or through another helper; a
    module sees helpers it defines or imports by name.
    """
    modules = [(tree, _visible_names(tree)) for tree in trees]
    functions = [
        (index, node)
        for index, (tree, _) in enumerate(modules)
        for _, node in iter_functions(tree)
        if not node.name.startswith(("test", "__"))
    ]
    helpers: set[str] = set()

    def visible(index: int) -> set[str]:
        return {alias for alias, name in modules[index][1].items() if name in helpers}

    changed = True
    while changed:
        changed = False
        seen = [visible(index) for index in range(len(modules))]
        for index, node in functions:
            if node.name not in helpers and _evidence(node, seen[index]):
                helpers.add(node.name)
                changed = True
    return {id(tree): visible(index) for index, (tree, _) in enumerate(modules)}


def _mark(decorator: ast.expr) -> tuple[str, ast.Call | None] | None:
    call = decorator if isinstance(decorator, ast.Call) else None
    target = call.func if call else decorator
    if isinstance(target, ast.Attribute) and target.attr in ("skip", "xfail"):
        inner = target.value
        if isinstance(inner, ast.Attribute) and inner.attr == "mark":
            return target.attr, call
    return None


def _unconditional_marks(decorators: Sequence[ast.expr]) -> list[str]:
    kinds = []
    for decorator in decorators:
        found = _mark(decorator)
        if found is None:
            continue
        kind, call = found
        conditional = call is not None and (
            call.args or any(k.arg == "condition" for k in call.keywords)
        )
        if kind == "skip" or not conditional:
            kinds.append(kind)
    return kinds


def _module_marks(tree: ast.Module) -> list[str]:
    kinds = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
        ):
            values = (
                node.value.elts if isinstance(node.value, ast.List | ast.Tuple) else [node.value]
            )
            kinds.extend(_unconditional_marks(values))
    return kinds


def _calls_skip_at_top(function: FunctionNode) -> bool:
    return any(
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and _call_name(statement.value) == "skip"
        for statement in _body(function)
    )


def _test_functions(
    tree: ast.Module,
) -> Iterator[tuple[str, FunctionNode, list[ast.expr]]]:
    for node in tree.body:
        if isinstance(node, FunctionNode) and node.name.startswith("test"):
            yield node.name, node, []
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for item in node.body:
                if isinstance(item, FunctionNode) and item.name.startswith("test"):
                    yield f"{node.name}::{item.name}", item, node.decorator_list


def static_test_signals(root: Path) -> dict[str, list[WeakTest]]:
    """Return backend tests with no assertion, only mock assertions, or an unconditional skip.

    ``root`` is the backend directory; test ids are pytest node ids without parameters.
    """
    trees = {
        path: tree
        for path in sorted((root / "tests").rglob("*.py"))
        if (tree := _parse(path)) is not None
    }
    helpers = asserting_helpers(trees.values())
    found: dict[str, list[WeakTest]] = {"no_assertion": [], "mock_only": [], "skipped": []}
    for path, tree in trees.items():
        if not path.name.startswith("test_"):
            continue
        relative = path.relative_to(root).as_posix()
        module_marks = _module_marks(tree)
        for name, function, class_decorators in _test_functions(tree):
            test_id = f"{relative}::{name}"
            marks = module_marks + _unconditional_marks(
                [*class_decorators, *function.decorator_list]
            )
            if _calls_skip_at_top(function):
                marks.append("skip")
            for kind in sorted(set(marks)):
                found["skipped"].append(WeakTest(test_id, function.lineno, kind))
            if marks:
                continue
            evidence = _evidence(function, helpers[id(tree)])
            if not evidence:
                found["no_assertion"].append(WeakTest(test_id, function.lineno, "none"))
            elif all(evidence):
                found["mock_only"].append(WeakTest(test_id, function.lineno, "mock"))
    return found


def frontend_without_assertions(records: Iterable[dict]) -> list[str]:
    """Return passing frontend tests that made no ``expect`` call."""
    return sorted(
        record["id"]
        for record in records
        if record.get("state") == "pass" and not record.get("assertions")
    )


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


class _Normaliser(ast.NodeTransformer):
    def __init__(self, local_names: set[str]) -> None:
        self.local_names = local_names
        self.mapping: dict[str, str] = {}

    def _rename(self, name: str) -> str:
        if name not in self.local_names:
            return name
        return self.mapping.setdefault(name, f"_v{len(self.mapping)}")

    def visit_Name(self, node: ast.Name) -> ast.Name:
        node.id = self._rename(node.id)
        return node

    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.arg = self._rename(node.arg)
        node.annotation = None
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        node.annotation = ast.Constant(value=None)
        return self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.returns = None
        node.body = _body(node) or [ast.Pass()]
        return self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]


def normalised_body(function: FunctionNode) -> str:
    """Return a dump of ``function`` with docstrings, annotations and local names erased."""
    arguments = function.args
    every_argument = [
        *arguments.posonlyargs,
        *arguments.args,
        *([arguments.vararg] if arguments.vararg else []),
        *arguments.kwonlyargs,
        *([arguments.kwarg] if arguments.kwarg else []),
    ]
    local_names = {argument.arg for argument in every_argument}
    for statement in _body(function):
        for node in ast.walk(statement):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                local_names.add(node.id)
    normaliser = _Normaliser(local_names)
    signature = normaliser.visit(copy.deepcopy(arguments))
    body = [normaliser.visit(copy.deepcopy(statement)) for statement in _body(function)]
    return ast.dump(ast.Module(body=[*body], type_ignores=[])) + ast.dump(signature)


def duplicate_functions(root: Path) -> list[list[SourceFunction]]:
    """Return groups of functions with the same normalised body, largest bodies first."""
    groups: dict[str, list[SourceFunction]] = {}
    for relative, tree in _source_trees(root):
        for qualname, function in iter_functions(tree):
            statements = len(_statement_lines(function))
            if statements < MIN_DUPLICATE_STATEMENTS:
                continue
            groups.setdefault(normalised_body(function), []).append(
                SourceFunction(relative, function.lineno, qualname, statements)
            )
    duplicates = [members for members in groups.values() if len(members) >= 2]
    duplicates.sort(key=lambda members: (-members[0].statements, members[0].file))
    return duplicates
