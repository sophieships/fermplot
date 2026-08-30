"""Contract tests for the impact-selected inner loop (scripts/test_changed.py)."""

import importlib.util
import sys
from pathlib import Path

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
