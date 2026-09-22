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
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_changed import (  # noqa: E402
    classify_paths,
    github_paths,
    sensitive_reasons,
    worktree_changed_files,
)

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
            # pytest hands a conftest's fixtures to tests that never import it.
            shared = {name for name in graph if name.split(".")[-1] == "conftest"}
            if name in shared or any(name in closure(graph, conftest) for conftest in shared):
                return [], True
        affected: set[str] = set()
        for test_name, imports in graph.items():
            if not test_name.startswith("tests.") or not test_name.split(".")[-1].startswith("test_"):
                continue
            if name in closure(graph, test_name) - {test_name}:
                affected.add(f"backend/{test_name.replace('.', '/')}.py")
        if not affected:
            return [], True
        selected.update(affected)
    return sorted(selected), False


def has_integration_marker(paths: list[str]) -> bool:
    return any("pytest.mark.integration" in (REPO_ROOT / path).read_text() for path in paths)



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




CORE_MARK = "pytest.mark.core"


def core_backend_tests() -> list[str]:
    """Return the test files that carry the ``core`` marker."""
    return sorted(
        str(path.relative_to(REPO_ROOT))
        for path in (BACKEND / "tests").rglob("test_*.py")
        if CORE_MARK in path.read_text()
    )


def full_lane_reasons(paths: list[str]) -> list[str]:
    """Return why a pull request must run its full lanes, or an empty list for the fast gate."""
    reasons = sensitive_reasons(paths)
    backend_paths = [p for p in paths if p.startswith("backend/")]
    if backend_paths and select_backend_tests(backend_paths, backend_graph())[1]:
        reasons.append("unclassifiable backend change")
    other = [p for p in paths if not p.startswith(("backend/", "frontend/"))]
    if classify_paths(other)[1]:
        reasons.append("unclassified path")
    return reasons


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> int:
    print("+ " + " ".join(command), file=sys.stderr, flush=True)
    # The parent make exports one invocation ID; each lane's make must mint its own.
    env = {k: v for k, v in (env or os.environ).items() if k != "SCIENTIFIC_REGRESSION_INVOCATION"}
    return subprocess.run(command, cwd=cwd, env=env).returncode


def gate(paths: list[str], dry_run: bool) -> int:
    """Run the pull-request gate: full lanes for a sensitive diff, else the fast gate."""
    reasons = full_lane_reasons(paths)
    if reasons:
        lanes, _ = classify_paths(paths)
        print("ci-pr: full lanes, " + "; ".join(reasons), file=sys.stderr)
        command = [sys.executable, "scripts/ci_gate.py", *lanes.make_targets().split()]
        return 0 if dry_run else run(command, cwd=REPO_ROOT)

    backend_paths = [p for p in paths if p.startswith("backend/")]
    frontend_paths = [p for p in paths if p.startswith("frontend/")]
    lanes = ["ci-compose"]
    env = dict(os.environ)
    core = core_backend_tests()
    if not core:
        print("ci-pr: no test carries the core marker; refusing an empty core set.", file=sys.stderr)
        return 1
    selected = select_backend_tests(backend_paths, backend_graph())[0] if backend_paths else []
    backend_tests = sorted({*core, *selected})
    env["TEST_PATHS"] = " ".join(t.removeprefix("backend/") for t in backend_tests)
    lanes += ["ci-backend-docstyle", "ci-backend-docs-validate", "test-unit", "test-integration"]
    if frontend_paths:
        lanes.append("ci-frontend-static")
        tests, fail_open = select_frontend_tests(frontend_paths, frontend_graph())
        if fail_open:
            lanes.append("ci-frontend-test")
        elif tests:
            env["FRONTEND_TEST_PATHS"] = " ".join(
                shlex.quote(t.removeprefix("frontend/")) for t in tests
            )
            lanes.append("test-frontend")
    print(
        f"ci-pr: fast gate, {len(core)} core + {len(selected)} selected backend files: "
        + " ".join(lanes),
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

    if args.paths_from_stdin:
        paths: list[str] | None = [line.strip() for line in sys.stdin if line.strip()]
    elif args.github:
        paths = github_paths()
    else:
        paths = worktree_changed_files(args.base_ref, REPO_ROOT)
    if args.mode:
        reasons = ["diff unresolvable"] if paths is None else full_lane_reasons(paths)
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

    plan: list[tuple[str, list[str], Path, dict[str, str] | None]] = []
    empty_unit_ok: list[str] | None = None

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
                empty_unit_ok = plan[-1][1]
                plan.append((f"backend integration ({len(tests)} files)", ["make", "test-integration", f"TEST_PATHS={' '.join(relative)}"], REPO_ROOT, None))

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
        # pytest exits 5 when the selected files hold only integration cases.
        if code == 5 and command is empty_unit_ok:
            continue
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
