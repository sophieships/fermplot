#!/usr/bin/env python3
"""Select tests from the diff and import graphs. The PR gate expands sensitive changes."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backend_import_graph import backend_graph, closure, dependents, module_name  # noqa: E402
from ci_changed import (  # noqa: E402
    CONFIG_TESTS,
    DEPENDENCY_FILES,
    FRONTEND_SOURCE_SUFFIXES,
    GATE_DEFINITION,
    GOLDEN_OPENAPI,
    PROPOSER_INPUTS,
    SCIENTIFIC_SPECIFICATIONS,
    classify_paths,
    github_paths,
    is_action_manifest,
    is_inert,
    sensitive_reasons,
    worktree_changed_files,
)
from test_sets import (  # noqa: E402
    analysis_scoring_tests,
    conformance_tests,
    core_backend_tests,
    fixture_reader_tests,
    reference_backend_tests,
    script_tests,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND = REPO_ROOT / "frontend"
SYNTH_TESTS = "backend/tests/test_synth_"
SYNTH_INPUTS = ("backend/scripts/synth_data/", SYNTH_TESTS)
BACKEND_SELECTION_CAP = 30
FRONTEND_SELECTION_CAP = 25
PR_CHECKS = (
    "ci-compose",
    "ci-conflict-markers",
    "ci-doc-style",
    "lint-session-commits",
    "lint-fake-db-doubles",
    "lint-http-exceptions",
    "lint-string-refusals",
    "lint-review-rules",
    "ci-scientific-versions",
    "ci-backend-docstyle",
)
OPENAPI_GATE_TESTS = (
    "backend/tests/test_changed_test_file_selection.py",
    "backend/tests/test_check_changed_api.py",
    "backend/tests/test_conformance_selection.py",
    "backend/tests/test_scientific_selection.py",
    "backend/tests/test_test_changed.py",
)
GATE_TEST_FILES = (
    *OPENAPI_GATE_TESTS,
    "backend/tests/test_ci_changed.py",
    "backend/tests/test_ci_gate.py",
    "backend/tests/test_core_selection.py",
    "backend/tests/test_github_action_pins.py",
    "backend/tests/test_golden_fixture_selection.py",
    "backend/tests/test_script_test_selection.py",
)
GOLDEN = "docs/contracts/fixtures/golden/"
FRONTEND_SETUP = "frontend/src/features/runs/__tests__/setup.ts"


def select_backend_tests(paths: list[str], graph: dict[str, set[str]]) -> tuple[list[str], bool]:
    """Return (test files, fail_open) for a list of changed backend paths."""
    selected: set[str] = set()
    fail_open = False
    include_synth = any(raw.startswith(SYNTH_INPUTS) for raw in paths)
    tests = {
        name for name in graph
        if ":" not in name and name.startswith("tests.") and name.split(".")[-1].startswith("test_")
    }
    for raw in paths:
        path = REPO_ROOT / raw
        name = module_name(path)
        if name is None:
            fail_open = True
            continue
        is_test = name.startswith("tests.") and Path(raw).name.startswith("test_")
        if is_test:
            if name not in graph:
                fail_open = True
                continue
            selected.add(raw)
        importers = dependents(graph, name)
        # pytest hands a conftest's fixtures to tests that never import it.
        if name.startswith("tests.") and any(
            importer.split(".")[-1] == "conftest" and importer in graph for importer in importers
        ):
            fail_open = True
            continue
        affected = {
            f"backend/{test_name.replace('.', '/')}.py" for test_name in tests & (importers - {name})
        }
        if not affected and not is_test:
            fail_open = True
            continue
        if not include_synth and raw not in PROPOSER_INPUTS:
            affected = {test for test in affected if not test.startswith(SYNTH_TESTS)}
        selected.update(affected)
    return sorted(selected), fail_open


_IMPORT_RE = re.compile(
    r"""(?:^|\n)\s*(?:import|export)[^'"]*?from\s*['"]([^'"]+)['"]|"""
    r"""(?:vi\.mock|vi\.doMock|require)\(\s*['"]([^'"]+)['"]|"""
    r"""import\(\s*['"]([^'"]+)['"]|"""
    r"""(?:^|\n)\s*import\s*['"]([^'"]+)['"]""",
)
ROUTER = FRONTEND / "src" / "router.tsx"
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
        if path.suffix not in FRONTEND_SOURCE_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text()
        except OSError:
            continue
        edges: set[str] = set()
        for match in _IMPORT_RE.finditer(text):
            # A page loads only when a router renders it. View tests import the app's router
            # for its location state and render no page, so its lazy pages are no edge of theirs.
            if path == ROUTER and match.group(3) is not None:
                continue
            specifier = next(group for group in match.groups() if group is not None)
            target = resolve_frontend_import(path, specifier)
            if target is not None:
                edges.add(str(target.relative_to(REPO_ROOT)))
        graph[str(path.relative_to(REPO_ROOT))] = edges
    return graph


