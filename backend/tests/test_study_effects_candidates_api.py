"""Confirmation candidates and response limits from retained experiment results."""

import pytest

from tests.analysis_plan_fixtures import add_other_response, refresh_effects_reference
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, _revise

pytestmark = pytest.mark.integration


@pytest.mark.core
@pytest.mark.parametrize("study", [("box-behnken", "maximize")], indirect=True)
def test_candidate_limit_uses_the_prediction_bounds(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = add_other_response(study, study.experiment_id, primary=False)
    saved = _revise(
        study.client,
        study.experiment_id,
        {
            **EMPTY,
            "response_limits": [
                {"response_id": peak, "lower": 6, "upper": 7},
                {"response_id": other, "upper": 2},
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "F")

    result = study.client.get(study.root + "/effects", params={"response_ids": peak})
    assert result.status_code == 200, result.text
    [response] = result.json()["responses"]
    fit = response["fit"]
    [candidate] = fit["candidates"]
    names = ["A", "B", "C"]
    assert [float(candidate["natural"][factor]) for factor in names] == pytest.approx(
        [3.1044, 1.5000, 6.0518], abs=1e-4
    )
    assert [candidate["coded"][factor] for factor in names] == pytest.approx(
        [0.887968, 0.638903, 0.959097], abs=1e-6
    )
    assert candidate["prediction"]["support"]["message"] == (
        "Within tested ranges. Combination untested."
    )
    assert fit["supported_region"]["tested_ranges"] == {name: [-1, 1] for name in names}
    assert fit["supported_region"]["max_leverage"] == pytest.approx(0.75, abs=1e-6)
    limits = {limit["response_id"]: limit for limit in candidate["limits"]}
    limit, missing = limits[peak], limits[other]
    assert limit["verdict"] == "pass"
    assert (
        limit["bounds"]
        == limit["prediction"]["prediction"]
        == candidate["prediction"]["prediction"]
    )
    assert missing["verdict"] == "unknown"
    assert missing["reason"] == "responses_not_current"
    assert missing["prediction"] is None


@pytest.mark.parametrize("study", [("box-behnken", "maximize")], indirect=True)
def test_revising_another_responses_limit_captures_the_old_candidate(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = add_other_response(study, study.experiment_id, primary=False)

    def revise(upper):
        return _revise(
            study.client,
            study.experiment_id,
            {**EMPTY, "response_limits": [{"response_id": other, "upper": upper}]},
        )

    def read_peak():
        result = study.client.get(study.root + "/effects", params={"response_ids": peak})
        assert result.status_code == 200, result.text
        [response] = result.json()["responses"]
        return response

    saved = revise(6)
    assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "F")
    study.refresh(study.run_ids, "Other response")

    before = read_peak()
    assert before["fit"]["candidates"][0]["limits"][0]["verdict"] == "fail"
    saved = revise(7)
    assert saved.status_code == 200, saved.text
    after = read_peak()
    assert after["fit"]["candidates"][0]["limits"][0]["verdict"] == "pass"
    assert after["inputs_digest"] != before["inputs_digest"]

    revision = study.client.get(study.root + "/analysis-plan").json()["current"]
    assert set(revision["effects_captures"]) == {peak, other}
    assert set(revision["results_evidence"]) == {other}
    capture = study.client.get(
        study.root + f"/effects/captures/{revision['effects_captures'][peak]}"
    )
    assert capture.status_code == 200, capture.text
    retained = capture.json()["response"]
    assert retained["inputs_digest"] == before["inputs_digest"]
    assert retained["fit"]["candidates"][0]["limits"][0]["verdict"] == "fail"
    assert retained["fit"]["candidates"][0]["limits"][0]["upper"] == 6


@pytest.mark.parametrize("study", [("box-behnken", "maximize")], indirect=True)
def test_candidate_search_can_require_a_second_response_to_pass(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = add_other_response(study, study.experiment_id, primary=False)
    limits = {**EMPTY, "response_limits": [{"response_id": other, "upper": 6.5}]}
    saved = _revise(study.client, study.experiment_id, limits)
    assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "F")
    study.refresh(study.run_ids, "Other response")

    def candidate():
        result = study.client.get(study.root + "/effects", params={"response_ids": peak})
        assert result.status_code == 200, result.text
        [row] = result.json()["responses"][0]["fit"]["candidates"]
        return row

    unconstrained = candidate()
    assert unconstrained["limits"][0]["verdict"] != "pass"
    saved = _revise(study.client, study.experiment_id, {**limits, "constrain_candidates": True})
    assert saved.status_code == 200, saved.text

    constrained = candidate()
    [limit] = constrained["limits"]
    assert limit["verdict"] == "pass"
    assert limit["bounds"][1] == pytest.approx(6.5, abs=1e-6)
    assert constrained["prediction"]["estimate"] < unconstrained["prediction"]["estimate"]


@pytest.mark.parametrize("study", [("blocked-composite", "maximize")], indirect=True)
def test_block_spread_warns_in_response_units_and_as_a_noise_multiple(study):
    refresh_effects_reference(study, "E2")

    fit = study.effects()["fit"]

    assert "blocks_differ" in fit["warnings"]
    assert fit["blocks_differ"]["difference"] == pytest.approx(0.8166, abs=1e-4)
    assert fit["blocks_differ"]["residual_sd_multiple"] == pytest.approx(13.3, abs=0.05)
