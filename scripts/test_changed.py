#!/usr/bin/env python3
"""Run only the tests a diff can affect; fail open to the owning lane otherwise.

Backend tests are selected through a static import graph over ``app.*``/``scripts.*``;
frontend tests through relative and ``@/`` imports under ``frontend/src``. Anything the
graphs cannot classify runs the whole owning lane. Uncommitted changes count.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_changed import (  # noqa: E402
    BACKEND_SCRIPTS,
    DEPENDENCY_FILES,
    classify_paths,
    github_paths,
    sensitive_reasons,
    worktree_changed_files,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
FRONTEND = REPO_ROOT / "frontend"
TRACKED_ROOTS = ("app", "scripts")
SYNTH_TESTS = "backend/tests/test_synth_"
SYNTH_INPUTS = ("backend/scripts/synth_data/", SYNTH_TESTS)
# Selections are either narrow (under 30 backend files) or reach app.main (80+); the
# gate must stay near two minutes, so a wider one is left to main.
BACKEND_SELECTION_CAP = 30
FRONTEND_SELECTION_CAP = 25
FRONTEND_GLOBAL_INPUTS = (
    "frontend/vitest.config.ts",
    "frontend/package.json",
    "frontend/bun.lock",
    "frontend/tsconfig.json",
    "frontend/src/features/runs/__tests__/setup.ts",
)


def module_name(path: Path) -> str | None:
    """Return the dotted module name for a backend source path, or None."""
    try:
        relative = path.resolve().relative_to(BACKEND.resolve())
    except ValueError:
        return None
    if relative.suffix != ".py" or relative.parts[0] not in TRACKED_ROOTS + ("tests",):
        return None
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imported_modules(path: Path, tree: ast.AST) -> set[str]:
    """Return the tracked modules a Python syntax tree imports."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            imported = node.module or ""
            if node.level:
                package = module_name(path)
                if path.name != "__init__.py":
                    package = package.rsplit(".", 1)[0]
                imported = importlib.util.resolve_name("." * node.level + imported, package)
            found.add(imported)
            # A from-import may name a submodule or a package attribute; retain both edges.
            for alias in node.names:
                found.add(f"{imported}.{alias.name}")
    return {name for name in found if name.split(".")[0] in TRACKED_ROOTS + ("tests",)}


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
    overrides: dict[str, set[str]] = {}
    for definitions in fixtures.values():
        for name, symbol in definitions.items():
            overrides.setdefault(name, set()).add(symbol)
    for module, definitions in consumers.items():
        parents = [
            name for name in conftests if module.startswith(name.rsplit(".", 1)[0] + ".")
        ]
        visible: dict[str, set[str]] = {}
        for owner in [*parents, module]:
            for name, symbol in fixtures[owner].items():
                visible.setdefault(name, set()).add(symbol)
        if module not in conftests:
            for owner in parents:
                graph[module].add(f"{owner}:<module>")
                graph[module].update(autouse[owner])
            graph[module].update(autouse[module])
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


def closure(graph: dict[str, set[str]], start: str) -> set[str]:
    """Return every module reachable from ``start`` through the import graph."""
    seen: set[str] = set()
    stack = [start]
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
            stack.extend(graph.get(candidate, ()))
    return seen


def select_backend_tests(paths: list[str], graph: dict[str, set[str]]) -> tuple[list[str], bool]:
    """Return (test files, fail_open) for a list of changed backend paths."""
    selected: set[str] = set()
    closures = {
        name: closure(graph, name) - {name} for name in graph
        if ":" not in name and name.startswith("tests.") and name.split(".")[-1].startswith("test_")
    }
    for raw in paths:
        path = REPO_ROOT / raw
        name = module_name(path)
        if name is None:
            return [], True
        if name.startswith("tests."):
            if Path(raw).name.startswith("test_") and raw.endswith(".py"):
                if name not in graph:
                    return [], True
                selected.add(raw)
                continue
            # pytest hands a conftest's fixtures to tests that never import it.
            shared = {name for name in graph if name.split(".")[-1] == "conftest"}
            if name in shared or any(name in closure(graph, conftest) for conftest in shared):
                return [], True
        affected = {
            f"backend/{test_name.replace('.', '/')}.py"
            for test_name, imports in closures.items() if name in imports
        }
        if not affected:
            return [], True
        selected.update(affected)
    if not any(raw.startswith(SYNTH_INPUTS) for raw in paths):
        selected = {test for test in selected if not test.startswith(SYNTH_TESTS)}
    return sorted(selected), False


