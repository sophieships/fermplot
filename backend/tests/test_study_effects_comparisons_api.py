"""Comparison adjustments and refusals over HTTP."""

import math
from collections import Counter

import pytest

from app.services import study_effects_critical_values
from tests.analysis_plan_fixtures import add_other_response, refresh_effects_values
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", [("wide-categorical", "maximize")], indirect=True)
def test_forty_categorical_levels_are_compared_with_the_best(study):
    refresh_effects_values(study, [3.0 + i // 2 / 40 + i % 2 / 8 for i in range(80)])

    read = study.client.get(study.root + "/effects")

    assert read.status_code == 200, read.text
    (response,) = read.json()["responses"]
    assert response["outcome"] == "fitted"
    assert Counter(point["levels"][0] for point in response["fit"]["design_points"]) == {
        f"Level {i:02}": 2 for i in range(40)
    }
    assert response["fit"]["best_levels"] == {"Dose": "Level 39"}
    assert len(response["fit"]["effects"]) == 40
    assert all(row["adjustment"] == "hsu" for row in response["fit"]["effects"])


@pytest.mark.parametrize("study", [("blocked-categorical", "maximize")], indirect=True)
def test_unbalanced_blocked_comparisons_fit_after_losing_one_unit(study):
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])

    fit = study.effects()["fit"]

    assert Counter(point["block"] for point in fit["design_points"]) == {"B1": 23, "B2": 24}
    assert {row["level"] for row in fit["effects"] if row["adjustment"] == "hsu"} == {
        f"Level {i:02}" for i in range(12)
    }


def _choose_quadratic(study):
    (dose,) = study.client.get(study.root + "/factors").json()["factors"]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "factor_codings": [{"factor_id": dose["id"], "coding": "number"}],
            }
        },
    )


@pytest.mark.parametrize("study", [("numeric-nine", "maximize")], indirect=True)
def test_nine_quadratic_levels_are_compared_with_the_best(study):
    _choose_quadratic(study)
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])

    fit = study.effects()["fit"]

    assert {row["level"] for row in fit["effects"] if row["adjustment"] == "hsu"} == {
        "0",
        "1",
        "4",
        "9",
        "16",
        "25",
        "36",
        "49",
        "64",
    }


@pytest.mark.parametrize("study", [("numeric-budget", "maximize")], indirect=True)
def test_quadratic_comparison_budget_applies_to_each_response(study, monkeypatch):
    _choose_quadratic(study)
    add_other_response(study, study.experiment_id, primary=False)
    refresh_effects_values(study, [3.0 + math.sin(i) / 2 for i in range(len(study.run_ids))])
    study.refresh(study.run_ids, "Other response")

    def unexpected_simulation(*args, **kwargs):
        pytest.fail("The over-budget response began fallback simulation.")

    monkeypatch.setattr(study_effects_critical_values, "_simulation_chunks", unexpected_simulation)

    read = study.client.get(study.root + "/effects")

    assert read.status_code == 200, read.text
    peak, other = read.json()["responses"]
    assert (peak["label"], peak["outcome"]) == ("Peak", "refused")
    assert (other["label"], other["outcome"]) == ("Other response", "fitted")
    assert peak["refusal"]["reason"] == "comparison_family_too_large"
    assert peak["refusal"]["factors"] == ["Dose"]