def is_frontend_test(path: str) -> bool:
    return path.endswith((".test.ts", ".test.tsx"))


def changed_test_files(paths: list[str]) -> tuple[list[str], list[str]]:
    """Return the diff's (backend, frontend) test files that exist and pytest or vitest collects."""
    backend: list[str] = []
    frontend: list[str] = []
    for raw in paths:
        path = Path(raw)
        if not (REPO_ROOT / raw).is_file():
            continue
        if raw.startswith("backend/tests/") and path.suffix == ".py" and (
            path.name.startswith("test_") or path.stem.endswith("_test")
        ):
            backend.append(raw)
        elif (raw.startswith("frontend/src/") and is_frontend_test(raw)) or (
            path.parent == Path("frontend/eslint-rules") and raw.endswith(".test.mjs")
        ):
            frontend.append(raw)
    return sorted(backend), sorted(frontend)


def select_frontend_tests(paths: list[str], graph: dict[str, set[str]]) -> tuple[list[str], bool]:
    """Return (test files, fail_open) for a list of changed frontend paths."""
    selected: set[str] = set()
    tests = {test for test in graph if is_frontend_test(test)}
    for raw in paths:
        if raw == FRONTEND_SETUP or not raw.startswith("frontend/src/"):
            return [], True
        if is_frontend_test(raw):
            if raw not in graph:
                return [], True
            selected.add(raw)
            continue
        if not raw.endswith((".ts", ".tsx", ".js", ".jsx")):
            # Styles, JSON fixtures, images: nothing here maps them to tests.
            return [], True
        affected = tests & (dependents(graph, raw) - {raw})
        if not affected:
            return [], True
        selected.update(affected)
    return sorted(selected), False


def golden_reader_tests(paths: list[str], graph: dict[str, set[str]]) -> list[str]:
    """Return the frontend tests whose import closure names a changed golden fixture."""
    names = [f"fixtures/golden/{p.removeprefix(GOLDEN)}" for p in paths if p.startswith(GOLDEN)]
    if not names:
        return []
    readers = {
        module for module in graph
        if any(name in (REPO_ROOT / module).read_text() for name in names)
    }
    return sorted(
        test for test in graph if is_frontend_test(test) and closure(graph, test) & readers
    )


def unmapped_contracts(paths: list[str]) -> list[str]:
    """Return the changed contract files that tests read and no other rule maps to them."""
    mapped = {GOLDEN_OPENAPI, SCIENTIFIC_SPECIFICATIONS}
    return [
        path for path in paths
        if path.startswith("docs/contracts/") and path not in mapped
        and classify_paths([path])[0].backend
    ]


def frontend_selection(
    paths: list[str], graph: dict[str, set[str]], contracts: list[str]
) -> tuple[list[str], str | None]:
    """Return focused Vitest files or the reason to run the full suite."""
    inputs = [
        p for p in paths
        if p.startswith("frontend/") and (p.endswith(FRONTEND_SOURCE_SUFFIXES) or not is_inert(p))
    ]
    tests, fail_open = select_frontend_tests(inputs, graph) if inputs else ([], False)
    if fail_open or any(
        path.startswith("docs/contracts/fixtures/") and not path.startswith(GOLDEN)
        for path in contracts
    ):
        return [], "frontend or fixture change the import graph cannot classify"
    tests = sorted({*tests, *golden_reader_tests(paths, graph)})
    if len(tests) > FRONTEND_SELECTION_CAP:
        return [], f"{len(tests)} frontend test files exceed the cap of {FRONTEND_SELECTION_CAP}"
    return tests, None


def frontend_graph_for(paths: list[str]) -> dict[str, set[str]]:
    return frontend_graph() if any(p.startswith(("frontend/", GOLDEN)) for p in paths) else {}


