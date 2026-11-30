"""Contract tests for the impact-selected inner loop (scripts/test_changed.py)."""

import importlib.util
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "test_changed.py"
SPEC = importlib.util.spec_from_file_location("test_changed_script", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
test_changed = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = test_changed
SPEC.loader.exec_module(test_changed)

GRAPH = {
    "app.core.units": set(),
    "app.db.bulk": {"app.core.units"},
    "app.main": {"app.db.bulk"},
    "tests.test_bulk": {"app.db.bulk"},
    "tests.test_units": {"app.core.units"},
    "tests.test_api": {"app.main"},
    "tests.test_unrelated": set(),
    "tests.conftest": {"app.main", "tests.shared_factories"},
    "tests.shared_factories": set(),
    "tests.bulk_helper": set(),
    "tests.test_bulk_rows": {"tests.bulk_helper"},
}


def test_a_changed_module_selects_every_test_whose_closure_reaches_it():
    tests, fail_open = test_changed.select_backend_tests(["backend/app/core/units.py"], GRAPH)

    assert fail_open is False
    assert tests == [
        "backend/tests/test_api.py",
        "backend/tests/test_bulk.py",
        "backend/tests/test_units.py",
    ]


def test_a_changed_test_file_selects_itself_only():
    tests, fail_open = test_changed.select_backend_tests(["backend/tests/test_unrelated.py"], GRAPH)

    assert (tests, fail_open) == (["backend/tests/test_unrelated.py"], False)


def test_a_helper_no_conftest_loads_selects_the_tests_that_import_it():
    tests, fail_open = test_changed.select_backend_tests(["backend/tests/bulk_helper.py"], GRAPH)

    assert (tests, fail_open) == (["backend/tests/test_bulk_rows.py"], False)


def test_shared_fixtures_and_non_python_inputs_fail_open():
    for path in (
        "backend/tests/conftest.py",
        "backend/tests/factories/run_discovery.py",
        "backend/tests/shared_factories.py",
        "backend/pyproject.toml",
        "backend/uv.lock",
        "backend/alembic/versions/0001_pre_user_baseline.py",
        "backend/sample-data/sandbox_manifest.jsonl",
    ):
        tests, fail_open = test_changed.select_backend_tests([path], GRAPH)
        assert (tests, fail_open) == ([], True), path


def test_real_graph_maps_the_bulk_helper_to_its_direct_test():
    graph = test_changed.backend_graph()

    tests, fail_open = test_changed.select_backend_tests(["backend/app/db/bulk.py"], graph)

    assert fail_open is False
    assert "backend/tests/test_bulk.py" in tests
    assert "backend/tests/test_ci_changed.py" not in tests


FRONTEND_GRAPH = {
    "frontend/src/lib/units.ts": set(),
    "frontend/src/lib/format.ts": {"frontend/src/lib/units.ts"},
    "frontend/src/lib/__tests__/units.test.ts": {"frontend/src/lib/units.ts"},
    "frontend/src/features/x/__tests__/panel.test.tsx": {"frontend/src/lib/format.ts"},
    "frontend/src/features/y/__tests__/other.test.tsx": set(),
}


def test_frontend_source_change_selects_transitive_importers():
    tests, fail_open = test_changed.select_frontend_tests(
        ["frontend/src/lib/units.ts"], FRONTEND_GRAPH
    )

    assert fail_open is False
    assert tests == [
        "frontend/src/features/x/__tests__/panel.test.tsx",
        "frontend/src/lib/__tests__/units.test.ts",
    ]


def test_frontend_global_inputs_and_assets_fail_open():
    for path in (
        "frontend/vitest.config.ts",
        "frontend/package.json",
        "frontend/src/app/globals.css",
    ):
        assert test_changed.select_frontend_tests([path], FRONTEND_GRAPH) == ([], True), path


def test_application_changes_reach_tests_through_shared_helpers():
    graph = {
        "app.services.selector": set(),
        "tests.selector_fixtures": {"app.services.selector"},
        "tests.test_selected": {"tests.selector_fixtures"},
    }

    tests, fail_open = test_changed.select_backend_tests(
        ["backend/app/services/selector.py"], graph
    )

    assert (tests, fail_open) == (["backend/tests/test_selected.py"], False)


def test_fixture_consumers_reach_lazy_imports_without_selecting_unrelated_tests(
    tmp_path, monkeypatch
):
    package = tmp_path / "backend" / "tests"
    package.mkdir(parents=True)
    (package / "conftest.py").write_text(
        "import pytest\n"
        "@pytest.fixture\ndef client():\n    from app import endpoint\n    return endpoint\n"
        "@pytest.fixture\ndef api_client(client):\n    return client\n"
        "@pytest.fixture(autouse=True)\ndef reset():\n    from app import reset\n"
        "@pytest.fixture\ndef isolated():\n    def build(client=None): return 1\n    return build\n"
    )
    (package / "helper.py").write_text(
        "import pytest\n@pytest.fixture\ndef session(client):\n    return client\n"
        "@pytest.fixture\ndef outer(inner):\n    return inner\n"
    )
    child = package / "nested"
    child.mkdir()
    (child / "conftest.py").write_text(
        "import pytest\n@pytest.fixture\ndef inner():\n    from app import nested_endpoint\n    return nested_endpoint\n"
    )
    (child / "test_child.py").write_text(
        "from tests.helper import outer\ndef test_read(outer): pass\n"
    )
    bodies = {
        "direct": "from app import nested_endpoint\ndef test_read(): pass\n",
        "argument": "def test_read(api_client): pass\n",
        "marked": "import pytest\n@pytest.mark.usefixtures('api_client')\nclass TestAPI:\n    def test_read(self): pass\n",
        "helper": "from .helper import session\ndef test_read(session): pass\n",
        "dynamic": "def test_read(request, fixture_name): request.getfixturevalue(fixture_name)\n",
        "unrelated": "def test_value(isolated): pass\n",
    }
    for name, body in bodies.items():
        (package / f"test_{name}.py").write_text(body)
    monkeypatch.setattr(sys.modules["backend_import_graph"], "BACKEND", package.parent)
    monkeypatch.setattr(test_changed, "REPO_ROOT", tmp_path)
    graph = test_changed.backend_graph()

    selected, fail_open = test_changed.select_backend_tests(["backend/app/endpoint.py"], graph)
    assert not fail_open
    assert selected == [
        "backend/tests/nested/test_child.py",
        *[
            f"backend/tests/test_{name}.py"
            for name in sorted(bodies)
            if name not in {"unrelated", "direct"}
        ],
    ]
    selected, fail_open = test_changed.select_backend_tests(
        ["backend/app/nested_endpoint.py"], graph
    )
    assert not fail_open
    assert {"backend/tests/nested/test_child.py", "backend/tests/test_direct.py"} <= set(selected)
    selected, fail_open = test_changed.select_backend_tests(["backend/app/reset.py"], graph)
    assert not fail_open
    assert len(selected) == len(bodies) + 1


def test_an_unmapped_application_change_runs_the_owning_lane():
    tests, fail_open = test_changed.select_backend_tests(
        ["backend/app/services/unmapped.py", "backend/app/core/units.py"], GRAPH
    )

    assert (tests, fail_open) == ([], True)


def test_each_lane_mints_its_own_scientific_regression_invocation(monkeypatch, tmp_path):
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "inherited-from-the-parent-make")
    probe = [
        sys.executable,
        "-c",
        "import os, sys; sys.exit('SCIENTIFIC_REGRESSION_INVOCATION' in os.environ)",
    ]

    assert test_changed.run(probe, cwd=tmp_path) == 0
    assert test_changed.run(probe, cwd=tmp_path, env=dict(os.environ)) == 0


