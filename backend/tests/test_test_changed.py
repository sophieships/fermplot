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
    tests, fail_open = test_changed.select_frontend_tests(["frontend/src/lib/units.ts"], FRONTEND_GRAPH)

    assert fail_open is False
    assert tests == [
        "frontend/src/features/x/__tests__/panel.test.tsx",
        "frontend/src/lib/__tests__/units.test.ts",
    ]


def test_frontend_global_inputs_and_assets_fail_open():
    for path in ("frontend/vitest.config.ts", "frontend/package.json", "frontend/src/app/globals.css"):
        assert test_changed.select_frontend_tests([path], FRONTEND_GRAPH) == ([], True), path




def test_application_changes_reach_tests_through_shared_helpers():
    graph = {
        "app.services.selector": set(),
        "tests.selector_fixtures": {"app.services.selector"},
        "tests.test_selected": {"tests.selector_fixtures"},
    }

    tests, fail_open = test_changed.select_backend_tests(["backend/app/services/selector.py"], graph)

    assert (tests, fail_open) == (["backend/tests/test_selected.py"], False)


def test_fixture_consumers_reach_lazy_imports_without_selecting_unrelated_tests(tmp_path, monkeypatch):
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
    (child / "test_child.py").write_text("from tests.helper import outer\ndef test_read(outer): pass\n")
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
    monkeypatch.setattr(test_changed, "BACKEND", package.parent)
    monkeypatch.setattr(test_changed, "REPO_ROOT", tmp_path)
    graph = test_changed.backend_graph()

    selected, fail_open = test_changed.select_backend_tests(["backend/app/endpoint.py"], graph)
    assert not fail_open
    assert selected == ["backend/tests/nested/test_child.py", *[
        f"backend/tests/test_{name}.py" for name in sorted(bodies) if name not in {"unrelated", "direct"}
    ]]
    selected, fail_open = test_changed.select_backend_tests(["backend/app/nested_endpoint.py"], graph)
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


@pytest.mark.parametrize("integration_exit", [0, 2])
def test_an_integration_only_selection_returns_the_integration_result(monkeypatch, integration_exit):
    monkeypatch.setattr(sys, "stdin", io.StringIO("backend/tests/test_scientific_regression.py\n"))
    commands = []

    def fake_run(command, *, cwd):
        commands.append(command)
        return integration_exit if command[1] == "test-integration" else 0

    monkeypatch.setattr(test_changed, "run", fake_run)

    assert test_changed.main(["--paths-from-stdin"]) == integration_exit
    assert [command[1] for command in commands] == ["test-unit", "test-integration"]
    assert commands[-1] == ["make", "test-integration", "TEST_PATHS=tests/test_scientific_regression.py"]


def test_each_lane_mints_its_own_scientific_regression_invocation(monkeypatch, tmp_path):
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "inherited-from-the-parent-make")
    probe = [sys.executable, "-c", "import os, sys; sys.exit('SCIENTIFIC_REGRESSION_INVOCATION' in os.environ)"]

    assert test_changed.run(probe, cwd=tmp_path) == 0
    assert test_changed.run(probe, cwd=tmp_path, env=dict(os.environ)) == 0


def _cli(*flags, paths):
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--paths-from-stdin", *flags],
        input="\n".join(paths) + "\n",
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize(
    "path",
    [
        "backend/alembic/versions/0040_example.py",
        "backend/app/core/auth.py",
        "backend/app/db/app_role.py",
        "backend/tests/conftest.py",
        "backend/uv.lock",
        "frontend/bun.lock",
        ".github/workflows/ci.yml",
        "scripts/ci_gate.py",
        "backend/app/workers/response_supervisor.py",
        "frontend/src/export/render-entry.ts",
        "backend/app/services/scientific_methods.py",
        "brand-new-toolchain.toml",
    ],
)
def test_a_sensitive_or_unknown_path_runs_its_full_lanes_before_merge(path):
    assert _cli("--mode", paths=[path]).stdout.strip() == "mode=full"


def test_a_sensitive_path_no_lane_reads_passes_the_gate_without_running_lanes():
    result = _cli("--gate", paths=["docker/README.md"])

    assert result.returncode == 0
    assert "full lanes" in result.stderr
    assert "ci_gate" not in result.stderr


