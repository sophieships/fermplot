#!/usr/bin/env python3
"""Reject backend assertions that compare application declarations with literals.

A finding is keyed as `constant-assert backend/tests/<file>.py::<scope>`.
The allowlist accounts for each existing finding once, including multiple findings
in the same scope.
"""

from __future__ import annotations

import argparse
import ast
import re
import symtable
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum, auto
from importlib.util import resolve_name
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = "scripts/review-rules-allowlist.txt"
TESTS = "backend/tests"
TEST_FILE_SIZE_CAP = 50_000
TEST_FILE_SIZE_CEILINGS: dict[str, int] = {
    "backend/tests/test_artifacts_api.py": 56_000,
    "backend/tests/test_response_foundation.py": 79_000,
    "backend/tests/test_retained_execution.py": 72_000,
    "backend/tests/test_runs_api.py": 89_000,
    "backend/tests/test_study_planning_commands.py": 65_000,
}
WRAPPERS = frozenset({"len", "set", "list", "sorted", "tuple", "frozenset"})
ENUM_BASES = frozenset({"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag", "ReprEnum"})


class Kind(Enum):
    """Distinguish declarations from the values named by assertions."""

    CONSTANT = auto()
    ENUM = auto()
    MODEL = auto()
    FINAL = auto()


def _literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return type(node.value) in {int, float, complex, str}
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(_literal(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None and _literal(key) for key in node.keys) and all(
            _literal(value) for value in node.values
        )
    return (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.UAdd | ast.USub)
        and isinstance(node.operand, ast.Constant)
        and type(node.operand.value) in {int, float, complex}
    )


def _dotted(node: ast.expr) -> tuple[str, ...]:
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Attribute) and (base := _dotted(node.value)):
        return (*base, node.attr)
    return ()


def _scope_nodes(node: ast.AST) -> Iterator[ast.AST]:
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield from _scope_nodes(child)


def _import_paths(node: ast.Import | ast.ImportFrom, package: str) -> Iterator[tuple[str, str]]:
    if isinstance(node, ast.Import):
        for item in node.names:
            first, *_ = item.name.split(".")
            yield (item.asname, item.name) if item.asname else (first, first)
    else:
        module = node.module or ""
        if node.level:
            if node.level > len(package.split(".")) or not package:
                return
            module = resolve_name("." * node.level + module, package)
        for item in node.names:
            if item.name != "*":
                yield item.asname or item.name, f"{module}.{item.name}"


