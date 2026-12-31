"""The bounded gate runs the test files a diff adds or edits, whatever the selection does."""

import io
import json
import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import test_changed

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

CHANGED_BACKEND_TESTS = [
    "backend/tests/test_profiled_table_upload.py",
    "backend/tests/test_ci_changed.py",
]
CONFTEST_GRAPH = {"tests.conftest": set()}
OVER_THE_CAP_GRAPH = {
    "app.core.units": set(),
    **{f"tests.test_case_{i}": {"app.core.units"} for i in range(31)},
    "tests.test_profiled_table_upload": set(),
    "tests.test_ci_changed": set(),
}
FRONTEND_OVER_THE_CAP_GRAPH = {
    "frontend/src/lib/units.ts": set(),
    **{
        f"frontend/src/lib/__tests__/case-{i}.test.ts": {"frontend/src/lib/units.ts"}
        for i in range(26)
    },
}


@pytest.mark.parametrize(
    ("path", "reader"),
    [
        (".gitignore", "backend/tests/test_operator_database.py"),
        ("docs/run-bundle-pandas.md", "backend/tests/test_run_bundle_pandas.py"),
    ],
)
def test_repository_inputs_run_their_readers_without_a_full_suite(path, reader):
    lanes, selected, *_ = test_changed.gate_plan([path], {}, {})

    assert reader in selected
    assert "ci-backend-unit" not in lanes


@pytest.mark.parametrize(
    ("path", "lane"),
    [
        (".github/actions/pr-gate/action.yml", "test-tooling"),
        (".repo-gates.toml", "test-tooling"),
        ("infra/alpha/bootstrap-host.sh", "test-tooling"),
        ("scripts/ops/deploy.sh", "test-tooling"),
        ("backend/tests/test_ops_deploy.py", "test-tooling"),
        ("verification/support/replay_joint.py", "test-tooling-tree"),
        ("backend/app/core/units.py", "test-tooling-tree"),
    ],
)
def test_a_tooling_test_runs_in_its_own_lane_only(path, lane):
    lanes, selected, *_ = test_changed.gate_plan([path], {}, {})

    assert [name for name in lanes if name.startswith("test-tooling")] == [lane]
    assert not set(selected) & set(test_changed.tooling_backend_tests())


@pytest.mark.parametrize(
    ("paths", "backend_graph", "frontend_lane", "whole_unit"),
    [
        pytest.param(["frontend/src/lib/units.ts"], {}, "test-frontend", False, id="frontend-only"),
        pytest.param(
            ["frontend/src/globals.css"], {}, "ci-frontend-test", False, id="full-frontend"
        ),
        pytest.param(
            ["frontend/README.md", "frontend/e2e/README.md"], {}, None, False, id="frontend-docs"
        ),
        pytest.param(
            ["frontend/src/README.md", "frontend/src/lib/units.ts"],
            {},
            "test-frontend",
            False,
            id="docs-and-source",
        ),
        pytest.param(
            ["backend/app/core/units.py", "frontend/src/lib/units.ts"],
            OVER_THE_CAP_GRAPH,
            "test-frontend",
            True,
            id="backend-over-cap",
        ),
        pytest.param(
            ["backend/tests/test_ci_changed.py"], OVER_THE_CAP_GRAPH, None, True, id="backend-only"
        ),
    ],
)
def test_lane_filters_partition_the_bounded_gate_and_preserve_selection(
    monkeypatch, capsys, paths, backend_graph, frontend_lane, whole_unit
):
    calls = []

    def record_run(command, *, cwd, env):
        calls.append((command[2:], env))
        return 0

    frontend_graph = {
        "frontend/src/lib/units.ts": set(),
        "frontend/src/lib/__tests__/units.test.ts": {"frontend/src/lib/units.ts"},
    }
    monkeypatch.setattr(test_changed, "run", record_run)
    monkeypatch.setattr(test_changed, "backend_graph", lambda: backend_graph)
    monkeypatch.setattr(test_changed, "frontend_graph", lambda: frontend_graph)
    monkeypatch.delenv("FRONTEND_TEST_PATHS", raising=False)
    monkeypatch.setenv("CI_INTEGRATION_WORKERS", "3")
    monkeypatch.setenv("CI_VITEST_WORKERS", "2")

    monkeypatch.setenv("EVENT_NAME", "pull_request")
    monkeypatch.setattr(test_changed, "github_paths", lambda: paths)
    assert test_changed.main(["--github", "--mode"]) == 0
    mode = dict(line.split("=") for line in capsys.readouterr().out.splitlines())
    assert mode["full_frontend"] == ("true" if frontend_lane == "ci-frontend-test" else "false")
    assert mode["backend_unit"] == str(whole_unit).lower()

    assert test_changed.gate(paths, dry_run=False) == 0
    all_plan = capsys.readouterr().err
    filtered_plans = []
    for lane_filter in ("integration", "rest", "backend"):
        assert test_changed.main(["--github", "--gate", "--lanes", lane_filter]) == 0
        plan = capsys.readouterr().err
        if lane_filter != "integration":
            summary, plan = plan.split("\n", 1)
            facts = json.loads(summary)
            env = calls[-1][1]
            core = set(env["CORE_ONLY_TEST_PATHS"].split())
            assert facts["core_only"] == len(core)
            assert facts["backend"] == len(set(env["TEST_PATHS"].split()) - core)
            assert facts["frontend"] == len(shlex.split(env.get("FRONTEND_TEST_PATHS", "")))
            assert facts["changed"] == len(paths)
            assert facts["full_unit"] == whole_unit
            assert facts["full_vitest"] == (frontend_lane == "ci-frontend-test")
            assert facts["static"] == bool(frontend_lane)
            assert facts["split"] == (lane_filter == "backend")
        filtered_plans.append(plan)

    (
        (all_lanes, all_env),
        (integration, integration_env),
        (rest, rest_env),
        (backend, backend_env),
    ) = calls
    assert integration == ["test-integration"]
    assert "test-integration" not in rest
    elsewhere = [
        lane
        for lane in all_lanes
        if lane.startswith("test-tooling")
        or lane == "ci-backend-unit"
        or lane in test_changed.METRICS_JOB_CHECKS
    ]
    assert sorted(integration + rest + elsewhere) == sorted(all_lanes)
    assert [lane for lane in rest if "frontend" in lane] == (
        ["ci-frontend-static", frontend_lane, "ci-frontend-build"] if frontend_lane else []
    )
    assert backend == [lane for lane in rest if "frontend" not in lane]
    assert ("ci-backend-unit" in all_lanes) == whole_unit
    assert ("test-unit" in rest) == (not whole_unit)
    assert ("exceed the cap" in all_plan) == (
        backend_graph is OVER_THE_CAP_GRAPH and len(paths) > 1
    )
    assert all_env["TEST_PATHS"]
    assert all_env["CORE_ONLY_TEST_PATHS"]
    for name in ("TEST_PATHS", "CORE_ONLY_TEST_PATHS", "UNIT_TEST_PATHS", "FRONTEND_TEST_PATHS"):
        assert (
            integration_env.get(name)
            == rest_env.get(name)
            == backend_env.get(name)
            == all_env.get(name)
        )
    assert integration_env["CI_INTEGRATION_WORKERS"] == "3"
    for plan, lanes in zip(filtered_plans, (integration, rest, backend), strict=True):
        assert plan == all_plan.replace(" ".join(all_lanes), " ".join(lanes))