def has_integration_marker(paths: list[str]) -> bool:
    return any("pytest.mark.integration" in (REPO_ROOT / path).read_text() for path in paths)


_IMPORT_RE = re.compile(
    r"""(?:^|\n)\s*(?:import|export)[^'"]*?from\s*['"]([^'"]+)['"]|"""
    r"""(?:import|vi\.mock|vi\.doMock|require)\(\s*['"]([^'"]+)['"]|"""
    r"""(?:^|\n)\s*import\s*['"]([^'"]+)['"]""",
)
_TS_SUFFIXES = (".ts", ".tsx", "/index.ts", "/index.tsx", ".js", ".jsx")


def resolve_frontend_import(source: Path, specifier: str) -> Path | None:
    """Resolve a relative or ``@/`` import to a file under ``frontend/src``."""
    if specifier.startswith("@/"):
        base = FRONTEND / "src" / specifier[2:]
    elif specifier.startswith("."):
        base = (source.parent / specifier).resolve()
    else:
        return None
    for candidate in (base, *(Path(str(base) + suffix) for suffix in _TS_SUFFIXES)):
        if candidate.is_file():
            return candidate
    return None


def frontend_graph() -> dict[str, set[str]]:
    """Map every ``frontend/src`` module (repo-relative) to the src modules it imports."""
    graph: dict[str, set[str]] = {}
    for path in (FRONTEND / "src").rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx"} or not path.is_file():
            continue
        try:
            text = path.read_text()
        except OSError:
            continue
        edges: set[str] = set()
        for match in _IMPORT_RE.finditer(text):
            specifier = next(group for group in match.groups() if group is not None)
            target = resolve_frontend_import(path, specifier)
            if target is not None:
                edges.add(str(target.relative_to(REPO_ROOT)))
        graph[str(path.relative_to(REPO_ROOT))] = edges
    return graph


def is_frontend_test(path: str) -> bool:
    return path.endswith((".test.ts", ".test.tsx"))


def select_frontend_tests(paths: list[str], graph: dict[str, set[str]]) -> tuple[list[str], bool]:
    """Return (test files, fail_open) for a list of changed frontend paths."""
    selected: set[str] = set()
    closures = {
        test: closure(graph, test) - {test} for test in graph if is_frontend_test(test)
    }
    for raw in paths:
        if raw in FRONTEND_GLOBAL_INPUTS or not raw.startswith("frontend/src/"):
            return [], True
        if is_frontend_test(raw):
            if raw not in graph:
                return [], True
            selected.add(raw)
            continue
        if not raw.endswith((".ts", ".tsx", ".js", ".jsx")):
            # Styles, JSON fixtures, images: nothing here maps them to tests.
            return [], True
        affected = {
            test_path for test_path, imports in closures.items() if raw in imports
        }
        if not affected:
            return [], True
        selected.update(affected)
    return sorted(selected), False


def script_tests(paths: list[str]) -> list[str]:
    """Return the backend tests that load a changed root ``scripts/`` file by name."""
    names = [Path(path).name for path in paths if path.startswith("scripts/")]
    if not names:
        return []
    return sorted(
        str(test.relative_to(REPO_ROOT))
        for test in (BACKEND / "tests").glob("test_*.py")
        if any(name in test.read_text() for name in names)
    )


CORE_MARK = "pytest.mark.core"


def core_backend_tests() -> list[str]:
    """Return the test files that carry the ``core`` marker."""
    return sorted(
        str(path.relative_to(REPO_ROOT))
        for path in (BACKEND / "tests").rglob("test_*.py")
        if CORE_MARK in path.read_text()
    )


