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


def test_module_names_follow_backend_layout():
    assert test_changed.module_name(REPO_ROOT / "backend/app/db/bulk.py") == "app.db.bulk"
    assert test_changed.module_name(REPO_ROOT / "backend/app/db/__init__.py") == "app.db"
    assert test_changed.module_name(REPO_ROOT / "backend/tests/test_bulk.py") == "tests.test_bulk"
    assert test_changed.module_name(REPO_ROOT / "backend/pyproject.toml") is None
    assert test_changed.module_name(REPO_ROOT / "frontend/src/x.ts") is None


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


def test_real_frontend_graph_resolves_alias_and_relative_imports():
    graph = test_changed.frontend_graph()

    tests, fail_open = test_changed.select_frontend_tests(["frontend/src/lib/units.ts"], graph)

    assert fail_open is False
    assert "frontend/src/lib/__tests__/units.test.ts" in tests
    assert any(edge.startswith("frontend/src/") for edge in graph["frontend/src/lib/__tests__/units.test.ts"])


def test_application_changes_reach_tests_through_shared_helpers():
    graph = {
        "app.services.selector": set(),
        "tests.selector_fixtures": {"app.services.selector"},
        "tests.test_selected": {"tests.selector_fixtures"},
    }

    tests, fail_open = test_changed.select_backend_tests(["backend/app/services/selector.py"], graph)

    assert (tests, fail_open) == (["backend/tests/test_selected.py"], False)


def test_relative_helper_imports_reach_the_application(tmp_path, monkeypatch):
    package = tmp_path / "backend" / "tests"
    package.mkdir(parents=True)
    (package / "test_relative.py").write_text("from . import helper\n")
    (package / "helper.py").write_text("from app.services import selector\n")
    monkeypatch.setattr(test_changed, "BACKEND", tmp_path / "backend")

    graph = test_changed.backend_graph()

    assert "app.services.selector" in test_changed.closure(graph, "tests.test_relative")


def test_an_unmapped_application_change_runs_the_owning_lane():
    tests, fail_open = test_changed.select_backend_tests(
        ["backend/app/services/unmapped.py", "backend/app/core/units.py"], GRAPH
    )

    assert (tests, fail_open) == ([], True)


@pytest.mark.parametrize("integration_exit", [0, 2])
def test_an_integration_only_selection_returns_the_integration_result(monkeypatch, integration_exit):
    monkeypatch.setattr(sys, "stdin", io.StringIO("backend/tests/test_scientific_regression.py\n"))
    commands = []

    def fake_run(command, *, cwd, env):
        commands.append(command)
        # pytest exits 5 when the unit selection is empty; make exits 2 when a recipe fails.
        return 5 if command[:3] == ["uv", "run", "pytest"] else integration_exit

    monkeypatch.setattr(test_changed, "run", fake_run)

    assert test_changed.main(["--paths-from-stdin"]) == integration_exit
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
        "backend/tests/conftest.py",
        "backend/uv.lock",
        "frontend/bun.lock",
        ".github/workflows/ci.yml",
        "scripts/ci_gate.py",
        "backend/app/workers/response_supervisor.py",
        "backend/app/services/scientific_methods.py",
        "brand-new-toolchain.toml",
    ],
)
def test_a_sensitive_or_unknown_path_runs_its_full_lanes_before_merge(path):
    assert _cli("--mode", paths=[path]).stdout.strip() == "mode=full"


def test_an_ordinary_change_runs_the_fast_gate_with_the_core_set():
    paths = ["backend/app/services/boards.py", "frontend/src/components/ui/button.tsx"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--gate", "--dry-run", paths=paths).stderr
    assert "fast gate" in plan
    for lane in ("ci-backend-docstyle", "test-unit", "test-integration", "ci-frontend-static"):
        assert lane in plan.split()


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