@pytest.mark.parametrize(
    ("event", "diff_args", "lane_filter", "path", "leaves_them"),
    [
        ("pull_request", "--github", "rest", "backend/app/core/units.py", True),
        ("pull_request", "--github", "backend", "frontend/src/globals.css", True),
        ("pull_request", "--github", "rest", "docs/architecture.md", True),
        ("pull_request", "--github", "all", "docs/architecture.md", False),
        ("pull_request", "--github", "rest", "backend/alembic/versions/0040_example.py", False),
        ("workflow_dispatch", "--github", "rest", "docs/architecture.md", False),
        ("pull_request", "--base-ref origin/main", "rest", "docs/architecture.md", False),
        (None, "--base-ref origin/main", "all", "docs/architecture.md", False),
        (None, "--base-ref origin/main", "rest", "docs/architecture.md", False),
    ],
)
def test_only_a_split_hosted_pull_request_gate_leaves_checks_to_the_metrics_job(
    monkeypatch, event, diff_args, lane_filter, path, leaves_them
):
    monkeypatch.delenv("EVENT_NAME", raising=False)
    if event:
        monkeypatch.setenv("EVENT_NAME", event)
    commands = []
    monkeypatch.setattr(test_changed, "run", lambda command, **_: commands.append(command[2:]) or 0)
    monkeypatch.setattr(test_changed, "core_backend_tests", lambda: ["backend/tests/test_core.py"])
    monkeypatch.setattr(test_changed, "backend_graph", lambda: OVER_THE_CAP_GRAPH)
    monkeypatch.setattr(test_changed, "frontend_graph", dict)

    assert test_changed.gate([path], False, lane_filter=lane_filter, diff_args=diff_args) == 0

    (lanes,) = commands
    left = set(test_changed.PR_CHECKS) - set(lanes)
    metrics_job_checks = {
        "lint-session-commits",
        "lint-http-exceptions",
        "lint-string-refusals",
        "lint-review-rules",
        "ci-scientific-versions",
    }
    assert left == (metrics_job_checks if leaves_them else set())