def gate_plan(
    paths: list[str],
    backend: dict[str, set[str]],
    frontend: dict[str, set[str]],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Return (lanes, selected backend tests, frontend tests, notes) for the bounded gate."""
    lanes = ["ci-compose", "ci-backend-docstyle", "ci-backend-docs-validate"]
    notes: list[str] = []
    if any(path.startswith(DEPENDENCY_FILES) for path in paths):
        lanes.append("ci-security")
    backend_paths = [p for p in paths if p.startswith("backend/")]
    selected, fail_open = select_backend_tests(backend_paths, backend) if backend_paths else ([], False)
    selected = sorted({*selected, *script_tests(paths)})
    if fail_open:
        notes.append("backend change the import graph cannot classify: core only")
        selected = []
    elif len(selected) > BACKEND_SELECTION_CAP:
        notes.append(f"{len(selected)} backend test files exceed the cap of {BACKEND_SELECTION_CAP}: core only")
        selected = []
    lanes += ["test-unit", "test-integration"]
    frontend_tests: list[str] = []
    frontend_paths = [p for p in paths if p.startswith("frontend/")]
    if frontend_paths:
        lanes.append("ci-frontend-static")
        frontend_tests, fail_open = select_frontend_tests(frontend_paths, frontend)
        if fail_open:
            notes.append("frontend change the import graph cannot classify: static checks only")
            frontend_tests = []
        elif len(frontend_tests) > FRONTEND_SELECTION_CAP:
            notes.append(
                f"{len(frontend_tests)} frontend test files exceed the cap of {FRONTEND_SELECTION_CAP}: "
                "static checks only"
            )
            frontend_tests = []
        if frontend_tests:
            lanes.append("test-frontend")
    unknown = classify_paths([p for p in paths if not p.startswith(("backend/", "frontend/"))])[1]
    if unknown:
        notes.append("unclassified paths: " + ", ".join(unknown))
    return lanes, selected, frontend_tests, notes


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> int:
    print("+ " + " ".join(command), file=sys.stderr, flush=True)
    # The parent make exports one invocation ID; each lane's make must mint its own.
    env = {k: v for k, v in (env or os.environ).items() if k != "SCIENTIFIC_REGRESSION_INVOCATION"}
    return subprocess.run(command, cwd=cwd, env=env).returncode


def gate(paths: list[str], dry_run: bool) -> int:
    """Run the pull-request gate: full lanes for a sensitive diff, else the bounded gate."""
    reasons = sensitive_reasons(paths)
    if reasons:
        targets = classify_paths(paths)[0].make_targets().split()
        print("ci-pr: full lanes, " + "; ".join(reasons) + ": " + " ".join(targets), file=sys.stderr)
        if not targets:
            return 0
        command = [sys.executable, "scripts/ci_gate.py", *targets]
        return 0 if dry_run else run(command, cwd=REPO_ROOT)

    core = core_backend_tests()
    if not core:
        print("ci-pr: no test carries the core marker; refusing an empty core set.", file=sys.stderr)
        return 1
    backend = backend_graph() if any(p.startswith("backend/") for p in paths) else {}
    frontend = frontend_graph() if any(p.startswith("frontend/") for p in paths) else {}
    lanes, selected, frontend_tests, notes = gate_plan(paths, backend, frontend)
    env = dict(os.environ)
    env["TEST_PATHS"] = " ".join(t.removeprefix("backend/") for t in sorted({*core, *selected}))
    if frontend_tests:
        env["FRONTEND_TEST_PATHS"] = " ".join(
            shlex.quote(t.removeprefix("frontend/")) for t in frontend_tests
        )
    for note in notes:
        print(f"ci-pr: {note}; main validates the rest", file=sys.stderr)
    print(
        f"ci-pr: bounded gate, {len(core)} core + {len(selected)} selected backend files, "
        f"{len(frontend_tests)} frontend files: " + " ".join(lanes),
        file=sys.stderr,
    )
    if dry_run:
        return 0
    return run([sys.executable, "scripts/ci_gate.py", *lanes], cwd=REPO_ROOT, env=env)


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--dry-run", action="store_true", help="print the plan only")
    parser.add_argument("--paths-from-stdin", action="store_true")
    parser.add_argument("--github", action="store_true", help="diff from the Actions event")
    parser.add_argument("--gate", action="store_true", help="run the pull-request gate")
    parser.add_argument("--mode", action="store_true", help="print mode=fast or mode=full")
    args = parser.parse_args(argv)

    if args.mode and args.github and os.environ.get("EVENT_NAME") != "pull_request":
        print("full lanes: only a pull request may take the fast gate", file=sys.stderr)
        print("mode=full")
        return 0
    if args.paths_from_stdin:
        paths: list[str] | None = [line.strip() for line in sys.stdin if line.strip()]
    elif args.github:
        paths = github_paths()
    else:
        paths = worktree_changed_files(args.base_ref, REPO_ROOT)
    if args.mode:
        reasons = ["diff unresolvable"] if paths is None else sensitive_reasons(paths)
        for reason in reasons:
            print(f"full lanes: {reason}", file=sys.stderr)
        print("mode=full" if reasons else "mode=fast")
        return 0
    if paths is None:
        print("test-changed: diff unresolvable; running the full gate.", file=sys.stderr)
        return run([sys.executable, "scripts/ci_gate.py", "ci"], cwd=REPO_ROOT)
    if args.gate:
        return gate(paths, args.dry_run)
    if not paths:
        print("test-changed: nothing changed.", file=sys.stderr)
        return 0

    backend_paths = [p for p in paths if p.startswith("backend/")]
    frontend_paths = [p for p in paths if p.startswith("frontend/")]
    other_paths = [p for p in paths if not p.startswith(("backend/", "frontend/"))]
    # A root script's own tests stand in for the lane that runs them on main.
    tested_scripts = [p for p in other_paths if p.startswith(BACKEND_SCRIPTS)]
    other_paths = [p for p in other_paths if p not in tested_scripts]

    plan: list[tuple[str, list[str], Path]] = []
    if tested_scripts:
        tests = [t.removeprefix("backend/") for t in script_tests(tested_scripts)]
        plan.append((f"script tests ({len(tests)} files)", ["make", "test-unit", f"TEST_PATHS={' '.join(tests)}"], REPO_ROOT))

    if backend_paths:
        graph = backend_graph()
        tests, fail_open = select_backend_tests(backend_paths, graph)
        if fail_open:
            plan.append(("backend lane (unclassifiable backend change)", ["make", "ci-backend-unit", "ci-integration"], REPO_ROOT))
        elif tests:
            relative = [t.removeprefix("backend/") for t in tests]
            plan.append((f"backend unit ({len(tests)} files)", ["make", "test-unit", f"TEST_PATHS={' '.join(relative)}"], REPO_ROOT))
            if has_integration_marker(tests):
                plan.append((f"backend integration ({len(tests)} files)", ["make", "test-integration", f"TEST_PATHS={' '.join(relative)}"], REPO_ROOT))

    if frontend_paths:
        tests, fail_open = select_frontend_tests(frontend_paths, frontend_graph())
        if fail_open:
            plan.append(("frontend lane (unclassifiable frontend change)", ["make", "ci-frontend-test"], REPO_ROOT))
        elif tests:
            relative = [t.removeprefix("frontend/") for t in tests]
            paths_arg = " ".join(shlex.quote(path) for path in relative)
            plan.append((f"frontend ({len(tests)} files)", ["make", "test-frontend", f"FRONTEND_TEST_PATHS={paths_arg}"], REPO_ROOT))

    if other_paths:
        classify = subprocess.run(
            [sys.executable, "scripts/ci_changed.py", "--paths-from-stdin", "--format", "targets"],
            cwd=REPO_ROOT,
            input="\n".join(other_paths) + "\n",
            capture_output=True,
            text=True,
        )
        targets = classify.stdout.split()
        if targets:
            plan.append((f"owning lanes for {len(other_paths)} other path(s)", [sys.executable, "scripts/ci_gate.py", "--quiet", *targets], REPO_ROOT))

    if not plan:
        print("test-changed: no lane owns this diff (documentation-only).", file=sys.stderr)
        return 0
    for label, command, cwd in plan:
        print(f"test-changed: {label}: {' '.join(command)}", file=sys.stderr)
    if args.dry_run:
        return 0
    for _, command, cwd in plan:
        code = run(command, cwd=cwd)
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
