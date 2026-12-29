"""The bounded gate runs the backend tests that load a changed root script or script directory."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import test_sets

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]


def test_a_module_in_a_script_directory_selects_the_tests_that_load_the_directory():
    selected = test_sets.script_tests(["scripts/layout_skeleton/skeleton_times.py"])

    assert "backend/tests/test_layout_skeleton.py" in selected
    assert "backend/tests/test_layout_skeleton_non_ascii.py" in selected


def test_a_root_script_still_selects_the_tests_that_name_its_file():
    assert "backend/tests/test_pack_ambr_station.py" in test_sets.script_tests(
        ["scripts/pack_ambr_station.py"]
    )


@pytest.mark.parametrize(
    "script",
    ["alpha-deploy", "deploy-lock", "deploy", "detached", "stale-images", "undo-migration"],
)
def test_a_script_copied_into_the_release_fixture_selects_its_consumers(script):
    selected = test_sets.script_tests([f"scripts/ops/{script}.sh"])

    assert "backend/tests/test_ops_alpha_deploy.py" in selected
    assert "backend/tests/test_ops_alpha_registry_transition.py" in selected
    assert "backend/tests/test_ops_deploy_lock.py" in selected


def test_a_marked_tooling_test_imports_no_application_code(cached_backend_graph):
    graph = cached_backend_graph()
    tests = {
        name
        for path in test_sets.tooling_backend_tests()
        for name in [path.removeprefix("backend/").removesuffix(".py").replace("/", ".")]
    }

    # The compose check names the worker module inside its sample files and never runs it.
    assert {
        name for name in tests if any(module.split(".")[0] == "app" for module in graph[name])
    } == {"tests.test_worker_compose_check"}


@pytest.mark.parametrize("helper", ["check_session_commits", "backend_import_graph"])
def test_a_shared_checker_selects_the_tests_of_both_importers(helper):
    selected = test_sets.script_tests([f"scripts/{helper}.py"])

    assert "backend/tests/test_fake_db_doubles_check.py" in selected
    assert "backend/tests/test_http_exception_check.py" in selected


@pytest.mark.parametrize("helper", ["backend_import_graph", "ci_changed", "test_sets"])
def test_a_gate_helper_selects_tests_that_load_the_selector_by_path_or_import(helper):
    selected = test_sets.script_tests([f"scripts/{helper}.py"])

    assert "backend/tests/test_conflict_marker_check.py" in selected
    assert "backend/tests/test_doc_style_check.py" in selected
    assert "backend/tests/test_conformance_selection.py" in selected
