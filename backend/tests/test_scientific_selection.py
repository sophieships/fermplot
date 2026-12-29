"""The bounded gate runs the scientific regression for a diff that can change a baseline."""

import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import test_changed  # noqa: E402
import test_sets  # noqa: E402

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

SCIENTIFIC_REGRESSION = "backend/tests/test_scientific_regression.py"


@pytest.mark.parametrize(
    "path",
    [
        "backend/tests/test_scientific_methods.py",
        "docs/scientific-methods.md",
        "backend/app/services/scientific_methods.py",
        "backend/scripts/gf07.py",
    ],
)
def test_gf07_changes_run_the_worked_example(cached_backend_graph, path):
    _, selected, *_ = test_changed.gate_plan([path], cached_backend_graph(), {})

    assert "backend/tests/test_scientific_methods.py" in selected


def _over_the_cap():
    return {
        "app.core.units": set(),
        **{f"tests.test_case_{i}": {"app.core.units"} for i in range(31)},
    }


@pytest.mark.parametrize(
    ("path", "selection_graph"),
    [
        ("backend/app/services/scientific_methods.py", _over_the_cap()),
        ("backend/app/services/retained_execution.py", _over_the_cap()),
        ("backend/app/services/balance/retained/resolve.py", _over_the_cap()),
        ("backend/tests/fixtures/scientific_regression/profile.json", {}),
        ("backend/app/db/corpus/loader.py", _over_the_cap()),
        ("backend/sample-data/v3/company_history_preview/manifest.jsonl", {}),
    ],
)
def test_a_scientific_input_change_runs_the_scientific_regression_beyond_the_cap(
    path, selection_graph
):
    _, selected, *_ = test_changed.gate_plan([path], selection_graph, {})

    assert {SCIENTIFIC_REGRESSION, "backend/tests/test_study_effects_nist.py"} <= set(selected)


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/channel_fetch.py",
        "backend/app/services/retained_snapshot.py",
        "backend/app/services/retained_channels.py",
        "backend/app/services/acquisitions.py",
        "backend/app/services/channel_cells.py",
        "backend/app/services/clock_alignment.py",
        "backend/app/services/catalogue_readiness.py",
        "backend/app/services/retained_windows.py",
        "backend/app/services/unit_conversion.py",
        "backend/app/core/exact_ratio.py",
    ],
)
def test_a_module_the_resolver_or_evaluator_imports_runs_the_scientific_regression(
    cached_backend_graph, path
):
    _, selected, *_ = test_changed.gate_plan([path], cached_backend_graph(), {})

    assert SCIENTIFIC_REGRESSION in selected


HAND_KEPT_LIST = (
    "backend/app/core/exact_ratio.py",
    "backend/app/db/corpus/",
    "backend/app/schemas/scientific_specs.py",
    "backend/app/services/growth_window.py",
    "backend/app/services/scientific_",
    "backend/app/services/retained_execution.py",
    "backend/app/services/unit_conversion.py",
    "backend/app/services/unit_resolution.py",
    "backend/tests/fixtures/scientific_regression/",
    "backend/tests/scientific_regression/",
    "backend/sample-data/",
)


def test_every_file_the_hand_kept_list_selected_still_runs_the_scientific_regression(
    monkeypatch, cached_backend_graph
):
    graph = cached_backend_graph()
    modules = test_sets.scientific_modules(graph)
    monkeypatch.setattr(test_sets, "scientific_modules", lambda _graph: modules)
    monkeypatch.setattr(test_sets, "_marked_backend_tests", cache(test_sets._marked_backend_tests))
    tracked = subprocess.run(
        ["git", "ls-files", "backend/app", "backend/tests", "backend/sample-data"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    listed = [path for path in tracked if path.startswith(HAND_KEPT_LIST)]

    assert len(listed) > 20
    assert [
        path
        for path in listed
        if SCIENTIFIC_REGRESSION not in test_changed.reference_backend_tests([path], graph)
    ] == []


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/boards.py",
        "backend/app/api/endpoints/upload.py",
        "backend/app/api/endpoints/runs.py",
    ],
)
def test_a_module_neither_imports_leaves_the_scientific_regression_to_the_import_graph(
    cached_backend_graph, path
):
    _, selected, *_ = test_changed.gate_plan([path], cached_backend_graph(), {})

    assert SCIENTIFIC_REGRESSION not in selected


SCORING_TESTS = [
    "backend/tests/test_analysis_scoring.py",
    "backend/tests/test_analysis_scoring_campaigns.py",
    "backend/tests/test_synth_analysis_scoring.py",
]


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/services/balance/evaluator/bounds.py",
        "backend/app/services/balance/evaluator/methods.py",
        "backend/app/services/balance/evaluator/specific_rates.py",
        "backend/app/services/balance/kernel/balance.py",
        "backend/app/services/growth_window.py",
        "backend/app/services/scientific_methods.py",
        "backend/scripts/analysis_scoring/quantities.py",
        "backend/scripts/analysis_scoring/tolerances.json",
    ],
)
def test_scoring_changes_select_scoring_tests(cached_backend_graph, path):
    _, selected, *_ = test_changed.gate_plan([path], cached_backend_graph(), {})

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
def test_a_change_the_harness_cannot_reach_through_a_service_does_not_run_it(
    cached_backend_graph, path
):
    _, selected, *_ = test_changed.gate_plan([path], cached_backend_graph(), {})

    assert "backend/tests/test_synth_analysis_scoring.py" not in selected