def test_a_tested_root_script_takes_the_fast_gate_and_runs_its_own_tests():
    paths = ["scripts/check-worker-compose.py"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--dry-run", paths=paths).stderr
    assert "tests/test_worker_compose_check.py" in plan
    assert "ci-integration" not in plan


def test_an_ordinary_change_runs_the_fast_gate_with_the_core_set():
    paths = ["backend/app/services/boards.py", "frontend/src/components/ui/button.tsx"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--gate", "--dry-run", paths=paths).stderr
    assert "fast gate" in plan
    for lane in ("ci-backend-docstyle", "test-unit", "test-integration", "ci-frontend-static"):
        assert lane in plan.split()


def test_a_change_most_backend_tests_import_runs_its_full_lanes_before_merge():
    result = _cli("--mode", paths=["backend/app/core/quality.py"])

    assert result.stdout.strip() == "mode=full"
    assert "selection covers" in result.stderr


def test_the_core_set_holds_the_isolation_permission_and_data_path_tests():
    core = test_changed.core_backend_tests()
    for name in (
        "test_workspace_invariants.py",
        "test_workspace_read_scoping.py",
        "test_workspace_authorization.py",
        "test_integration_upload_measurements.py",
        "test_run_export.py",
    ):
        assert f"backend/tests/{name}" in core


@pytest.fixture(scope="module")
def real_graphs():
    return test_changed.backend_graph(), test_changed.frontend_graph()


@pytest.mark.parametrize("source, guard", [
    ("backend/app/main.py", "tests/test_health_check.py"),
    ("backend/app/api/endpoints/samples.py", "tests/test_samples_api.py"),
    ("backend/app/api/endpoints/artifacts.py", "tests/test_artifact_metadata.py"),
    ("backend/app/api/endpoints/boards.py", "tests/test_boards_api.py"),
])
def test_fast_gate_schedules_the_http_guard_for_a_source_only_change(monkeypatch, real_graphs, source, guard):
    monkeypatch.setattr(test_changed, "backend_graph", lambda: real_graphs[0])
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append((command, kwargs)) or 0)

    assert test_changed.gate([source], False) == 0

    command, options = calls[0]
    assert {"test-unit", "test-integration"} <= set(command)
    selected = options["env"]["TEST_PATHS"].split()
    assert guard in selected
    assert not any("test_synth" in path for path in selected)


@pytest.mark.parametrize("component, guard", [
    ("metric-panel", "metric-panel-option"),
    ("run-time-series-chart", "run-time-series-option"),
])
def test_focused_chart_change_executes_its_side_effect_importer(monkeypatch, real_graphs, component, guard):
    source = f"frontend/src/components/charts/{component}.tsx"
    monkeypatch.setattr(sys, "stdin", io.StringIO(source + "\n"))
    monkeypatch.setattr(test_changed, "frontend_graph", lambda: real_graphs[1])
    commands = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: commands.append(command) or 0)

    assert test_changed.main(["--paths-from-stdin"]) == 0
    assert commands[0][:2] == ["make", "test-frontend"]
    assert f"src/components/charts/__tests__/{guard}.test.tsx" in commands[0][2]


@pytest.mark.parametrize("path, expected_lane", [
    ("backend/tests/test_deleted.py", "ci-backend-unit"),
    ("frontend/src/__tests__/deleted.test.ts", "ci-frontend-test"),
    ("frontend/src/unmapped.ts", "ci-frontend-test"),
])
def test_missing_or_unmapped_inputs_execute_the_owning_lane(monkeypatch, real_graphs, path, expected_lane):
    monkeypatch.setattr(test_changed, "backend_graph", lambda: real_graphs[0])
    monkeypatch.setattr(test_changed, "frontend_graph", lambda: real_graphs[1])
    commands = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: commands.append(command) or 0)

    assert test_changed.gate([path], False) == 0
    assert expected_lane in commands[0]


@pytest.mark.parametrize("path, guard", [
    ("frontend/src/lib/numeric-extent.ts", "src/lib/__tests__/numeric-extent.test.ts"),
    ("frontend/src/components/charts/metric-panel.tsx", "src/components/charts/__tests__/metric-panel.test.tsx"),
    ("frontend/src/features/experiments/lib/results-display.ts", "src/features/experiments/__tests__/study-results-matrix.test.tsx"),
])
def test_shared_export_inputs_gate_selected_consumers_before_full_main_validation(
    monkeypatch, real_graphs, path, guard
):
    monkeypatch.setattr(test_changed, "frontend_graph", lambda: real_graphs[1])
    commands = []
    monkeypatch.setattr(
        test_changed, "run", lambda command, **kwargs: commands.append((command, kwargs)) or 0
    )

    assert test_changed.gate([path], False) == 0
    command, options = commands[0]
    assert {"ci-frontend-static", "test-frontend", "test-integration"} <= set(command)
    assert guard in options["env"]["FRONTEND_TEST_PATHS"].split()
    lanes, _ = test_changed.classify_paths([path])
    assert {"ci-export-containment", "ci-frontend"} <= set(lanes.make_targets().split())
