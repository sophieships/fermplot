"""Contract tests for the impact-selected inner loop (scripts/test_changed.py)."""

import importlib.util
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
    "tests.conftest": {"app.main"},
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


def test_shared_fixtures_and_non_python_inputs_fail_open():
    for path in (
        "backend/tests/conftest.py",
        "backend/tests/factories/run_discovery.py",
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
        'app.services.selector': set(),
        'tests.selector_fixtures': {'app.services.selector'},
        'tests.test_selected': {'tests.selector_fixtures'},
    }
    assert test_changed.select_backend_tests(
        ['backend/app/services/selector.py'], graph
    ) == (['backend/tests/test_selected.py'], False)
    imports = test_changed.imported_modules(REPO_ROOT / 'backend/tests/test_retained_measurements.py')
    assert 'tests.scientific_read_fixtures' in imports


def test_an_unmapped_application_change_runs_the_owning_lane():
    assert test_changed.select_backend_tests(
        ['backend/app/services/unmapped.py', 'backend/app/core/units.py'], GRAPH
    ) == ([], True)


@pytest.mark.parametrize("integration_exit", [0, 1, 5])
def test_focused_integration_command_does_not_append_the_suite(monkeypatch, integration_exit):
    import io
    import subprocess

    monkeypatch.setattr(sys, 'stdin', io.StringIO('backend/tests/test_scientific_regression.py\n'))
    commands = []

    def capture(command, *, cwd, env):
        commands.append(command)
        return 5 if command[:3] == ['uv', 'run', 'pytest'] else integration_exit

    monkeypatch.setattr(test_changed, 'run', capture)
    assert test_changed.main(['--paths-from-stdin']) == integration_exit
    assert commands[-1] == [
        'make', 'test-integration', 'TEST_PATHS=tests/test_scientific_regression.py'
    ]
    dry_run = subprocess.run(
        ['make', '-n', *commands[-1][1:]], cwd=REPO_ROOT, check=True, text=True,
        capture_output=True,
    ).stdout
    pytest_command = next(line for line in dry_run.splitlines() if 'uv run pytest ' in line)
    assert ' tests ' not in pytest_command
    assert 'tests/test_scientific_regression.py' in pytest_command
    assert 'report verify' not in dry_run
    assert 'Partial integration evidence' in dry_run


def test_relative_helper_imports_reach_the_application(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    package = backend / "tests"
    package.mkdir(parents=True)
    (package / "test_relative.py").write_text("from . import helper\n")
    (package / "helper.py").write_text("from app.services import selector\n")
    monkeypatch.setattr(test_changed, "BACKEND", backend)
    graph = test_changed.backend_graph()
    assert "app.services.selector" in test_changed.closure(graph, "tests.test_relative")