def _cli(*flags, paths):
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--paths-from-stdin", *flags],
        input="\n".join(paths) + "\n",
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize(
    "path",
    [
        "backend/alembic/versions/0040_example.py",
        "Makefile",
        ".github/workflows/ci.yml",
        "scripts/ci_changed.py",
        "scripts/test_changed.py",
        "scripts/backend_import_graph.py",
        "scripts/test_sets.py",
        "scripts/ci_gate.py",
    ],
)
def test_a_migration_or_gate_definition_change_runs_its_full_lanes_before_merge(path):
    assert _cli("--mode", paths=[path]).stdout.strip() == "mode=full"


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/core/auth.py",
        "backend/app/db/app_role.py",
        "backend/tests/conftest.py",
        "backend/uv.lock",
        "frontend/bun.lock",
        "docker-compose.base.yml",
        "backend/app/workers/job_threads.py",
        "backend/app/services/scientific_methods.py",
        "brand-new-toolchain.toml",
    ],
)
def test_every_other_change_takes_the_bounded_gate(path):
    assert _cli("--mode", paths=[path]).stdout.strip() == "mode=fast"


def test_the_inner_loop_runs_the_bounded_gate_for_a_sensitive_diff():
    plan = _cli("--dry-run", paths=["Makefile"]).stderr

    assert "bounded gate" in plan
    assert "full lanes" not in plan


