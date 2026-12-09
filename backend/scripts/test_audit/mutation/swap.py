"""Swap a mutant's code object into the live functions of the running process.

Every reference to a function (routes, validators, listeners, ``from x import f``) keeps
the same function object, so replacing ``__code__`` reaches all of them at once.
"""

import ast
import copy
import functools
import gc
import importlib
import sys
import types
import weakref
from dataclasses import dataclass, field
from pathlib import Path

from scripts.test_audit.mutation.extreme import (
    FunctionNode,
    Mutant,
    Target,
    apply_extreme,
    find_target,
)

_LRU_WRAPPER = type(functools.lru_cache(maxsize=None)(lambda: None))
_CodeKey = tuple[str, str, int]


class MutantError(Exception):
    """The mutant cannot be applied to the code loaded in this process."""


@dataclass(frozen=True)
class _Compiled:
    module: str
    path: Path
    original: types.CodeType
    mutated: types.CodeType


@dataclass
class Activation:
    """A mutant swapped into live functions, undone by :meth:`restore`."""

    swaps: list[tuple[types.FunctionType, types.CodeType]]
    caches: list[object] = field(default_factory=list)

    def restore(self) -> None:
        """Put the original code back and drop results cached under the mutant."""
        while self.swaps:
            function, code = self.swaps.pop()
            function.__code__ = code
        _clear(self.caches)


@dataclass
class _Index:
    modules: int
    functions: dict[int, list[weakref.ref[types.FunctionType]]]
    codes: dict[_CodeKey, list[types.CodeType]]
    caches: dict[int, list[object]]


