#!/usr/bin/env python3
"""Select tests from the diff and import graphs. The PR gate expands sensitive changes."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backend_import_graph import backend_graph, closure, dependents, module_name  # noqa: E402
from ci_changed import (  # noqa: E402
    CONFIG_TESTS,
    DEPENDENCY_FILES,
    FRONTEND_SOURCE_SUFFIXES,
    GOLDEN_OPENAPI,
    PROPOSER_INPUTS,
    SCIENTIFIC_SPECIFICATIONS,
    classify_paths,
    diff_sides,
    github_paths,
    is_inert,
    worktree_changed_files,
)
from ci_sensitive import DiffSides, sensitive_reasons  # noqa: E402
from frontend_import_graph import frontend_graph  # noqa: E402
from test_sets import (  # noqa: E402
    analysis_scoring_tests,
    conformance_tests,
    core_backend_tests,
    fixture_reader_tests,
    reference_backend_tests,
    script_tests,
    tooling_backend_tests,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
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
# The metrics-ratchet job runs these on every pull request, whatever the diff.
METRICS_JOB_CHECKS = {
    "lint-session-commits",
    "lint-http-exceptions",
    "lint-string-refusals",
    "lint-review-rules",
    "ci-scientific-versions",
}
GOLDEN = "docs/contracts/fixtures/golden/"
# Vitest loads these before every test, so no test imports them.
FRONTEND_GLOBAL_INPUTS = {
    "frontend/src/__tests__/setup.dom.ts",
    "frontend/src/__tests__/setup.node.ts",
}
# A session or engine setting changes how every read ends, and an over-cap selection drops
# the integration tests that show it.
DATABASE_SESSION_INPUTS = {"backend/app/db/database.py", "backend/app/db/engines.py"}
DATABASE_SESSION_TESTS = (
    "backend/tests/test_database_timezone.py",
    "backend/tests/test_run_data_snapshot_race.py",
)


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


def _whole_unit_suite(paths: list[str]) -> bool:
    """Return whether the bounded gate runs every product unit test.

    A backend or contract change does, and so does an over-cap script selection, because
    dropping it drops unit tests too.
    """
    if unmapped_contracts(paths) or any(p.startswith("backend/") and not is_inert(p) for p in paths):
        return True
    return len(set(script_tests(paths)) - set(tooling_backend_tests())) > BACKEND_SELECTION_CAP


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
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Return the lanes, selected backend tests, frontend tests and notes.

    A backend or contract change runs every product unit test, so the selection bounds only
    its integration and synthetic-data tests. Tooling tests run in their own lane.
    """
    lanes = list(PR_CHECKS)
    notes: list[str] = []
    if any(path.startswith(DEPENDENCY_FILES) for path in paths):
        lanes.append("ci-security")
    if GOLDEN_OPENAPI in paths:
        lanes.append("check-changed-api")
    changed_backend, changed_frontend = changed_test_files(paths)
    backend_paths = [p for p in paths if p.startswith("backend/") and not is_inert(p)]
    selected, fail_open = select_backend_tests(backend_paths, backend) if backend_paths else ([], False)
    tooling = set(tooling_backend_tests())
    selected = sorted({*selected, *script_tests(paths)} - tooling)
    contracts = unmapped_contracts(paths)
    if fail_open or contracts:
        notes.append(
            "backend or contract change the import graph cannot classify: integration stays bounded"
        )
    if len(selected) > BACKEND_SELECTION_CAP:
        notes.append(
            f"{len(selected)} backend test files exceed the cap of {BACKEND_SELECTION_CAP}: "
            "integration runs the core set and the tests selected by rule"
        )
        selected.clear()
    # The unit suite skips synth, and the separate synth job skips integration.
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
    rule_tests = {CONFIG_TESTS[path] for path in paths if path in CONFIG_TESTS}
    if GOLDEN_OPENAPI in paths:
        rule_tests.add("backend/tests/contract_conformance/test_registry.py")
    if DATABASE_SESSION_INPUTS.intersection(paths):
        rule_tests.update(DATABASE_SESSION_TESTS)
    selected = sorted({
        *selected,
        *fixture_reader_tests([*contracts, *backend_paths]),
        *reference_backend_tests(paths, backend),
        *analysis_scoring_tests(paths, backend),
        *conformance,
        *changed_backend,
        *rule_tests,
    } - tooling)
    if _whole_unit_suite(paths):
        lanes.append("ci-backend-unit")
        if any(test.startswith(SYNTH_TESTS) for test in selected):
            lanes.append("test-unit")
    else:
        lanes.append("test-unit")
    lanes.append("test-integration")
    classified, unknown = classify_paths(paths)
    if paths:
        lanes += classified.tooling_targets()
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
    return lanes, selected, frontend_tests, notes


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
    sides: DiffSides | None = None,
) -> int:
    """Run the bounded gate, or the full lanes for a sensitive diff when asked to."""
    label = "ci-pr" if sensitive_runs_full_lanes else "test-changed"
    reasons = sensitive_reasons(paths, sides) if sensitive_runs_full_lanes else []
    env = dict(os.environ)
    if diff_args is not None:
        env["CI_PR_DIFF"] = diff_args
    if reasons:
        lanes, _ = classify_paths(paths)
        # Hosted full mode runs every tooling test whatever the diff selects.
        lanes.enable("tooling")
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
    lanes, selected, frontend_tests, notes = gate_plan(paths, backend, frontend)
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
    # Beside the whole unit suite, test-unit runs only the synthetic-data tests it skips.
    env.pop("UNIT_TEST_PATHS", None)
    if "ci-backend-unit" in lanes:
        # The hosted synth job runs them all when it is selected.
        synth = [] if lane_filter != "all" and classify_paths(paths)[0].synth else [
            t.removeprefix("backend/") for t in selected if t.startswith(SYNTH_TESTS)
        ]
        env["UNIT_TEST_PATHS"] = " ".join(synth)
        if not synth:
            lanes = [lane for lane in lanes if lane != "test-unit"]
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
            "backend": len(selected), "full_unit": "ci-backend-unit" in lanes,
            "frontend": len(frontend_tests), "full_vitest": "ci-frontend-test" in lanes,
            "static": "ci-frontend-static" in lanes, "split": lane_filter == "backend",
        }), file=sys.stderr, flush=True)
    if lane_filter != "all":
        # The hosted tooling and backend jobs run these lanes.
        lanes = [
            lane for lane in lanes
            if (lane == "test-integration") == (lane_filter == "integration")
            and not lane.startswith(("test-tooling", "ci-backend-unit"))
        ]
        if diff_args == "--github" and env.get("EVENT_NAME") == "pull_request":
            lanes = [lane for lane in lanes if lane not in METRICS_JOB_CHECKS]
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
    sides = (
        None
        if args.paths_from_stdin
        else partial(diff_sides, base_ref=args.base_ref, github=args.github)
    )
    if args.mode:
        reasons = ["diff unresolvable"] if paths is None else sensitive_reasons(paths, sides)
        for reason in reasons:
            print(f"full lanes: {reason}", file=sys.stderr)
        print("mode=full" if reasons else "mode=fast")
        if args.github and paths is not None and not reasons:
            _, fallback = frontend_selection(
                paths, frontend_graph_for(paths), unmapped_contracts(paths)
            )
            print(f"full_frontend={str(bool(fallback)).lower()}")
            print(f"backend_unit={str(_whole_unit_suite(paths)).lower()}")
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
        sides=sides,
    )


if __name__ == "__main__":
    raise SystemExit(main())