@pytest.mark.parametrize("path", ["Makefile", "backend/alembic/README.md"])
def test_the_pull_request_gate_checks_doc_style_for_a_sensitive_diff(path):
    result = _cli("--gate", "--dry-run", paths=[path, "docs/agents/domain.md"])

    assert result.returncode == 0
    assert "full lanes" in result.stderr
    assert "ci-doc-style" in result.stderr.split()


def test_a_tested_root_script_takes_the_bounded_gate_and_runs_its_own_tests():
    paths = ["scripts/check-worker-compose.py"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--dry-run", paths=paths).stderr
    assert "tests/test_worker_compose_check.py" in plan
    assert "ci-integration" not in plan


def test_an_ordinary_change_runs_the_bounded_gate_with_the_core_set():
    paths = ["backend/app/services/boards.py", "frontend/src/components/ui/button.tsx"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--gate", "--dry-run", paths=paths).stderr
    assert "bounded gate" in plan
    for lane in ("ci-backend-docstyle", "test-unit", "test-integration", "ci-frontend-static"):
        assert lane in plan.split()


def _wide_graph(width):
    return {
        "app.core.units": set(),
        **{f"tests.test_case_{i}": {"app.core.units"} for i in range(width)},
    }


def test_a_selection_within_the_cap_runs_with_the_core_set():
    lanes, selected, _, notes = test_changed.gate_plan(
        ["backend/app/core/units.py"], _wide_graph(30), {}
    )

    assert len(selected) == 30
    assert {"test-unit", "test-integration"} <= set(lanes)
    assert notes == []


@pytest.mark.parametrize("path", ["backend/app/core/units.py", "backend/app/brand_new.py"])
def test_an_unbounded_backend_selection_runs_static_checks_and_core_only(path):
    lanes, selected, _, notes = test_changed.gate_plan([path], _wide_graph(31), {})

    assert selected == []
    assert {"ci-backend-docstyle", "test-unit", "test-integration"} <= set(lanes)
    assert len(notes) == 1


@pytest.mark.parametrize("flags", [[], ["--gate"]], ids=["test-changed", "ci-pr"])
def test_a_selection_over_the_cap_runs_core_only_and_says_why(monkeypatch, flags):
    monkeypatch.setattr(test_changed, "backend_graph", lambda: _wide_graph(31))
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append(kwargs) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO("backend/app/core/units.py\n"))
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)

    assert test_changed.main(["--paths-from-stdin", *flags]) == 0

    assert "exceed the cap" in stderr.getvalue()
    test_paths = calls[0]["env"]["TEST_PATHS"].split()
    assert set(WORKSPACE_ISOLATION_AND_LINEAGE_TESTS) <= set(test_paths)
    assert not [path for path in test_paths if path.startswith("tests/test_case_")]


WORKSPACE_ISOLATION_AND_LINEAGE_TESTS = (
    "tests/test_workspace_invariants.py",
    "tests/test_workspace_read_scoping.py",
    "tests/test_workspace_write_scoping.py",
    "tests/test_workspace_authorization.py",
)