class Scope:
    """Index the declarations and lexical bindings in a Python scope."""

    def __init__(
        self,
        node: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        table: symtable.SymbolTable,
        package: str,
        parent: Scope | None = None,
    ) -> None:
        self.table = table
        self.package = package
        self.parent = parent
        self.imports: dict[str, str] = {}
        self.classes: dict[str, ast.ClassDef] = {}
        self.annotations: dict[str, ast.expr] = {}
        self.assertions: list[ast.Assert] = []
        self.children: list[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef] = []
        self.reassignments: set[str] = set()
        for child in _scope_nodes(node):
            if isinstance(child, ast.Import | ast.ImportFrom):
                self.imports.update(_import_paths(child, package))
            elif isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                self.children.append(child)
                if isinstance(child, ast.ClassDef):
                    self.classes[child.name] = child
            elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                self.annotations[child.target.id] = child.annotation
            elif isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store | ast.Del):
                self.reassignments.add(child.id)
            elif isinstance(child, ast.Assert):
                self.assertions.append(child)

    def child(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> Scope:
        """Find the symbol table for a child class or function body."""
        tables = self.table.get_children()
        if node.type_params:
            parameters = next(
                table
                for table in tables
                if table.get_type() in ("type parameter", "type parameters")
                and table.get_lineno() == node.lineno
            )
            tables = parameters.get_children()
        kind = "class" if isinstance(node, ast.ClassDef) else "function"
        table = next(
            child
            for child in tables
            if child.get_type() == kind
            and child.get_name() == node.name
            and child.get_lineno() == node.lineno
        )
        return Scope(node, table, self.package, self)

    def binding(self, name: str) -> tuple[Scope, symtable.Symbol] | None:
        """Find the scope that binds a name used here."""
        if name in self.table.get_identifiers():
            symbol = self.table.lookup(name)
            if symbol.is_local() or symbol.is_imported() or symbol.is_assigned():
                return self, symbol
            if symbol.is_global():
                module = self
                while module.parent is not None:
                    module = module.parent
                if module is not self:
                    return module.binding(name)
                return None
        parent = self.parent
        while parent is not None and parent.table.get_type() == "class":
            parent = parent.parent
        return parent.binding(name) if parent is not None else None


def _parse(path: Path, package: str) -> Scope:
    source = path.read_text(encoding="utf-8")
    return Scope(
        ast.parse(source, filename=str(path)), symtable.symtable(source, str(path), "exec"), package
    )


class Declarations:
    """Resolve application imports and class declarations without importing test dependencies."""

    def __init__(self, root: Path) -> None:
        self.backend = root / "backend"
        self.modules: dict[str, Scope | None] = {}

    def _module(self, name: str) -> Scope | None:
        if name not in self.modules:
            path = self.backend.joinpath(*name.split("."))
            if path.with_suffix(".py").is_file():
                self.modules[name] = _parse(path.with_suffix(".py"), name.rpartition(".")[0])
            elif (path / "__init__.py").is_file():
                self.modules[name] = _parse(path / "__init__.py", name)
            else:
                self.modules[name] = None
        return self.modules[name]

    def _imported_kind(
        self, path: tuple[str, ...], seen: frozenset[tuple[Scope, tuple[str, ...]]]
    ) -> Kind | None:
        match path:
            case ("enum", name) if name in ENUM_BASES:
                return Kind.ENUM
            case ("pydantic", "BaseModel") | ("pydantic", "RootModel"):
                return Kind.MODEL
            case ("typing" | "typing_extensions", "Final"):
                return Kind.FINAL
            case ("app", *_):
                for index in range(len(path) - 1, 0, -1):
                    if module := self._module(".".join(path[:index])):
                        return self.kind(module, path[index:], seen)
        return None

    def kind(
        self,
        scope: Scope,
        parts: tuple[str, ...],
        seen: frozenset[tuple[Scope, tuple[str, ...]]] = frozenset(),
    ) -> Kind | None:
        """Identify a declaration or one of its values by its dotted name."""
        if not parts or (scope, parts) in seen or not (binding := scope.binding(parts[0])):
            return None
        seen = seen | {(scope, parts)}
        owner, symbol = binding
        name, *attributes = parts
        if symbol.is_imported() and not symbol.is_assigned() and name in owner.imports:
            imported = owner.imports[name].split(".")
            return self._imported_kind((*imported, *attributes), seen)

        if owner.package.partition(".")[0] != "app":
            return None
        if (
            len(symbol.get_namespaces()) == 1
            and name in owner.classes
            and name not in owner.reassignments
        ):
            cls = owner.classes[name]
            for base in cls.bases:
                base = base.value if isinstance(base, ast.Subscript) else base
                kind = self.kind(owner, _dotted(base), seen)
                if kind is Kind.MODEL and attributes == ["model_fields"]:
                    return Kind.CONSTANT
                if kind is Kind.ENUM and len(attributes) == 2 and attributes[1] == "value":
                    members = owner.child(cls).table
                    if (
                        attributes[0] in members.get_identifiers()
                        and members.lookup(attributes[0]).is_assigned()
                    ):
                        return Kind.CONSTANT
                if kind in {Kind.ENUM, Kind.MODEL} and not attributes:
                    return kind

        if owner.parent is not None or attributes:
            return None
        if symbol.is_assigned() and not symbol.is_namespace():
            annotation = owner.annotations.get(name)
            if isinstance(annotation, ast.Subscript):
                annotation = annotation.value
            if name.isupper() or (
                annotation is not None and self.kind(owner, _dotted(annotation), seen) is Kind.FINAL
            ):
                return Kind.CONSTANT
        return None

    def restates_code(self, scope: Scope, node: ast.expr) -> bool:
        """Recognize declarations and simple collections of their values."""
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            return bool(node.elts) and all(
                self.restates_code(scope, element) for element in node.elts
            )
        if isinstance(node, ast.SetComp | ast.ListComp | ast.GeneratorExp):
            if len(node.generators) != 1:
                return False
            generator = node.generators[0]
            return (
                isinstance(generator.target, ast.Name)
                and _dotted(node.elt) == (generator.target.id, "value")
                and self.kind(scope, _dotted(generator.iter)) is Kind.ENUM
            )
        if isinstance(node, ast.Call) and not node.keywords:
            func = node.func
            if (
                isinstance(func, ast.Name)
                and func.id in WRAPPERS
                and scope.binding(func.id) is None
            ):
                return len(node.args) == 1 and self.restates_code(scope, node.args[0])
            if isinstance(func, ast.Attribute) and func.attr == "keys" and not node.args:
                parts = _dotted(func.value)
                return parts[-1:] == ("model_fields",) and self.kind(scope, parts) is Kind.CONSTANT
        return self.kind(scope, _dotted(node)) is Kind.CONSTANT


def _constant_assert(node: ast.expr, scope: Scope, declarations: Declarations) -> bool:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        return any(_constant_assert(value, scope, declarations) for value in node.values)
    if not isinstance(node, ast.Compare):
        return False
    operands = [node.left, *node.comparators]
    return any(
        isinstance(operator, ast.Eq | ast.NotEq | ast.In)
        and (
            (_literal(left) and declarations.restates_code(scope, right))
            or (_literal(right) and declarations.restates_code(scope, left))
        )
        for left, operator, right in zip(operands, node.ops, operands[1:], strict=False)
    )


def _tombstone_assert(node: ast.expr, scope: Scope) -> bool:
    """Detect ``assert not hasattr(<imported_symbol>, "<literal>")`` deletion tombstones."""
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        return any(_tombstone_assert(value, scope) for value in node.values)
    if not (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)):
        return False
    call = node.operand
    if not (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "hasattr"
        and len(call.args) == 2
        and not call.keywords
        and isinstance(call.args[1], ast.Constant)
        and isinstance(call.args[1].value, str)
    ):
        return False
    target = _dotted(call.args[0])
    if not target:
        return False
    binding = scope.binding(target[0])
    return binding is not None and binding[1].is_imported()


