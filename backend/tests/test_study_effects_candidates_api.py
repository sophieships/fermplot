"""Confirmation candidates and response limits from retained experiment results."""

import pytest

from tests.analysis_plan_fixtures import (
    StudyCase,
    add_other_response,
)
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, _revise
from tests.test_study_effects_prediction_api import _effects, _prediction

pytestmark = pytest.mark.integration

# Both responses hold the same peaks, so a limit on one bounds the search for the other.
LIMITED = StudyCase("replicated-quadratic", "maximize", (12, 14, 14, 16, 12, 14), other=True)
QUADRATIC = {**EMPTY, "effects_model": "full_quadratic"}


@pytest.mark.reference
@pytest.mark.parametrize("study", [("blocked-composite", "maximize", "E2")], indirect=True)
def test_candidate_range_judges_each_block_even_when_the_average_fits(study):
    lower, upper = 5.46, 6.4
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    saved = _revise(
        study.client,
        study.experiment_id,
        {**EMPTY, "response_limits": [{"response_id": peak, "lower": lower, "upper": upper}]},
    )
    assert saved.status_code == 200, saved.text
    effects = _effects(study)
    early, late = effects["responses"][0]["fit"]["candidates"]
    average = _prediction(study, effects, early["natural"])
    assert average["prediction"]["estimate"] == pytest.approx(5.660886, abs=1e-6)
    assert average["prediction"]["prediction"] is average["prediction"]["one_sided"] is None
    assert average["limit"]["verdict"] == "unknown"
    assert average["limit"]["bounds"] is None
    for candidate, block, verdict in [(early, "early", "fail"), (late, "late", "pass")]:
        prediction = candidate["prediction"]
        [limit] = candidate["limits"]
        assert prediction["block"] == block
        assert limit["prediction"] == prediction
        named = _prediction(study, effects, candidate["natural"], block=block)
        assert limit["verdict"] == named["limit"]["verdict"] == verdict
        assert limit["bounds"] == pytest.approx(named["limit"]["bounds"])
        assert prediction["support"]["leverage"] == pytest.approx(
            named["prediction"]["support"]["leverage"]
        )
        if verdict == "pass":
            low, high = limit["bounds"]
            assert lower < low < high < upper
        else:
            assert limit["bounds"][1] < lower


@pytest.mark.parametrize("study", [LIMITED], indirect=True)
def test_revising_another_responses_limit_captures_the_old_search(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = _versions(study.client, study.experiment_id)["Other response"]["id"]

    def revise(upper):
        return _revise(
            study.client,
            study.experiment_id,
            {
                **EMPTY,
                "constrain_candidates": True,
                "effects_model": "full_quadratic",
                "response_limits": [{"response_id": other, "upper": upper}],
            },
        )

    def read_peak():
        result = study.client.get(study.root + "/effects", params={"response_ids": peak})
        assert result.status_code == 200, result.text
        [response] = result.json()["responses"]
        return response

    saved = revise(2)
    assert saved.status_code == 200, saved.text

    before = read_peak()
    assert not before["fit"].get("candidates")
    assert before["fit"]["candidate_refusal"]["reason"] == "no_feasible_setting"
    saved = revise(20)
    assert saved.status_code == 200, saved.text
    after = read_peak()
    [candidate] = after["fit"]["candidates"]
    assert candidate["limits"][0]["verdict"] == "pass"
    assert after["inputs_digest"] != before["inputs_digest"]

    revision = study.client.get(study.root + "/analysis-plan").json()["current"]
    assert set(revision["effects_captures"]) == {peak, other}
    assert set(revision["results_evidence"]) == {other}
    capture = study.client.get(
        study.root + f"/effects/captures/{revision['effects_captures'][peak]}"
    )
    assert capture.status_code == 200, capture.text
    assert capture.json()["response"] == before


@pytest.mark.parametrize("study", [LIMITED], indirect=True)
def test_candidate_search_can_require_a_second_response_to_pass(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = _versions(study.client, study.experiment_id)["Other response"]["id"]
    limits = {**QUADRATIC, "response_limits": [{"response_id": other, "upper": 18}]}
    saved = _revise(study.client, study.experiment_id, limits)
    assert saved.status_code == 200, saved.text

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
    assert limit["bounds"][1] == pytest.approx(18, abs=1e-6)
    assert constrained["prediction"]["estimate"] < unconstrained["prediction"]["estimate"]


@pytest.mark.parametrize(
    ("study", "refresh_limit", "verdict", "reason"),
    [
        (("box-behnken", "maximize", "F"), False, "unknown", "limited_response_not_fitted"),
        (LIMITED, True, "fail", "no_feasible_setting"),
    ],
    indirect=["study"],
    ids=["unfitted-limit", "infeasible-limit"],
)
def test_limited_search_explains_why_it_found_no_candidate(study, refresh_limit, verdict, reason):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    if refresh_limit:
        other = _versions(study.client, study.experiment_id)["Other response"]["id"]
    else:
        other = add_other_response(study, study.experiment_id, primary=False)
    limits = {**QUADRATIC, "response_limits": [{"response_id": other, "upper": 2}]}
    saved = _revise(study.client, study.experiment_id, limits)
    assert saved.status_code == 200, saved.text

    def read_fit():
        result = study.client.get(study.root + "/effects", params={"response_ids": peak})
        assert result.status_code == 200, result.text
        [response] = result.json()["responses"]
        assert response["outcome"] == "fitted"
        return response["fit"]

    [candidate] = read_fit()["candidates"]
    assert candidate["limits"][0]["verdict"] == verdict
    saved = _revise(study.client, study.experiment_id, {**limits, "constrain_candidates": True})
    assert saved.status_code == 200, saved.text

    fit = read_fit()
    assert not fit.get("candidates")
    assert fit["candidate_refusal"] == {
        "reason": reason,
        "response_labels": ["Other response"],
        **({"response_runs_per_unit": [[1, 1]]} if refresh_limit else {}),
        "limited_response_ids": [str(other)],
    }


@pytest.mark.parametrize("study", [("box-behnken", "maximize", "F")], indirect=True)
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
