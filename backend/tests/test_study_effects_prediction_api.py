"""Scientific reference predictions and scoped refusals through the Effects API."""

import math
from decimal import Decimal
from uuid import uuid4

import pytest

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.services.effects.fit.predictions import EffectsPredictor
from tests.analysis_plan_fixtures import add_other_response, refresh_effects_reference
from tests.analysis_plan_fixtures import study as study
from tests.delegated_fixtures import VIEWER_USER_ID
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, _revise

pytestmark = pytest.mark.integration


def _effects(study):
    result = study.client.get(study.root + "/effects")
    assert result.status_code == 200, result.text
    return result.json()


def _settings(effects, values):
    return [f"{factor_id}:{values[name]}" for name, factor_id in effects["factor_ids"].items()]


def _prediction(study, effects, values, **query):
    response = effects["responses"][0]
    result = study.client.get(
        study.root + "/effects/prediction",
        params={
            "response_id": response["response_id"],
            "setting": _settings(effects, values),
            **query,
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["inputs_digest"] == response["inputs_digest"]
    return result.json()


@pytest.mark.reference
@pytest.mark.parametrize("study", ["c12"], indirect=True)
def test_c12_midpoint_and_all_high_corner_are_supported_but_untested(study):
    refresh_effects_reference(study, "C12")
    effects = _effects(study)
    midpoint = dict(zip("ABCDEF", ("32", "6.7", "0.4", "2.7", "1.3", "2.3"), strict=True))
    prediction = _prediction(study, effects, midpoint)["prediction"]
    assert prediction["coded"] == dict.fromkeys("ABCDEF", 0)
    assert Decimal(prediction["natural"]["B"]) == Decimal("6.7")
    assert prediction["block"] is None
    assert prediction["runs"] == 1
    assert prediction["estimate"] == pytest.approx(6.873083, abs=1e-6)
    assert prediction["prediction"] == pytest.approx([5.130851, 8.615316], abs=1e-6)
    assert prediction["support"]["leverage"] == pytest.approx(1 / 12)

    corner = dict(zip("ABCDEF", ("34", "7", "0.6", "4.1", "2.15", "3.7"), strict=True))
    high = _prediction(study, effects, corner)["prediction"]
    beyond = _prediction(study, effects, {**corner, "A": "34.000000000000000001"})["prediction"]
    assert beyond["support"]["status"] == "outside_range"
    assert beyond["support"]["factors"] == ["A"]
    assert high["coded"] == dict.fromkeys("ABCDEF", 1)
    assert high["support"]["leverage"] == pytest.approx(0.5833333333333333)
    assert high["support"]["max_leverage"] == pytest.approx(0.5833333333333333)
    for item in (prediction, high):
        assert item["support"]["status"] == "untested"
        assert item["support"]["message"] == "Within tested ranges. Combination untested."


@pytest.mark.parametrize("study", [("box-behnken", "maximize")], indirect=True)
@pytest.mark.parametrize("constrain", [False, True])
def test_f_corner_reports_hidden_extrapolation_and_its_own_range_limit(study, constrain):
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    other = add_other_response(study, study.experiment_id, primary=False)
    saved = _revise(
        study.client,
        study.experiment_id,
        {
            **EMPTY,
            "constrain_candidates": constrain,
            "response_limits": [
                {"response_id": peak, "lower": 6, "upper": 7},
                {"response_id": other, "upper": 2},
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "F")
    effects = _effects(study)
    result = _prediction(study, effects, {"A": "3.25", "B": "2.15", "C": "6.15"})

    prediction = result["prediction"]
    assert prediction["estimate"] == pytest.approx(6.558125, abs=1e-6)
    assert prediction["confidence"] == pytest.approx([6.383829193, 6.732420807])
    assert prediction["one_sided"] == pytest.approx([6.379125218, 6.737124782])
    assert prediction["support"]["status"] == "hidden_extrapolation"
    assert prediction["support"]["leverage"] == pytest.approx(1.395833333333333)
    assert prediction["support"]["max_leverage"] == pytest.approx(0.75)
    assert "1.39583" in prediction["support"]["message"]
    assert "0.75" in prediction["support"]["message"]
    assert result["limit"]["verdict"] == "pass"
    assert result["limit"]["bounds"] == pytest.approx([6.329776344, 6.786473656])
    assert (result["limit"]["lower"], result["limit"]["upper"]) == (6, 7)

    outside = _prediction(study, effects, {"A": "4", "B": "2.15", "C": "6.15"})
    assert outside["prediction"]["support"]["status"] == "outside_range"
    assert outside["prediction"]["support"]["factors"] == ["A"]
    assert "A" in outside["prediction"]["support"]["message"]


@pytest.mark.reference
@pytest.mark.parametrize("study", [("blocked-composite", "maximize")], indirect=True)
@pytest.mark.parametrize("limited", [False, True])
def test_e2_named_block_changes_the_estimate_and_leverage(study, limited):
    if limited:
        peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
        saved = _revise(
            study.client,
            study.experiment_id,
            {**EMPTY, "response_limits": [{"response_id": peak, "upper": 5.3}]},
        )
        assert saved.status_code == 200, saved.text
    refresh_effects_reference(study, "E2")
    effects = _effects(study)
    center = {"A": "1.95", "B": "0.35"}

    late = _prediction(study, effects, center, block="late")
    assert late["prediction"]["block"] == "late"
    assert late["prediction"]["estimate"] == pytest.approx(5.488452, abs=1e-6)
    assert late["prediction"]["support"]["leverage"] == pytest.approx(0.2380952381)
    assert late["blocks_differ"]["difference"] == pytest.approx(0.8166, abs=1e-4)
    assert late["prediction"]["prediction"] == pytest.approx([5.326760, 5.650145], abs=1e-6)
    assert late["prediction"]["one_sided"] == pytest.approx([5.358901476, 5.618003286])

    average = _prediction(study, effects, center)
    assert average["prediction"]["block"] == "Average of blocks"
    assert average["prediction"]["estimate"] == pytest.approx(5.080167, abs=1e-6)
    assert average["prediction"]["confidence"] == pytest.approx([5.020842, 5.139492], abs=1e-6)
    for key in ("prediction", "one_sided", "runs"):
        assert average["prediction"][key] is None
    if limited:
        assert late["limit"]["verdict"] == "fail"
        assert late["limit"]["bounds"] == late["prediction"]["one_sided"]
        assert average["limit"]["verdict"] == "unknown"
        assert average["limit"]["bounds"] is None
    else:
        assert average["limit"] is late["limit"] is None
    grid = effects["responses"][0]["fit"]["fitted_grid"]
    x, y = grid["axes"]
    cell = y.index(float(center["B"])) * len(x) + x.index(float(center["A"]))
    assert grid["estimates"][cell] == pytest.approx(average["prediction"]["estimate"])


@pytest.mark.parametrize("study", ["mixed"], indirect=True)
def test_prediction_read_is_private_and_checks_the_named_setting(
    study, api_client, principal_factory
):
    study.refresh(study.run_ids)
    effects = _effects(study)
    response_id = effects["responses"][0]["response_id"]
    path = study.root + "/effects/prediction"
    dose, feed = _settings(effects, {"Dose": "6", "Feed": "low:light"})
    viewer = api_client(
        principal=principal_factory(
            "viewer",
            id=VIEWER_USER_ID,
            principal_type="user",
            roles=[],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
        )
    )
    result = viewer.get(path, params={"response_id": response_id, "setting": [dose, feed]})
    assert result.status_code == 200, result.text
    assert result.headers["Cache-Control"] == "private, no-store"
    prediction = result.json()["prediction"]
    assert prediction["coded"] == {"Dose": 0, "Feed": "low:light"}
    assert prediction["estimate"] == pytest.approx(3.0)
    for bounds in ("confidence", "prediction", "one_sided"):
        assert prediction[bounds] == pytest.approx([3.0, 3.0])
    assert prediction["support"]["leverage"] == pytest.approx(0.5)
    for code, query in (
        ("setting_incomplete", {"setting": [dose]}),
        ("setting_incomplete", {"setting": [dose, dose, feed]}),
        ("setting_incomplete", {"setting": [dose, feed, f"{uuid4()}:1"]}),
        ("level_not_designed", {"setting": [dose, f"{effects['factor_ids']['Feed']}:other"]}),
        ("block_unknown", {"setting": [dose, feed], "block": "late"}),
        ("invalid_numeric_setting", {"setting": [f"{effects['factor_ids']['Dose']}:NaN", feed]}),
        ("prediction_out_of_bounds", {"setting": [f"{effects['factor_ids']['Dose']}:1e200", feed]}),
    ):
        refused = viewer.get(path, params={"response_id": response_id, **query})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == code
        assert refused.headers["Cache-Control"] == "private, no-store"

    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    for client, identity in ((outsider, response_id), (viewer, str(uuid4()))):
        hidden = client.get(path, params={"response_id": identity, "setting": [dose, feed]})
        assert hidden.status_code == 404, hidden.text
        assert hidden.json() == {"detail": {"code": "not_found"}}
        assert hidden.headers["Cache-Control"] == "private, no-store"


@pytest.mark.parametrize("study", ["mixed"], indirect=True)
@pytest.mark.parametrize("field", ["prediction", "leverage"])
def test_named_prediction_refuses_nonfinite_output(study, monkeypatch, field):
    study.refresh(study.run_ids)
    effects = _effects(study)
    predict = EffectsPredictor.predict

    def predict_nonfinite(self, *args, **kwargs):
        result = predict(self, *args, **kwargs)
        if field == "prediction":
            result["prediction"] = (math.nan, 3.0)
        else:
            result["support"]["leverage"] = math.inf
        return result

    monkeypatch.setattr(EffectsPredictor, "predict", predict_nonfinite)
    result = study.client.get(
        study.root + "/effects/prediction",
        params={
            "response_id": effects["responses"][0]["response_id"],
            "setting": _settings(effects, {"Dose": "6", "Feed": "low:light"}),
        },
    )
    assert result.status_code == 422, result.text
    assert result.json()["detail"]["code"] == "prediction_out_of_bounds"


@pytest.mark.parametrize(
    ("study", "refresh", "reason"),
    [
        ("raw", False, "responses_not_current"),
        ("lenth", True, "exploratory_screening"),
        ("quadratic-saturated", True, "no_residual_degrees_of_freedom"),
    ],
    indirect=["study"],
)
def test_unavailable_prediction_reports_the_effects_reason(study, refresh, reason):
    if refresh:
        study.refresh(study.run_ids)
    if reason == "no_residual_degrees_of_freedom":
        saved = _revise(
            study.client, study.experiment_id, {**EMPTY, "effects_model": "full_quadratic"}
        )
        assert saved.status_code == 200, saved.text
    effects = _effects(study)
    result = _prediction(study, effects, dict.fromkeys(effects["factor_ids"], "2"))
    assert result["prediction"] is None
    assert result["reason"] == reason