@dataclass(frozen=True)
class Finding:
    """Locate an assertion and identify its allowlist entry."""

    path: str
    scope: str
    line: int
    rule: str = "constant-assert"

    @property
    def key(self) -> str:
        """Return the line-independent allowlist key."""
        return f"{self.rule} {self.path}::{self.scope}"


def constant_asserts(root: Path) -> Iterator[Finding]:
    """Yield assertions that compare application declarations with literal values."""
    declarations = Declarations(root)

    def scan(scope: Scope, path: str, names: tuple[str, ...] = ()) -> Iterator[Finding]:
        for node in scope.assertions:
            if _constant_assert(node.test, scope, declarations):
                yield Finding(path, ".".join(names) or "<module>", node.lineno)
        for child in scope.children:
            yield from scan(scope.child(child), path, (*names, child.name))

    for path in sorted((root / TESTS).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        package = ".".join(path.parent.relative_to(root / "backend").parts)
        yield from sorted(scan(_parse(path, package), relative), key=lambda finding: finding.line)


def tombstone_asserts(root: Path) -> Iterator[Finding]:
    """Yield ``assert not hasattr(<imported>, "<name>")`` deletion-tombstone assertions."""

    def scan(scope: Scope, path: str, names: tuple[str, ...] = ()) -> Iterator[Finding]:
        for node in scope.assertions:
            if _tombstone_assert(node.test, scope):
                yield Finding(path, ".".join(names) or "<module>", node.lineno, "tombstone-assert")
        for child in scope.children:
            yield from scan(scope.child(child), path, (*names, child.name))

    for path in sorted((root / TESTS).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        package = ".".join(path.parent.relative_to(root / "backend").parts)
        yield from sorted(scan(_parse(path, package), relative), key=lambda finding: finding.line)


def read_allowlist(root: Path) -> Counter[str]:
    """Count allowlist entries after validating them against the ratchet pattern."""
    with (root / ".repo-gates.toml").open("rb") as config_file:
        config = tomllib.load(config_file)
    pattern = re.compile(config["metrics"]["ignore_list"]["review_rules_allowlist"]["pattern"])
    listed: Counter[str] = Counter()
    text = (root / ALLOWLIST).read_text(encoding="utf-8")
    # The ratchet's multiline pattern recognizes only LF line boundaries.
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not pattern.fullmatch(line):
            raise ValueError(f"{ALLOWLIST}:{number}: invalid allowlist entry {line!r}")
        listed[line] += 1
    return listed


def _test_size_paths(root: Path) -> list[Path]:
    found: set[Path] = set()
    for pattern in (
        "backend/tests/**/*.py",
        "frontend/src/**/__tests__/**/*",
        "frontend/src/**/*.test.ts",
        "frontend/src/**/*.test.tsx",
    ):
        for path in root.glob(pattern):
            if path.is_file():
                found.add(path)
    return sorted(found)


def test_file_size_problems(root: Path) -> list[str]:
    """Enforce the 50 KB ceiling on test files outside the 20 KB production cap."""
    messages: list[str] = []
    seen: set[str] = set()
    for path in _test_size_paths(root):
        relative = path.relative_to(root).as_posix()
        seen.add(relative)
        size = path.stat().st_size
        limit = TEST_FILE_SIZE_CEILINGS.get(relative, TEST_FILE_SIZE_CAP)
        if size > limit:
            messages.append(
                f"{relative}: {size:,} bytes exceeds the test file-size limit ({limit:,} bytes)"
            )
        elif relative in TEST_FILE_SIZE_CEILINGS and size <= TEST_FILE_SIZE_CAP:
            messages.append(
                f"{relative}: {size:,} bytes is now within {TEST_FILE_SIZE_CAP:,} bytes; "
                "remove its entry from TEST_FILE_SIZE_CEILINGS"
            )
    if (root / "backend" / "tests").is_dir() and root == REPO_ROOT:
        for relative in sorted(TEST_FILE_SIZE_CEILINGS.keys() - seen):
            messages.append(
                f"{relative}: missing from tree; remove its entry from TEST_FILE_SIZE_CEILINGS"
            )
    return messages


def problems(root: Path, listed: Counter[str]) -> list[str]:
    """Return one message per site the allowlist does not account for exactly."""
    found = Counter(finding.key for finding in constant_asserts(root))
    messages: list[str] = []
    for key in sorted(found.keys() | listed.keys()):
        if found[key] > listed[key]:
            messages.append(
                f"{key}: {found[key]} finding(s), {listed[key]} listed; "
                "assert behavior that uses the value"
            )
        elif found[key] < listed[key]:
            messages.append(
                f"{key}: {listed[key]} listed, {found[key]} found; delete the stale line(s)"
            )
    for finding in tombstone_asserts(root):
        messages.append(
            f"{finding.path}:{finding.line}: {finding.key}; "
            "delete tombstone assertions for removed symbols"
        )
    messages.extend(test_file_size_problems(root))
    return messages


def main(argv: list[str] | None = None) -> int:
    """Check the allowlist or print all findings for review."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument(
        "--list", action="store_true", help="List findings with file and line numbers."
    )
    args = parser.parse_args(argv)
    try:
        listed = read_allowlist(args.root)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    if args.list:
        for finding in constant_asserts(args.root):
            print(f"{finding.path}:{finding.line}: {finding.key}")
        return 0
    messages = problems(args.root, listed)
    for message in messages:
        print(message, file=sys.stderr)
    if messages:
        print(f"review rules: {len(messages)} site(s) disagree with {ALLOWLIST}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