def gate_plan(
    paths: list[str],
    backend: dict[str, set[str]],
    frontend: dict[str, set[str]],
) -> tuple[list[str], list[str], list[str], list[str], bool]:
    """Return the lanes, selected backend tests, frontend tests, notes, and unit fallback flag."""
    lanes = list(PR_CHECKS)
    notes: list[str] = []
    if any(path.startswith(DEPENDENCY_FILES) for path in paths):
        lanes.append("ci-security")
    if GOLDEN_OPENAPI in paths:
        lanes.append("check-changed-api")
    changed_backend, changed_frontend = changed_test_files(paths)
    backend_paths = [p for p in paths if p.startswith("backend/")]
    selected, fail_open = select_backend_tests(backend_paths, backend) if backend_paths else ([], False)
    selected = sorted({*selected, *script_tests(paths)})
    contracts = unmapped_contracts(paths)
    fail_open = fail_open or bool(contracts)
    over_cap = len(selected) > BACKEND_SELECTION_CAP
    unit_fallback = fail_open or over_cap
    if unit_fallback:
        reasons = []
        if fail_open:
            reasons.append("backend or contract change the import graph cannot classify")
        if over_cap:
            reasons.append(f"{len(selected)} backend test files exceed the cap of {BACKEND_SELECTION_CAP}")
        notes.append(
            f"{', '.join(reasons)}: running the whole backend unit suite; integration stays bounded"
        )
        # An unclassified change can still accompany a bounded integration selection.
        if over_cap:
            selected.clear()
        # The unit fallback skips synth, and the separate synth job skips integration.
        inputs = {module_name(REPO_ROOT / path) for path in PROPOSER_INPUTS.intersection(paths)}
        selected.extend(
            f"backend/{name.replace('.', '/')}.py"
            for name, imports in backend.items()
            if name.startswith("tests.test_synth_") and ":" not in name and inputs & imports
        )
    # Over the cap or not, a scientific input change runs the reference suites and analysis
    # scoring it can move, and a route change runs the strict-xfail pins it can flip.
    conformance, note = conformance_tests(paths, backend)
    if note:
        notes.append(note)
    gate_tests = {CONFIG_TESTS[path] for path in paths if path in CONFIG_TESTS}
    if any(path.startswith(GATE_DEFINITION) for path in paths):
        gate_tests.update(GATE_TEST_FILES)
    if any(is_action_manifest(path) for path in paths):
        gate_tests.add("backend/tests/test_github_action_pins.py")
    if GOLDEN_OPENAPI in paths:
        gate_tests.update(OPENAPI_GATE_TESTS)
        gate_tests.add("backend/tests/contract_conformance/test_registry.py")
    selected = sorted({
        *selected,
        *fixture_reader_tests([*contracts, *backend_paths]),
        *reference_backend_tests(paths, backend),
        *analysis_scoring_tests(paths, backend),
        *conformance,
        *changed_backend,
        *gate_tests,
    })
    lanes += ["test-unit", "test-integration"]
    classified, unknown = classify_paths(paths)
    if paths and classified.frontend:
        lanes.append("ci-frontend-static")
    frontend_tests, fallback = frontend_selection(paths, frontend, contracts)
    if fallback:
        notes.append(f"{fallback}: running the whole frontend unit suite")
        lanes.append("ci-frontend-test")
    else:
        frontend_tests = sorted({*frontend_tests, *changed_frontend})
        if frontend_tests:
            lanes.append("test-frontend")
    if unknown:
        notes.append("unclassified paths: " + ", ".join(unknown))
    return lanes, selected, frontend_tests, notes, unit_fallback


def run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> int:
    print("+ " + " ".join(command), file=sys.stderr, flush=True)
    # The parent make exports one invocation ID; each lane's make must mint its own.
    env = {k: v for k, v in (env or os.environ).items() if k != "SCIENTIFIC_REGRESSION_INVOCATION"}
    return subprocess.run(command, cwd=cwd, env=env).returncode