class Swapper:
    """Compile mutants of the sources under ``root`` and swap them into live functions."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._compiled: dict[str, _Compiled | MutantError] = {}
        self._index: _Index | None = None

    def prepare(self, mutant: Mutant) -> None:
        """Compile ``mutant`` now so a failure costs no fixture setup.

        Raises:
            MutantError: The source no longer holds the function or the mutation site.
        """
        self._compile(mutant)

    def activate(self, mutant: Mutant) -> Activation:
        """Swap ``mutant`` into every live function built from its target.

        Every cache wrapper reachable from the target's module is cleared.

        Raises:
            MutantError: The live code does not match the source, or a swap is impossible.
        """
        compiled = self._compile(mutant)
        try:
            module = importlib.import_module(compiled.module)
        except Exception as exc:  # noqa: BLE001 - any import failure leaves nothing to mutate
            raise MutantError(f"cannot import {compiled.module}: {exc}") from exc
        filename = getattr(module, "__file__", None) or ""
        if Path(filename).resolve() != compiled.path.resolve():
            raise MutantError(f"{compiled.module} is loaded from {filename}")
        key = (filename, compiled.original.co_qualname, compiled.original.co_firstlineno)
        live = [code for code in self._codes(key) if code == compiled.original]
        if not live:
            raise MutantError(f"no live function matches {mutant.function} in the source")
        index = self._current_index()
        plan = [(f, code, compiled.mutated) for code in live for f in _alive(index, code)]
        activation = Activation([])
        try:
            for function, original, replacement in plan:
                function.__code__ = replacement
                activation.swaps.append((function, original))
        except ValueError as exc:
            activation.restore()
            raise MutantError(f"cannot swap {mutant.function}: {exc}") from exc
        caches = {id(c): c for f, _, _ in plan for c in index.caches.get(id(f), [])}
        caches.update((id(c), c) for c in _namespace_caches(module))
        activation.caches = list(caches.values())
        _clear(activation.caches)
        return activation

    def _compile(self, mutant: Mutant) -> _Compiled:
        cached = self._compiled.get(mutant.id)
        if cached is None:
            try:
                cached = _compile(self.root, mutant)
            except MutantError as exc:
                cached = exc
            self._compiled[mutant.id] = cached
        if isinstance(cached, MutantError):
            raise cached
        return cached

    def _codes(self, key: _CodeKey) -> list[types.CodeType]:
        index = self._current_index()
        if key not in index.codes:
            index = self._current_index(force=True)
        return index.codes.get(key, [])

    def _current_index(self, *, force: bool = False) -> _Index:
        if force or self._index is None or self._index.modules != len(sys.modules):
            self._index = _scan()
        return self._index


def _compile(root: Path, mutant: Mutant) -> _Compiled:
    path = root / mutant.file
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, ValueError) as exc:
        raise MutantError(f"cannot read {mutant.file}: {exc}") from exc
    target = find_target(tree, mutant.function, mutant.line)
    if target is None:
        raise MutantError(f"{mutant.function} is not defined on line {mutant.line}")
    imports = _module_imports(tree)
    original = _shell_code(imports, target, target.node, path)
    node = copy.deepcopy(target.node)
    if not apply_extreme(node, mutant.operator):
        raise MutantError(f"unknown body replacement in {mutant.id}")
    mutated = _shell_code(imports, target, node, path)
    lost = sorted(set(original.co_freevars) - set(mutated.co_freevars))
    if lost:
        _keep_free_variables(node, lost)
        mutated = _shell_code(imports, target, node, path)
    if mutated.co_freevars != original.co_freevars:
        raise MutantError(f"free variables of {mutant.function} differ")
    return _Compiled(_module_name(mutant.file), path, original, mutated)


def _module_imports(tree: ast.Module) -> list[ast.stmt]:
    """Return the module-level imports, ``__future__`` first.

    The compiler emits different bytecode for ``math.isfinite(x)`` when ``math`` is a
    module-level import, so the shell needs them to reproduce the live code exactly.
    """
    found: list[ast.stmt] = []
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        stmt = pending.pop(0)
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            found.append(stmt)
        elif isinstance(stmt, (ast.If, ast.With, ast.Try, ast.TryStar)):
            handlers = [s for h in getattr(stmt, "handlers", []) for s in h.body]
            pending.extend(
                [
                    *stmt.body,
                    *getattr(stmt, "orelse", []),
                    *handlers,
                    *getattr(stmt, "finalbody", []),
                ]
            )
    return sorted(
        found, key=lambda s: not (isinstance(s, ast.ImportFrom) and s.module == "__future__")
    )


def _shell_code(
    imports: list[ast.stmt], target: Target, node: ast.stmt, path: Path
) -> types.CodeType:
    """Compile ``node`` after the module's imports, inside empty copies of its classes.

    Nothing here runs; the copies only make ``__class__``, name mangling and the
    generated bytecode match the live function.
    """
    wrapped: ast.stmt = node
    for cls in reversed(target.classes):
        shell = ast.ClassDef(
            name=cls.name,
            bases=cls.bases,
            keywords=cls.keywords,
            body=[wrapped],
            decorator_list=[],
            type_params=cls.type_params,
        )
        wrapped = ast.copy_location(shell, cls)
    module = ast.Module(body=[*imports, wrapped], type_ignores=[])
    try:
        code = compile(module, str(path), "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        raise MutantError(f"mutated {target.qualname} does not compile: {exc}") from exc
    found = _find_code(code, target.qualname)
    if found is None:
        raise MutantError(f"compiled module has no {target.qualname}")
    return found


def _find_code(code: types.CodeType, qualname: str) -> types.CodeType | None:
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            if const.co_qualname == qualname:
                return const
            found = _find_code(const, qualname)
            if found is not None:
                return found
    return None


def _keep_free_variables(node: FunctionNode, names: list[str]) -> None:
    """Insert ``if False: (names,)`` so the function keeps the closure cells it had.

    A live function's closure must match its code's free variables, or the swap fails.
    """
    anchor = node.body[0]
    keep = ast.If(
        test=ast.Constant(value=False),
        body=[ast.Expr(ast.Tuple([ast.Name(n, ast.Load()) for n in names], ast.Load()))],
        orelse=[],
    )
    for child in ast.walk(keep):
        if isinstance(child, (ast.expr, ast.stmt)):
            ast.copy_location(child, anchor)
            child.end_lineno, child.end_col_offset = anchor.lineno, anchor.col_offset
    node.body.insert(0, keep)


def _namespace_caches(module: types.ModuleType) -> list[object]:
    """Return the cache wrappers reachable from the module's globals and its own classes."""
    found: dict[int, object] = {}
    seen: set[int] = set()
    pending = list(vars(module).values())
    while pending:
        obj = pending.pop()
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        kind = type(obj)
        if issubclass(kind, (staticmethod, classmethod)):
            pending.append(obj.__func__)
        elif issubclass(kind, type):
            if obj.__module__ == module.__name__:
                pending.extend(vars(obj).values())
        elif callable(getattr(kind, "cache_clear", None)) or (
            kind is types.FunctionType and callable(obj.__dict__.get("cache_clear"))
        ):
            found[id(obj)] = obj
    return list(found.values())


def _module_name(file: str) -> str:
    parts = list(Path(file).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _scan() -> _Index:
    functions: dict[int, list[weakref.ref[types.FunctionType]]] = {}
    codes: dict[_CodeKey, list[types.CodeType]] = {}
    caches: dict[int, list[object]] = {}
    for obj in gc.get_objects():
        kind = type(obj)
        if kind is types.FunctionType:
            code = obj.__code__
            refs = functions.setdefault(id(code), [])
            if not refs:
                key = (code.co_filename, code.co_qualname, code.co_firstlineno)
                codes.setdefault(key, []).append(code)
            refs.append(weakref.ref(obj))
        elif kind is _LRU_WRAPPER:
            wrapped = getattr(obj, "__wrapped__", None)
            if wrapped is not None:
                caches.setdefault(id(wrapped), []).append(obj)
    return _Index(len(sys.modules), functions, codes, caches)


def _alive(index: _Index, code: types.CodeType) -> list[types.FunctionType]:
    return [
        function
        for ref in index.functions.get(id(code), [])
        if (function := ref()) is not None and function.__code__ is code
    ]


def _clear(caches: list[object]) -> None:
    for cache in caches:
        clear = getattr(cache, "cache_clear", None)
        if not callable(clear):
            raise MutantError(f"{type(cache).__name__} has no callable cache_clear")
        clear()
