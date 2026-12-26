"""Build the static import graph over backend ``app.*``/``scripts.*`` and test fixtures."""

from __future__ import annotations

import ast
import importlib.util
from collections.abc import Callable, Iterable
from functools import cache
from itertools import pairwise
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
TRACKED_ROOTS = ("app", "scripts")


def module_name(path: Path, *, backend: Path | None = None) -> str | None:
    """Return the dotted module name for a backend source path, or None."""
    try:
        relative = path.resolve().relative_to((backend or BACKEND).resolve())
    except ValueError:
        return None
    if relative.suffix != ".py" or relative.parts[0] not in TRACKED_ROOTS + ("tests",):
        return None
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def import_names(path: Path, tree: ast.AST) -> set[str]:
    """Return modules that a syntax tree imports or executes with Python's -m option."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, (ast.List, ast.Tuple)):
            for flag, module in pairwise(node.elts):
                if (
                    isinstance(flag, ast.Constant) and flag.value == "-m"
                    and isinstance(module, ast.Constant) and isinstance(module.value, str)
                ):
                    found.add(module.value)
        elif isinstance(node, ast.ImportFrom):
            imported = node.module or ""
            if node.level:
                package = module_name(path)
                if package is None:
                    raise ValueError(f"Cannot resolve a relative import outside the backend: {path}")
                if path.name != "__init__.py":
                    package = package.rsplit(".", 1)[0]
                imported = importlib.util.resolve_name("." * node.level + imported, package)
            found.add(imported)
            # A from-import may name a submodule or a package attribute; retain both edges.
            for alias in node.names:
                found.add(f"{imported}.{alias.name}")
    return found


def imported_modules(path: Path, tree: ast.AST) -> set[str]:
    """Return the tracked backend modules a Python syntax tree imports."""
    return {
        name for name in import_names(path, tree) if name.split(".")[0] in TRACKED_ROOTS + ("tests",)
    }


def closure(graph: dict[str, set[str]], start: str) -> set[str]:
    """Return every module reachable from ``start`` through the import graph."""
    return transitive_imports([start], lambda name: graph.get(name, ()))


def transitive_imports(
    roots: Iterable[str], read: Callable[[str], Iterable[str]]
) -> set[str]:
    """Follow imports and package initializers, reading each reachable module at most once."""
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        name = stack.pop()
        # `from app.db import bulk` may resolve to a package attribute rather than a
        # module; walk up dotted prefixes so package-level edges still count.
        candidates = [name]
        while "." in name:
            name = name.rsplit(".", 1)[0]
            candidates.append(name)
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            stack.extend(read(candidate))
    return seen


@cache
def source_closure(driver_dir: Path) -> set[str]:
    """Find backend modules reachable from all Python drivers in a directory."""

    def imports(path: Path) -> set[str]:
        return imported_modules(path, ast.parse(path.read_text(), str(path)))

    def dependencies(name: str) -> set[str]:
        path = BACKEND / name.replace(".", "/")
        for source in (path / "__init__.py", path.with_suffix(".py")):
            if source.is_file():
                return imports(source)
        return set()

    drivers = driver_dir.glob("*.py")
    return transitive_imports((name for path in drivers for name in imports(path)), dependencies)


def dependents(graph: dict[str, set[str]], target: str) -> set[str]:
    """Return every module whose ``closure`` contains ``target``, ``target`` included."""
    reverse: dict[str, set[str]] = {}
    for name, imports in graph.items():
        for imported in imports:
            reverse.setdefault(imported, set()).add(name)
    for name in {*graph, *(imported for imports in graph.values() for imported in imports)}:
        while "." in name:
            parent = name.rsplit(".", 1)[0]
            reverse.setdefault(parent, set()).add(name)
            name = parent
    seen = {target}
    stack = [target]
    while stack:
        for importer in reverse.get(stack.pop(), ()):
            if importer not in seen:
                seen.add(importer)
                stack.append(importer)
    return seen


def backend_graph() -> dict[str, set[str]]:
    """Map backend modules and pytest fixtures to their tracked dependencies."""
    graph: dict[str, set[str]] = {}
    test_trees: dict[str, tuple[Path, ast.Module]] = {}
    for root in TRACKED_ROOTS + ("tests",):
        for path in (BACKEND / root).rglob("*.py"):
            name = module_name(path)
            if name is not None:
                tree = ast.parse(path.read_text(), filename=str(path))
                graph[name] = imported_modules(path, tree)
                if root == "tests":
                    test_trees[name] = (path, tree)
    add_fixture_dependencies(graph, test_trees)
    return graph


def add_fixture_dependencies(
    graph: dict[str, set[str]], test_trees: dict[str, tuple[Path, ast.Module]]
) -> None:
    """Connect fixture consumers while preserving lazy imports inside conftest fixtures."""
    consumers: dict[str, dict[str, ast.AST]] = {}
    fixtures: dict[str, dict[str, str]] = {}
    autouse: dict[str, set[str]] = {}
    for module, (path, tree) in test_trees.items():
        scoped = path.name == "conftest.py"
        definitions = [
            node for node in (tree.body if scoped else ast.walk(tree))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        consumers[module] = (
            {f"{module}:{node.name}": node for node in definitions} if scoped else {module: tree}
        )
        fixtures[module], autouse[module] = {}, set()
        for function in definitions:
            symbol = f"{module}:{function.name}" if scoped else module
            if scoped:
                graph[symbol] = imported_modules(path, function) | {
                    f"{module}:{node.id}" for node in ast.walk(function)
                    if isinstance(node, ast.Name) and f"{module}:{node.id}" in consumers[module]
                }
            for decorator in function.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if getattr(target, "attr", getattr(target, "id", "")) != "fixture":
                    continue
                keywords = {
                    keyword.arg: keyword.value.value
                    for keyword in getattr(decorator, "keywords", [])
                    if isinstance(keyword.value, ast.Constant)
                }
                fixtures[module][keywords.get("name", function.name)] = symbol
                uncertain = any(
                    keyword.arg in {"name", "autouse"} and not isinstance(keyword.value, ast.Constant)
                    for keyword in getattr(decorator, "keywords", [])
                )
                if keywords.get("autouse") or uncertain:
                    autouse[module].add(symbol)
        if scoped:
            top_level = ast.Module(body=[
                node for node in tree.body
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ], type_ignores=[])
            graph[f"{module}:<module>"] = imported_modules(path, top_level) | {
                f"{module}:{node.id}" for node in ast.walk(top_level)
                if isinstance(node, ast.Name) and f"{module}:{node.id}" in consumers[module]
            }

    conftests = [name for name in consumers if name.split(".")[-1] == "conftest"]
    plugins: set[str] = set()
    for owner in conftests:
        for node in test_trees[owner][1].body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "pytest_plugins" for target in node.targets
            ):
                plugins.update(
                    item.value for item in ast.walk(node.value)
                    if isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value in fixtures
                )
    overrides: dict[str, set[str]] = {}
    # A fixture of the same name in an unrelated test module is invisible.
    for owner in [*conftests, *plugins]:
        for name, symbol in fixtures[owner].items():
            overrides.setdefault(name, set()).add(symbol)
    for module, definitions in consumers.items():
        parents = [
            name for name in conftests if module.startswith(name.rsplit(".", 1)[0] + ".")
        ]
        visible: dict[str, set[str]] = {}
        for owner in [*parents, *plugins, module]:
            for name, symbol in fixtures[owner].items():
                visible.setdefault(name, set()).add(symbol)
        if module not in conftests:
            for owner in parents:
                graph[module].add(f"{owner}:<module>")
            for owner in [*parents, *plugins, module]:
                graph[module].update(autouse[owner])
        for symbol, consumer in definitions.items():
            arguments = ast.walk(
                consumer.args if isinstance(consumer, (ast.FunctionDef, ast.AsyncFunctionDef)) else consumer
            )
            requested = {node.arg for node in arguments if isinstance(node, ast.arg)}
            # Pytest resolves a shared fixture's arguments in the consuming test's scope.
            available = overrides if fixtures[module] else visible
            for node in ast.walk(consumer):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in {
                    "usefixtures", "getfixturevalue"
                }:
                    requested.update(
                        arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    )
                    if any(not isinstance(arg, ast.Constant) for arg in node.args):
                        requested.update(available)
            graph[symbol].update(
                target for fixture in requested for target in available.get(fixture, ())
            )