@pytest.mark.parametrize(
    ("other_paths", "graph", "note"),
    [
        (["backend/app/core/units.py"], OVER_THE_CAP_GRAPH, "32 backend test files exceed the cap"),
        (
            ["backend/tests/conftest.py", "backend/tests/test_removed_by_this_diff.py"],
            CONFTEST_GRAPH,
            "cannot classify",
        ),
    ],
    ids=["over-the-cap", "unclassifiable"],
)
def test_the_diffs_own_backend_test_files_run_when_the_selection_falls_back(
    other_paths, graph, note
):
    lanes, selected, _, notes = test_changed.gate_plan(
        [*other_paths, *CHANGED_BACKEND_TESTS], graph, {}
    )

    assert selected == ["backend/tests/test_profiled_table_upload.py"]
    assert {"ci-backend-unit", "test-tooling", "test-integration"} <= set(lanes)
    assert [n for n in notes if note in n]


def test_an_unmapped_input_does_not_hide_the_integration_cap():
    _, _, _, notes = test_changed.gate_plan(
        ["backend/app/core/units.py", "backend/pyproject.toml"], OVER_THE_CAP_GRAPH, {}
    )

    assert any("exceed the cap" in note for note in notes)
    assert any("cannot classify" in note for note in notes)


def test_a_conftest_helper_or_deleted_test_selects_no_test_file():
    paths = [
        "backend/tests/conftest.py",
        "backend/tests/factories/run_discovery.py",
        "backend/tests/test_removed_by_this_diff.py",
    ]

    _, selected, *_ = test_changed.gate_plan(paths, CONFTEST_GRAPH, {})

    assert selected == []


@pytest.mark.parametrize(
    ("path", "graph", "selected"),
    [
        ("backend/tests/conftest.py", CONFTEST_GRAPH, []),
        ("backend/app/core/units.py", OVER_THE_CAP_GRAPH, []),
        (
            "backend/app/core/units.py",
            {"app.core.units": set(), "tests.test_case_0": {"app.core.units"}},
            ["tests/test_case_0.py"],
        ),
    ],
    ids=["unclassifiable", "over-cap", "classified"],
)
def test_a_backend_change_runs_every_product_unit_test_and_bounds_integration(
    monkeypatch, path, graph, selected
):
    synth = "tests/test_synth_analysis_scoring.py"
    core = "tests/test_workspace_invariants.py"
    monkeypatch.setattr(
        test_changed, "backend_graph", lambda: {**graph, "tests.test_synth_analysis_scoring": set()}
    )
    monkeypatch.setattr(test_changed, "core_backend_tests", lambda: [f"backend/{core}"])
    calls = []
    monkeypatch.setattr(
        test_changed, "run", lambda command, **options: calls.append((command, options["env"])) or 0
    )

    assert test_changed.gate([path, f"backend/{synth}"], False) == 0

    command, env = calls[0]
    assert {"ci-backend-unit", "test-unit", "test-integration"} <= set(command)
    assert env["TEST_PATHS"].split() == [*selected, synth, core]
    assert env["CORE_ONLY_TEST_PATHS"] == core
    assert env["UNIT_TEST_PATHS"] == synth


@pytest.mark.parametrize(
    ("paths", "graph"),
    [
        (["frontend/package.json"], {}),
        (["frontend/src/lib/units.ts"], FRONTEND_OVER_THE_CAP_GRAPH),
    ],
    ids=["unclassifiable", "over-the-cap"],
)
def test_the_whole_frontend_unit_suite_runs_when_the_selection_falls_back(paths, graph):
    paths = [
        *paths,
        "frontend/src/__tests__/route-guard.test.tsx",
        "frontend/eslint-rules/no-swallowed-errors.test.mjs",
        "frontend/src/__tests__/removed-by-this-diff.test.ts",
    ]

    lanes, _, frontend_tests, notes = test_changed.gate_plan(paths, {}, graph)

    assert frontend_tests == []
    assert {"ci-frontend-static", "ci-frontend-test"} <= set(lanes)
    assert "test-frontend" not in lanes
    assert any("whole frontend unit suite" in note for note in notes)


def test_a_changed_test_file_runs_in_full_beside_core_when_the_selection_falls_back(
    monkeypatch, use_cached_selection_graphs
):
    calls = []
    monkeypatch.setattr(
        test_changed, "run", lambda command, **kwargs: calls.append((command, kwargs)) or 0
    )
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            "backend/tests/conftest.py\n"
            "backend/tests/test_workspace_invariants.py\n"
            "frontend/package.json\n"
            "frontend/src/__tests__/route-guard.test.tsx\n"
        ),
    )
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    monkeypatch.setenv(
        "FRONTEND_TEST_PATHS", "src/__tests__/inherited-from-the-outer-gate.test.tsx"
    )

    assert test_changed.main(["--paths-from-stdin", "--gate"]) == 0

    command, kwargs = calls[0]
    assert {"ci-backend-unit", "test-integration", "ci-frontend-test"} <= set(command)
    assert "tests/test_workspace_invariants.py" in kwargs["env"]["TEST_PATHS"].split()
    assert "tests/test_workspace_invariants.py" not in kwargs["env"]["CORE_ONLY_TEST_PATHS"].split()
    assert "FRONTEND_TEST_PATHS" not in kwargs["env"]
