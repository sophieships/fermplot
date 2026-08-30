#!/usr/bin/env python3
"""Run only the tests a diff can affect; fail open to the owning lane otherwise.

The inner loop behind ``make test-changed [BASE_REF=origin/main]``. It never
replaces ``make ci``: selection is a speed-up for edit/test cycles, and any
input it cannot classify runs the complete owning lane instead of guessing.

Backend: a static import graph. Every ``backend/tests/test_*.py`` is mapped to
the ``app.*``/``scripts.*`` modules it imports, transitively, by parsing
``import``/``from ... import`` statements. A changed ``backend/app/**.py`` or
``backend/scripts/**.py`` selects every test file whose closure contains it; a
changed test file selects itself. Anything else under ``backend/`` (conftest,
fixtures, sample data, migrations, pyproject, the lock file) selects the whole
backend lane. Selected files run in unit mode, and again in guarded
integration mode when any of them carries the integration marker.

Frontend: the same idea over ``frontend/src``: every ``*.test.ts(x)`` file is
mapped to the modules it imports through relative and ``@/`` paths,
transitively, and a changed source file selects every test whose closure
contains it. (Vitest's own ``related`` mode was tried first and did not follow
even a direct relative import here.) A change to the Vitest/TypeScript/package
configuration or the shared test setup runs every frontend test.

Changes outside those trees fall back to ``scripts/ci_changed.py``'s lane
classification and run the lanes it names through ``scripts/ci_gate.py``.

Uncommitted and untracked changes count: the inner loop is for work in
progress, unlike ``ci-changed`` which classifies commits.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
FRONTEND = REPO_ROOT / "frontend"
TRACKED_ROOTS = ("app", "scripts")
FRONTEND_GLOBAL_INPUTS = (
    "frontend/vitest.config.ts",
    "frontend/package.json",
    "frontend/bun.lock",
    "frontend/tsconfig.json",
    "frontend/src/features/runs/__tests__/setup.ts",
)


# -- git ----------------------------------------------------------------------


def changed_paths(base_ref: str) -> list[str] | None:
    """Return repo-relative paths that differ from ``base_ref`` including the worktree."""
    try:
        base = subprocess.run(
            ["git", "merge-base", base_ref, "HEAD"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        committed = subprocess.run(
            ["git", "-c", "core.quotepath=off", "diff", "--name-only", base],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        untracked = subprocess.run(
            ["git", "-c", "core.quotepath=off", "ls-files", "--others", "--exclude-standard"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
    except subprocess.CalledProcessError:
        return None
    return sorted({path for path in committed + untracked if path})


# -- backend import graph ----------------------------------------------------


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


def imported_modules(path: Path) -> set[str]:
    """Return the tracked modules a Python file imports (statically)."""
    try:
        tree = ast.parse(path.read_text(), filename=str(path))
    except (SyntaxError, OSError):
        return set()
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            # `from app.db import bulk` names a submodule, not an attribute; keep both.
            for alias in node.names:
                found.add(f"{node.module}.{alias.name}")
    return {name for name in found if name.split(".")[0] in TRACKED_ROOTS}


def backend_graph() -> dict[str, set[str]]:
    """Map every tracked backend module to the tracked modules it imports."""
    graph: dict[str, set[str]] = {}
    for root in TRACKED_ROOTS + ("tests",):
        for path in (BACKEND / root).rglob("*.py"):
            name = module_name(path)
            if name is not None:
                graph[name] = imported_modules(path)
    return graph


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
    for raw in paths:
        path = REPO_ROOT / raw
        name = module_name(path)
        if name is None:
            return [], True
        if name.startswith("tests."):
            if Path(raw).name.startswith("test_") and raw.endswith(".py"):
                selected.add(raw)
                continue
            return [], True  # conftest, fixtures, factories: owned by every test
        for test_name, imports in graph.items():
            if not test_name.startswith("tests.") or not test_name.split(".")[-1].startswith("test_"):
                continue
            if name in closure(graph, test_name) - {test_name}:
                selected.add(f"backend/{test_name.replace('.', '/')}.py")
    return sorted(selected), False


def has_integration_marker(paths: list[str]) -> bool:
    return any("pytest.mark.integration" in (REPO_ROOT / path).read_text() for path in paths)


# -- frontend import graph ---------------------------------------------------

_IMPORT_RE = re.compile(
    r"""(?:^|\n)\s*(?:import|export)[^'"]*?from\s*['"]([^'"]+)['"]|"""
    r"""(?:import|vi\.mock|vi\.doMock|require)\(\s*['"]([^'"]+)['"]""",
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
            specifier = match.group(1) or match.group(2)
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
    for raw in paths:
        if raw in FRONTEND_GLOBAL_INPUTS or not raw.startswith("frontend/src/"):
            return [], True
        if is_frontend_test(raw):
            selected.add(raw)
            continue
        if not raw.endswith((".ts", ".tsx", ".js", ".jsx")):
            # Styles, JSON fixtures, images: nothing here maps them to tests.
            return [], True
        for test_path in graph:
            if is_frontend_test(test_path) and raw in closure(graph, test_path) - {test_path}:
                selected.add(test_path)
    return sorted(selected), False


# -- orchestration -----------------------------------------------------------


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> int:
    print("+ " + " ".join(command), file=sys.stderr, flush=True)
    return subprocess.run(command, cwd=cwd, env=env).returncode


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--dry-run", action="store_true", help="print the plan only")
    parser.add_argument("--paths-from-stdin", action="store_true")
    args = parser.parse_args(argv)

    if args.paths_from_stdin:
        paths: list[str] | None = [line.strip() for line in sys.stdin if line.strip()]
    else:
        paths = changed_paths(args.base_ref)
    if paths is None:
        print("test-changed: diff unresolvable; running the full gate.", file=sys.stderr)
        return run([sys.executable, "scripts/ci_gate.py", "ci"], cwd=REPO_ROOT)
    if not paths:
        print("test-changed: nothing changed.", file=sys.stderr)
        return 0

    backend_paths = [p for p in paths if p.startswith("backend/")]
    frontend_paths = [p for p in paths if p.startswith("frontend/")]
    other_paths = [p for p in paths if not p.startswith(("backend/", "frontend/"))]

    plan: list[tuple[str, list[str], Path, dict[str, str] | None]] = []

    if backend_paths:
        graph = backend_graph()
        tests, fail_open = select_backend_tests(backend_paths, graph)
        if fail_open:
            plan.append(("backend lane (unclassifiable backend change)", ["make", "ci-backend-unit", "ci-integration"], REPO_ROOT, None))
        elif tests:
            relative = [t.removeprefix("backend/") for t in tests]
            unit_env = {k: v for k, v in os.environ.items() if k not in {"TEST_DATABASE_URL", "TEST_MIGRATION_DATABASE_URL"}}
            unit_env["UV_NO_SYNC"] = "1"
            plan.append((f"backend unit ({len(tests)} files)", ["uv", "run", "pytest", "-q", "-m", "not integration", *relative], BACKEND, unit_env))
            if has_integration_marker(tests):
                plan.append((f"backend integration ({len(tests)} files)", ["make", "ci-integration", f"INTEGRATION_PYTEST_ARGS=-n 4 --dist=worksteal {' '.join(relative)}"], REPO_ROOT, None))

    if frontend_paths:
        tests, fail_open = select_frontend_tests(frontend_paths, frontend_graph())
        if fail_open:
            plan.append(("frontend lane (unclassifiable frontend change)", ["make", "ci-frontend-test"], REPO_ROOT, None))
        elif tests:
            relative = [t.removeprefix("frontend/") for t in tests]
            plan.append((f"frontend ({len(tests)} files)", ["bun", "run", "vitest", "run", *relative], FRONTEND, None))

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
            plan.append((f"owning lanes for {len(other_paths)} other path(s)", [sys.executable, "scripts/ci_gate.py", "--quiet", *targets], REPO_ROOT, None))

    if not plan:
        print("test-changed: no lane owns this diff (documentation-only).", file=sys.stderr)
        return 0
    for label, command, cwd, _ in plan:
        print(f"test-changed: {label}: {' '.join(command)}", file=sys.stderr)
    if args.dry_run:
        return 0
    for _, command, cwd, env in plan:
        code = run(command, cwd=cwd, env=env)
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
