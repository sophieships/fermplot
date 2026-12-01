"""The bounded gate runs the conformance modules that pin a changed route, and all of them over the cap."""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import test_changed  # noqa: E402

CONFORMANCE = "backend/tests/contract_conformance/"


def _conformance(selected):
    return [test for test in selected if test.startswith(CONFORMANCE)]


def test_a_route_helper_change_runs_the_conformance_pins_for_its_route(cached_backend_graph):
    _, selected, _, notes, _ = test_changed.gate_plan(
        ["backend/app/api/run_discovery.py"], cached_backend_graph(), {}
    )

    assert any("exceed the cap" in note for note in notes)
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


def test_an_upload_route_change_runs_the_pins_of_every_route_that_imports_it(cached_backend_graph):
    _, selected, _, notes, _ = test_changed.gate_plan(
        ["backend/app/api/endpoints/upload.py"], cached_backend_graph(), {}
    )

    assert _conformance(selected) == [
        CONFORMANCE + "test_curation.py",
        CONFORMANCE + "test_mappings_ingestion.py",
        CONFORMANCE + "test_run_volumes.py",
        CONFORMANCE + "test_runs.py",
        CONFORMANCE + "test_upload.py",
        CONFORMANCE + "test_users_access.py",
    ]
    assert not any("conformance" in note for note in notes)


def test_a_module_every_route_imports_runs_every_conformance_module_and_says_why(
    cached_backend_graph,
):
    _, selected, _, notes, _ = test_changed.gate_plan(
        ["backend/app/api/command_routes.py"], cached_backend_graph(), {}
    )

    assert _conformance(selected) == sorted(
        str(path.relative_to(REPO_ROOT)) for path in (REPO_ROOT / CONFORMANCE).glob("test_*.py")
    )
    assert any("all" in note and "conformance modules" in note for note in notes)


def test_a_change_no_route_reaches_runs_no_conformance_module(cached_backend_graph):
    _, selected, _, notes, _ = test_changed.gate_plan(
        ["backend/scripts/validate_model_docstrings.py"], cached_backend_graph(), {}
    )

    assert _conformance(selected) == []
    assert not any("conformance" in note for note in notes)