@pytest.mark.parametrize("flags", [[], ["--gate"]], ids=["test-changed", "ci-pr"])
def test_a_change_the_selection_cannot_classify_still_runs_workspace_isolation_and_lineage(
    monkeypatch, flags
):
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append(kwargs) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO("backend/tests/conftest.py\n"))
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    assert test_changed.main(["--paths-from-stdin", *flags]) == 0

    assert set(WORKSPACE_ISOLATION_AND_LINEAGE_TESTS) <= set(calls[0]["env"]["TEST_PATHS"].split())


@pytest.mark.parametrize(
    ("path", "workers"),
    [("backend/app/core/units.py", "5"), ("frontend/src/lib/breadcrumbs.ts", "3")],
    ids=["no-frontend-lane", "frontend-lane"],
)
def test_integration_takes_the_frontend_workers_only_when_no_frontend_lane_runs(
    monkeypatch, path, workers
):
    monkeypatch.setenv("CI_INTEGRATION_WORKERS", "3")
    monkeypatch.setenv("CI_VITEST_WORKERS", "2")
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append(kwargs) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(path + "\n"))
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    assert test_changed.main(["--paths-from-stdin", "--gate"]) == 0

    assert calls[0]["env"]["CI_INTEGRATION_WORKERS"] == workers


def _wide_frontend_graph(width):
    return {
        "frontend/src/lib/units.ts": set(),
        **{
            f"frontend/src/lib/__tests__/case-{i}.test.ts": {"frontend/src/lib/units.ts"}
            for i in range(width)
        },
    }


def test_a_frontend_selection_within_the_cap_runs_its_tests():
    lanes, _, frontend_tests, notes = test_changed.gate_plan(
        ["frontend/src/lib/units.ts"], {}, _wide_frontend_graph(25)
    )

    assert len(frontend_tests) == 25
    assert {"ci-frontend-static", "test-frontend"} <= set(lanes)
    assert notes == []


def test_an_unbounded_frontend_selection_runs_static_checks_only():
    lanes, _, frontend_tests, notes = test_changed.gate_plan(
        ["frontend/src/lib/units.ts"], {}, _wide_frontend_graph(26)
    )

    assert frontend_tests == []
    assert "ci-frontend-static" in lanes
    assert "test-frontend" not in lanes
    assert len(notes) == 1


@pytest.mark.parametrize("path", ["frontend/package.json", "frontend/src/app/globals.css"])
def test_an_unclassifiable_frontend_change_runs_static_checks_only(path):
    lanes, _, frontend_tests, notes = test_changed.gate_plan([path], {}, FRONTEND_GRAPH)

    assert frontend_tests == []
    assert "ci-frontend-static" in lanes
    assert not {"test-frontend", "ci-frontend-test"} & set(lanes)
    assert notes


@pytest.mark.parametrize(
    "path",
    ["docker/frontend/Dockerfile", "scripts/check-next-public-args.sh", ".env.publish.example"],
)
def test_a_frontend_build_input_outside_frontend_runs_the_frontend_static_checks(path):
    lanes, _, frontend_tests, notes = test_changed.gate_plan([path], {}, {})

    assert "ci-frontend-static" in lanes
    assert frontend_tests == []
    assert notes == []


def test_a_backend_change_skips_the_frontend_static_checks():
    lanes, _, _, _ = test_changed.gate_plan(["backend/app/core/units.py"], GRAPH, {})

    assert "ci-frontend-static" not in lanes


@pytest.mark.parametrize("path", ["backend/uv.lock", "backend/pyproject.toml"])
def test_a_backend_dependency_change_audits_dependencies_in_the_gate(path):
    assert "ci-security" in test_changed.gate_plan([path], GRAPH, FRONTEND_GRAPH)[0]


@pytest.mark.parametrize("path", ["frontend/bun.lock", "frontend/package.json"])
def test_a_frontend_dependency_change_skips_the_backend_audit(path):
    assert "ci-security" not in test_changed.gate_plan([path], GRAPH, FRONTEND_GRAPH)[0]


