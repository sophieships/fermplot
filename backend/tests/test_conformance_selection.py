"""The bounded gate runs the conformance modules that pin a changed route, and all of them over the cap."""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import test_changed  # noqa: E402
import test_sets  # noqa: E402

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

CONFORMANCE = "backend/tests/contract_conformance/"


def _conformance(selected):
    return [test for test in selected if test.startswith(CONFORMANCE)]


@pytest.mark.parametrize("helper", ["_harness.py", "conftest.py"])
def test_a_shared_helper_change_runs_every_conformance_module(helper):
    _, selected, *_ = test_changed.gate_plan([CONFORMANCE + helper], {}, {})

    assert _conformance(selected) == sorted(
        CONFORMANCE + path.name for path in (REPO_ROOT / CONFORMANCE).glob("test_*.py")
    )


def test_every_conformance_module_except_the_registry_has_a_route_tag():
    tags = test_sets._conformance_tags()

    assert {path for path, covered in tags.items() if not covered} == {
        CONFORMANCE + "test_registry.py"
    }


def test_a_missing_case_file_preserves_the_tags_from_the_remaining_imports(tmp_path, monkeypatch):
    directory = tmp_path / CONFORMANCE
    directory.mkdir(parents=True)
    (directory / "_run_cases.py").write_text('PATH = "/api/runs"\n')
    (directory / "test_example.py").write_text(
        "from tests.contract_conformance._missing_cases import CASES\n"
        "import tests.contract_conformance._run_cases as runs\n"
    )
    monkeypatch.setattr(test_sets, "CONFORMANCE", directory)
    monkeypatch.setattr(test_sets, "REPO_ROOT", tmp_path)

    assert test_sets._conformance_tags()[CONFORMANCE + "test_example.py"] == {"runs"}


def test_a_route_helper_change_runs_the_conformance_pins_for_its_route(cached_backend_graph):
    _, selected, _, notes, *_ = test_changed.gate_plan(
        ["backend/app/api/run_discovery.py"], cached_backend_graph(), {}
    )

    assert any("exceed the cap" in note for note in notes)
    assert CONFORMANCE + "test_run_solutions.py" in selected
    assert CONFORMANCE + "test_runs.py" in selected
    assert CONFORMANCE + "test_mappings_ingestion.py" not in selected


def test_the_routes_a_pull_request_retypes_run_the_pins_that_xpassed(cached_backend_graph):
    paths = [
        "backend/app/api/endpoints/ingestion.py",
        "backend/app/api/run_discovery.py",
        "backend/app/services/run_discovery.py",
        "backend/tests/test_run_discovery.py",
        "docs/contracts/fixtures/golden/openapi.json",
    ]
    _, selected, *_ = test_changed.gate_plan(paths, cached_backend_graph(), {})

    assert {CONFORMANCE + "test_runs.py", CONFORMANCE + "test_mappings_ingestion.py"} <= set(
        selected
    )


def test_an_upload_route_change_runs_its_conformance_pins(cached_backend_graph):
    _, selected, *_ = test_changed.gate_plan(
        ["backend/app/api/endpoints/upload.py"], cached_backend_graph(), {}
    )

    assert _conformance(selected) == [CONFORMANCE + "test_upload.py"]


@pytest.mark.parametrize(
    ("endpoint", "module"),
    [
        ("vessels", "test_vessels.py"),
        ("balance_methods", "test_balance_methods.py"),
        ("analysis_choices", "test_analysis_choices.py"),
        ("run_calibrations", "test_run_calibrations.py"),
    ],
)
def test_pins_named_in_a_decorator_or_a_shared_case_file_are_selected(
    cached_backend_graph, endpoint, module
):
    _, selected, *_ = test_changed.gate_plan(
        [f"backend/app/api/endpoints/{endpoint}.py"], cached_backend_graph(), {}
    )

    assert CONFORMANCE + module in selected


def test_a_module_every_route_imports_runs_every_conformance_module_and_says_why(
    cached_backend_graph,
):
    _, selected, _, notes, *_ = test_changed.gate_plan(
        ["backend/app/api/command_routes.py"], cached_backend_graph(), {}
    )

    assert _conformance(selected) == sorted(
        str(path.relative_to(REPO_ROOT)) for path in (REPO_ROOT / CONFORMANCE).glob("test_*.py")
    )
    assert any(
        "conformance modules cover the changed routes, over the cap" in note for note in notes
    )


def test_a_change_no_route_reaches_runs_no_conformance_module(cached_backend_graph):
    _, selected, _, notes, *_ = test_changed.gate_plan(
        ["backend/scripts/gf07.py"], cached_backend_graph(), {}
    )

    assert _conformance(selected) == []
    assert not any("conformance" in note for note in notes)
