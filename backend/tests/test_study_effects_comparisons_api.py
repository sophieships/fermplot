"""Comparison adjustments and refusals over HTTP."""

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


@pytest.mark.parametrize(
    ("study", "outcome"),
    [(("numeric-eight", "maximize"), "fitted"), (("numeric-nine", "maximize"), "refused")],
    indirect=["study"],
)
def test_quadratic_comparison_budget_applies_to_each_response(study, outcome, monkeypatch):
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
    add_other_response(study, study.experiment_id, primary=False)
    refresh_effects_values(study, [3.0 + i // 2 + i % 2 for i in range(len(study.run_ids))])
    study.refresh(study.run_ids, "Other response")

    if outcome == "refused":

        def unexpected_integration(*args, **kwargs):
            pytest.fail("The over-budget response began fallback integration.")

        monkeypatch.setattr(
            study_effects_critical_values, "_integrated_critical", unexpected_integration
        )

    read = study.client.get(study.root + "/effects")

    assert read.status_code == 200, read.text
    peak, other = read.json()["responses"]
    assert (peak["label"], peak["outcome"]) == ("Peak", outcome)
    assert (other["label"], other["outcome"]) == ("Other response", "fitted")
    if outcome == "refused":
        assert peak["refusal"]["reason"] == "comparison_family_too_large"
        assert peak["refusal"]["factors"] == ["Dose"]
    else:
        assert peak["fit"]["effects"][0]["adjustment"] == "hsu"