def test_an_ordinary_change_does_not_audit_dependencies():
    assert "ci-security" not in test_changed.gate_plan(["backend/app/core/units.py"], GRAPH, {})[0]


def test_an_unclassified_path_runs_the_bounded_gate_and_says_so():
    lanes, selected, _, notes = test_changed.gate_plan(["brand-new-toolchain.toml"], {}, {})

    assert selected == []
    assert {"test-unit", "test-integration"} <= set(lanes)
    assert any("brand-new-toolchain.toml" in note for note in notes)


def test_synthetic_data_tests_run_only_when_their_generator_or_tests_change(real_graphs):
    graph = real_graphs[0]
    product = "backend/app/db/corpus/loader.py"

    tests, _ = test_changed.select_backend_tests([product], graph)
    assert not any(test.startswith(test_changed.SYNTH_TESTS) for test in tests)

    tests, _ = test_changed.select_backend_tests(
        [product, "backend/scripts/synth_data/simulator.py"], graph
    )
    assert "backend/tests/test_synth_data.py" in tests

    tests, _ = test_changed.select_backend_tests(["backend/tests/test_synth_cho.py"], graph)
    assert tests == ["backend/tests/test_synth_cho.py"]


SCORING_TESTS = [
    "backend/tests/test_analysis_scoring.py",
    "backend/tests/test_synth_analysis_scoring.py",
]


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/scientific_balance.py",
        "backend/app/services/reactor_balance.py",
        "backend/app/services/growth_window.py",
        "backend/app/services/scientific_methods.py",
        "backend/scripts/analysis_scoring/quantities.py",
        "backend/scripts/analysis_scoring/tolerances.json",
    ],
)
def test_a_change_the_analysis_harness_scores_runs_it_and_no_other_synthetic_test(
    real_graphs, path
):
    _, selected, _, _ = test_changed.gate_plan([path], real_graphs[0], {})

    assert [
        test for test in selected if "scoring" in test or "test_synth_" in test
    ] == SCORING_TESTS


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/access_requests.py",
        "backend/app/models/boards.py",
        "backend/app/core/exact_ratio.py",
    ],
)
def test_a_change_the_harness_cannot_reach_through_a_service_does_not_run_it(real_graphs, path):
    _, selected, _, _ = test_changed.gate_plan([path], real_graphs[0], {})

    assert "backend/tests/test_synth_analysis_scoring.py" not in selected


def test_a_generator_change_selects_the_analysis_scoring_with_the_other_synthetic_tests(
    real_graphs,
):
    tests, _ = test_changed.select_backend_tests(
        ["backend/scripts/synth_data/simulator.py"], real_graphs[0]
    )

    assert {
        "backend/tests/test_synth_data.py",
        "backend/tests/test_synth_analysis_scoring.py",
    } <= set(tests)


@pytest.fixture(scope="module")
def real_graphs():
    return test_changed.backend_graph(), test_changed.frontend_graph()


@pytest.mark.parametrize(
    "component, guard",
    [
        ("metric-panel", "metric-panel-option"),
        ("run-time-series-chart", "run-time-series-option"),
    ],
)
def test_focused_chart_change_executes_its_side_effect_importer(
    monkeypatch, real_graphs, component, guard
):
    source = f"frontend/src/components/charts/{component}.tsx"
    monkeypatch.setattr(sys, "stdin", io.StringIO(source + "\n"))
    monkeypatch.setattr(test_changed, "frontend_graph", lambda: real_graphs[1])
    calls = []
    monkeypatch.setattr(
        test_changed, "run", lambda command, **kwargs: calls.append((command, kwargs)) or 0
    )

    assert test_changed.main(["--paths-from-stdin"]) == 0
    command, options = calls[0]
    assert "test-frontend" in command
    assert (
        f"src/components/charts/__tests__/{guard}.test.tsx"
        in options["env"]["FRONTEND_TEST_PATHS"].split()
    )