def gate(
    paths: list[str],
    dry_run: bool,
    *,
    sensitive_runs_full_lanes: bool = True,
    lane_filter: str = "all",
    diff_args: str | None = None,
) -> int:
    """Run the bounded gate, or the full lanes for a sensitive diff when asked to."""
    label = "ci-pr" if sensitive_runs_full_lanes else "test-changed"
    reasons = sensitive_reasons(paths) if sensitive_runs_full_lanes else []
    env = dict(os.environ)
    if diff_args is not None:
        env["CI_PR_DIFF"] = diff_args
    if reasons:
        lanes, _ = classify_paths(paths)
        targets = list(dict.fromkeys([*PR_CHECKS, *lanes.make_targets().split()]))
        if GOLDEN_OPENAPI in paths:
            targets.append("check-changed-api")
        print("ci-pr: full lanes, " + "; ".join(reasons) + ": " + " ".join(targets), file=sys.stderr)
        command = [sys.executable, "scripts/ci_gate.py", *targets]
        return 0 if dry_run else run(command, cwd=REPO_ROOT, env=env)

    core = core_backend_tests()
    if not core:
        print(f"{label}: no test carries the core marker; refusing an empty core set.", file=sys.stderr)
        return 1
    backend = backend_graph() if any(p.startswith("backend/") for p in paths) else {}
    frontend = frontend_graph_for(paths)
    lanes, selected, frontend_tests, notes, unit_fallback = gate_plan(paths, backend, frontend)
    env["CI_UNIT_FALLBACK"] = "1" if unit_fallback else "0"
    # Without frontend lanes, the shared runner can use their CPU budget for integration.
    if (
        lane_filter == "all"
        and "CI_INTEGRATION_WORKERS" in env
        and not {"test-frontend", "ci-frontend-static"} & set(lanes)
    ):
        env["CI_INTEGRATION_WORKERS"] = str(
            int(env["CI_INTEGRATION_WORKERS"]) + int(env.get("CI_VITEST_WORKERS", "2"))
        )
    env["TEST_PATHS"] = " ".join(t.removeprefix("backend/") for t in sorted({*core, *selected}))
    env["CORE_ONLY_TEST_PATHS"] = " ".join(
        t.removeprefix("backend/") for t in sorted(set(core) - set(selected))
    )
    env.pop("FRONTEND_TEST_PATHS", None)
    if frontend_tests:
        env["FRONTEND_TEST_PATHS"] = " ".join(
            shlex.quote(t.removeprefix("frontend/")) for t in frontend_tests
        )
    if sensitive_runs_full_lanes and "ci-frontend-static" in lanes:
        lanes.append("ci-frontend-build")
    if diff_args == "--github" and lane_filter in ("rest", "backend"):
        print(json.dumps({
            "mode": "fast", "changed": len(paths), "core_only": len(set(core) - set(selected)),
            "backend": len(selected), "full_unit": unit_fallback,
            "frontend": len(frontend_tests), "full_vitest": "ci-frontend-test" in lanes,
            "static": "ci-frontend-static" in lanes, "split": lane_filter == "backend",
        }), file=sys.stderr, flush=True)
    if lane_filter != "all":
        lanes = [lane for lane in lanes if (lane == "test-integration") == (lane_filter == "integration")]
    if lane_filter == "backend":
        # The hosted frontend job runs the entire suite, including the build and bundle budget.
        lanes = [lane for lane in lanes if not lane.startswith(("ci-frontend-", "test-frontend"))]
    for note in notes:
        print(f"{label}: {note}; main validates the rest", file=sys.stderr)
    print(
        f"{label}: bounded gate, {len(core)} core + {len(selected)} selected backend files, "
        f"{len(frontend_tests)} frontend files: " + " ".join(lanes),
        file=sys.stderr,
    )
    for test in [*selected, *frontend_tests]:
        print(f"{label}: selected {test}", file=sys.stderr)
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
    parser.add_argument("--gate", action="store_true", help="run a sensitive diff's full lanes")
    parser.add_argument(
        "--lanes", choices=("all", "integration", "backend", "rest"), default="all",
        help="run all lanes, integration only, non-integration backend checks, or all except integration",
    )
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
        if args.github and paths is not None and not reasons:
            _, fallback = frontend_selection(
                paths, frontend_graph_for(paths), unmapped_contracts(paths)
            )
            print(f"full_frontend={str(bool(fallback)).lower()}")
        return 0
    if paths is None:
        if args.lanes != "all":
            print(
                "test-changed: diff unresolvable; a split gate job cannot choose its lanes.",
                file=sys.stderr,
            )
            return 1
        print("test-changed: diff unresolvable; running the full gate.", file=sys.stderr)
        return run([sys.executable, "scripts/ci_gate.py", "ci"], cwd=REPO_ROOT)
    return gate(
        paths, args.dry_run, sensitive_runs_full_lanes=args.gate, lane_filter=args.lanes,
        diff_args="--github" if args.github else shlex.join(["--base-ref", args.base_ref]),
    )


if __name__ == "__main__":
    raise SystemExit(main())
