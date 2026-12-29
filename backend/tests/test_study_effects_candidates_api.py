"""Confirmation candidates and response limits from retained experiment results."""

import pytest

from tests.analysis_plan_fixtures import (
    add_other_response,
)
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, _revise
from tests.test_study_effects_prediction_api import _effects, _prediction

pytestmark = pytest.mark.integration


SHIFTED = 2**40
QUADRATIC_PEAKS = (2, 4, 4, 6, 2, 4)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("study", "offset"),
    [
        (
            ("replicated-quadratic", "maximize", tuple(offset + peak for peak in QUADRATIC_PEAKS)),
            offset,
        )
        for offset in (0, SHIFTED)
    ],
    indirect=["study"],
    ids=["unshifted", "shifted"],
)
def test_shifting_responses_and_limit_preserves_prediction_and_search(study, offset, subtests):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    for upper, verdict in ((6, "unknown"), (8.5, "unknown"), (12, "pass")):
        plan = {
            **EMPTY,
            "effects_model": "full_quadratic",
            "constrain_candidates": True,
            "response_limits": [{"response_id": peak, "upper": offset + upper}],
        }
        study.write("PUT", "/analysis-plan", {"document": plan})
        with subtests.test(upper=upper):
            _assert_shifted_limit(study, offset, upper, verdict)


def _assert_shifted_limit(study, offset, upper, verdict):
    effects = _effects(study)
    fit = effects["responses"][0]["fit"]
    assert fit["residual_sd"] == pytest.approx(1.4142135623730951)
    assert fit["residual_sum_of_squares"] == pytest.approx(6)
    center = _prediction(study, effects, {"Dose": "0"})
    assert center["prediction"]["estimate"] - offset == pytest.approx(5)
    limit = center["limit"]
    assert limit["verdict"] == verdict
    assert limit["bounds"] == pytest.approx([offset + 0.923855, offset + 9.076145], abs=1e-6)
    if upper == 6:
        assert not fit.get("candidates")
        assert fit["candidate_refusal"]["reason"] == "no_feasible_setting"
        return

    [candidate] = fit["candidates"]
    [at_candidate] = candidate["limits"]
    assert at_candidate["verdict"] == "pass"
    if verdict == "pass":
        assert candidate["coded"]["Dose"] == pytest.approx(0, abs=1e-12)
        assert at_candidate["bounds"] == limit["bounds"]
    else:
        # The equal boundary solutions favor the smaller setting after rounding inward.
        assert candidate["coded"]["Dose"] == pytest.approx(-0.451313, abs=3e-4)
        assert offset + upper - 0.001 < at_candidate["bounds"][1] < offset + upper


@pytest.mark.reference
@pytest.mark.parametrize("study", [("blocked-composite", "maximize", "E2")], indirect=True)
@pytest.mark.parametrize(
    ("lower", "upper", "first", "second"),
    [(5.46, 5.86, "fail", "fail"), (5.46, 6.4, "fail", "pass"), (5, 6.4, "pass", "pass")],
)
def test_candidate_range_judges_each_block_even_when_the_average_fits(
    study, lower, upper, first, second
):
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
    for candidate, block, verdict in [(early, "early", first), (late, "late", second)]:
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
        elif block == "early":
            assert limit["bounds"][1] < lower
        else:
            assert limit["bounds"][0] > upper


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


@pytest.mark.parametrize("study", [("box-behnken", "maximize", "F", True)], indirect=True)
@pytest.mark.parametrize(
    ("constrain", "upper", "verdicts", "reason"),
    [(False, 6, ["fail"], None), (True, 2, [], "no_feasible_setting")],
    ids=["candidate", "refusal"],
)
def test_revising_another_responses_limit_captures_the_old_search(
    study, constrain, upper, verdicts, reason
):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = _versions(study.client, study.experiment_id)["Other response"]["id"]

    def revise(upper):
        return _revise(
            study.client,
            study.experiment_id,
            {
                **EMPTY,
                "constrain_candidates": constrain,
                "response_limits": [{"response_id": other, "upper": upper}],
            },
        )

    def read_peak():
        result = study.client.get(study.root + "/effects", params={"response_ids": peak})
        assert result.status_code == 200, result.text
        [response] = result.json()["responses"]
        return response

    def limit_verdicts(fit):
        return [candidate["limits"][0]["verdict"] for candidate in fit.get("candidates", [])]

    saved = revise(upper)
    assert saved.status_code == 200, saved.text

    before = read_peak()
    assert limit_verdicts(before["fit"]) == verdicts
    assert before["fit"].get("candidate_refusal", {}).get("reason") == reason
    saved = revise(7)
    assert saved.status_code == 200, saved.text
    after = read_peak()
    assert limit_verdicts(after["fit"]) == ["pass"]
    assert after["inputs_digest"] != before["inputs_digest"]

    revision = study.client.get(study.root + "/analysis-plan").json()["current"]
    assert set(revision["effects_captures"]) == {peak, other}
    assert set(revision["results_evidence"]) == {other}
    capture = study.client.get(
        study.root + f"/effects/captures/{revision['effects_captures'][peak]}"
    )
    assert capture.status_code == 200, capture.text
    assert capture.json()["response"] == before


@pytest.mark.parametrize("study", [("box-behnken", "maximize", "F", True)], indirect=True)
def test_candidate_search_can_require_a_second_response_to_pass(study):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = _versions(study.client, study.experiment_id)["Other response"]["id"]
    limits = {**EMPTY, "response_limits": [{"response_id": other, "upper": 6.5}]}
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
    assert limit["bounds"][1] == pytest.approx(6.5, abs=1e-6)
    assert constrained["prediction"]["estimate"] < unconstrained["prediction"]["estimate"]


@pytest.mark.parametrize(
    ("study", "refresh_limit", "verdict", "reason"),
    [
        (("box-behnken", "maximize", "F"), False, "unknown", "limited_response_not_fitted"),
        (("box-behnken", "maximize", "F", True), True, "fail", "no_feasible_setting"),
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
    limits = {**EMPTY, "response_limits": [{"response_id": other, "upper": 2}]}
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


@pytest.mark.parametrize("study", [("blocked-composite", "maximize", "E2")], indirect=True)
def test_block_spread_warns_in_response_units_and_as_a_noise_multiple(study):
    fit = study.effects()["fit"]

    assert "blocks_differ" in fit["warnings"]
    assert fit["blocks_differ"]["difference"] == pytest.approx(0.8166, abs=1e-4)
    assert fit["blocks_differ"]["residual_sd_multiple"] == pytest.approx(13.3, abs=0.05)
