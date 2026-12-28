"""Prospective decisions on a synthetic surface with one missing study result.

Base R power reference for the 15-run Box-Behnken design (12 lexicographic edge midpoints
plus 3 centers, sigma = 1, change = 2.25 on A^2):
  X <- model.matrix(~(A+B+C)^2 + I(A^2) + I(B^2) + I(C^2), d)
  v <- diag(chol2inv(qr.R(qr(X))))["I(A^2)"]
  df <- nrow(X) - 10
  pf(qf(.95, 1, df), 1, df, ncp = 2.25^2 / v, lower.tail = FALSE)
  # 0.927393 intact, 0.825505 after losing an edge, 0.847413 after losing a center.
"""

from decimal import Decimal
from itertools import product
from math import prod, sqrt

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from app.services.pilot_catalogue_plans import register_pilot_plan
from scripts.study_calibration.closed_loop import paired_start, quadratic_mean, score
from scripts.study_calibration.selection import POINTS, Forecast, confirmation, quadratic, training
from tests.analysis_plan_fixtures import define_peak, set_retained_peak, study_api
from tests.high_precision_ols import fit_high_precision_ols
from tests.planning_fixtures import _planner_experiment, _planner_preview, _sizing_request
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import _read
from tests.test_design_planner_repair_api import _lose_value
from tests.test_experiment_confirmations import _bind, _commit, _draft, _history, _publish, _review
from tests.test_study_effects_equipment_api import _body, _post
from tests.test_study_effects_prediction_api import _effects, _prediction

pytestmark = [pytest.mark.integration, pytest.mark.reference]

MINIMUM = 27
MENU = tuple(product((-0.5, 0, 0.5), repeat=3))


def _adopt(study):
    client, experiment = study.client, study.experiment_id
    response = _versions(client, experiment)["Peak"]["id"]
    question = {
        "schema_version": 1,
        "primary_question": "best_condition",
        "response_limits": [{"response_id": response, "lower": MINIMUM}],
    }
    study.write("PUT", "/analysis-plan", {"document": question})
    request = _sizing_request(
        client,
        experiment,
        model="full_quadratic",
        goal={"kind": "detection", "change": 2.25},
        noise=[1],
        target=0.8,
        capacity=16,
        reserve=1,
        seed=17,
        placement="spaced",
    )
    a = request["factors"][0]["factor_id"]
    request["term"] = [a, a]
    for axis in request["factors"]:
        axis.update(low="-1", high="1", step="0.5")
    sized = client.post(study.root + "/design-proposals/sizing", json=request)
    assert sized.status_code == 200, sized.text
    read = sized.json()
    assert read["contrast"] == "endpoint_average_minus_midpoint"
    sheet = read["any_one_loss"]["first_found"]
    assert sheet is not None, read["any_one_loss"]["ranges"]
    assert sheet["count"] == 15 and sheet["layout"]["family"] == "box_behnken"
    assert sheet["remaining_capacity"] == 0
    [metric] = sheet["metrics"]
    # R's noncentral F test for A² after each deletion gives the minimum at an edge.
    assert metric["worst_loss_probability"] == pytest.approx(0.8255051251, abs=1e-9)
    assert metric["worst_loss_probability"] > request["target"]

    shared = ("factors", "model", "term", "capacity", "reserve", "seed", "placement")
    preview = {key: request[key] for key in shared}
    preview.update(
        count=sheet["count"],
        centers=sum(row["center"] for row in sheet["runs"]),
        noise=request["noise"][0],
        effect=request["goal"]["change"],
        response_id=response,
    )
    path, headers, body, reviewed = _planner_preview(
        client, experiment, preview, key=sheet["layout"]["family"]
    )
    assert reviewed["runs"] == sheet["runs"], "Preview differs from the loss-protected layout"
    assert reviewed["metrics"]["worst_loss_power"] == pytest.approx(
        metric["worst_loss_probability"]
    )
    saved = client.post(path, headers=headers, json=body)
    assert saved.status_code == 200, saved.text
    [record] = client.get(study.root + "/design-proposals/history").json()["designs"]
    assert record["proposal"] == reviewed and record["preview_digest"] == body["digest"]
    plan = _read(client, experiment)["current"]
    assert plan["id"] == record["revision_id"] and not plan["after_results"]
    assert plan["document"]["primary_question"] == "best_condition"
    assert plan["document"]["response_limits"] == question["response_limits"]
    assert plan["document"]["effects_model"] == "full_quadratic"
    return record, plan


def _observe(study, fixture, record, index):
    factors = [axis["factor_id"] for axis in record["request"]["factors"]]
    cells = study.client.get(study.root + "/conditions").json()["assignments"]
    settings = {(c["unit_id"], c["factor_id"]): c["value_numeric"] for c in cells}
    readings = training(index)
    retained, bindings = {}, []
    units = {
        row["standard_order"]: unit
        for unit, row in zip(record["added_unit_ids"], record["proposal"]["runs"], strict=True)
    }
    with Session(study.engine) as db, db.begin():
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        for order, unit in units.items():
            point = tuple(float(settings[unit, axis]) for axis in factors)
            assert point == tuple(POINTS[order - 1])
            run = retained_run(db, metric, name=f"Observation {order}")
            attach_retained_source(db, run, fixture.root, quota=False)
            bindings.append({"unit_id": unit, "run_id": str(run.id)})
            if order == 1:
                _lose_value(db, run.id)
            else:
                value = quadratic_mean(point) + readings[order - 1][0]
                set_retained_peak(db, run.id, value)
                retained[unit] = (point, value)
    study.write("POST", "/runs", {"bindings": bindings})
    study.refresh([row["run_id"] for row in bindings])
    effects = _effects(study)
    [response] = effects["responses"]
    assert response["outcome"] == "fitted", response["refusal"]
    fit = response["fit"]
    assert (fit["model"], fit["residual_df"]) == ("full_quadratic", 4)
    [missing] = fit["left_out"]
    assert (missing["unit_id"], missing["reason"]) == (units[1], "missing_response")
    assert {u["unit_id"]: u["response"] for u in fit["units"]} == pytest.approx(
        {unit: value for unit, (_, value) in retained.items()}
    )
    return effects, retained.values()


def _check_repair_budget(study, record):
    path = study.root + "/design-proposals/preview"
    request = {**record["request"], "count": 1, "centers": 0}
    refused = study.client.post(path, json=request)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "invalid_experiment_design"

    # A missing measurement still costs its run. Preview one extra slot without adopting it.
    funded = study.client.post(path, json={**request, "capacity": 17})
    assert funded.status_code == 200, funded.text
    preview = funded.json()
    assert (preview["existing_count"], preview["contributing_count"]) == (15, 14)
    assert preview["remaining_capacity"] == 0
    repair = next(row for row in preview["proposals"] if row["key"] == "repair")
    [replacement] = repair["runs"]
    lost = next(row for row in record["proposal"]["runs"] if row["standard_order"] == 1)
    assert replacement["settings"] == lost["settings"] and not replacement["center"]
    assert preview["baseline"]["power"] == pytest.approx(0.8255051251, abs=1e-9)
    assert repair["metrics"]["power"] == pytest.approx(0.9273929883, abs=1e-9)


def _grid(study, effects):
    axes = {
        key: {"low": "-0.5", "high": "0.5", "step": "0.5"} for key in effects["factor_ids"].values()
    }
    grid = _post(study, _body(effects, axes=axes))["result"]
    assert grid["evaluated_points"] == 27
    return grid


def _select_and_commit(study, effects, position, feasible):
    grid = _grid(study, effects)
    assert grid["feasible_points"] == feasible
    assert grid["pointwise_status"] == "optimal"
    best = grid["pointwise"]["center"]
    reviewed, command, headers = _review(study, **best["natural"])
    assert reviewed["inputs_digest"] == effects["responses"][0]["inputs_digest"]
    assert reviewed["limit"]["verdict"] == "pass"
    assert reviewed["prediction"]["estimate"] == pytest.approx(best["estimate"])
    committed = _commit(study, {**command, "position": position}, headers)
    assert committed["status"] == "awaiting_result"
    assert committed["run_id"] is committed["observed"] is committed["inside"] is None
    assert committed["original"] == reviewed
    return committed


def _oracle(retained):
    fit = fit_high_precision_ols(
        [quadratic(*point) for point, _ in retained], [value for _, value in retained]
    )
    assert fit.df == 4
    supported = {}
    for point in MENU:
        row = quadratic(*point)
        leverage = fit.covariance(row, row)
        if leverage > max(fit.leverage) * (1 + 1e-9):
            continue
        mean = fit.estimate(row)
        se = fit.sd * sqrt(1 + leverage)
        # Student t quantiles at 95% and 97.5% with four residual degrees of freedom.
        one, two = 2.13184678632665 * se, 2.7764451051978 * se
        supported[point] = Forecast(mean, (mean - one, mean + one), (mean - two, mean + two))
    return supported


def _training_study(api_client, scalar_fixture, index):
    client = api_client(principal=scalar_fixture.actor)
    with Session(scalar_fixture.engine) as db, db.begin():
        register_pilot_plan(db, plan=scalar_fixture.plan, operator="test-effects", activate=True)
    study = study_api(scalar_fixture, client, _planner_experiment(client, names="ABC"))
    define_peak(study, scalar_fixture, "maximize", "raw")
    record, plan = _adopt(study)
    effects, retained = _observe(study, scalar_fixture, record, index)
    _check_repair_budget(study, record)
    return study, record, plan, effects, retained


def test_no_setting_on_the_27_point_grid_qualifies(api_client, scalar_fixture):
    study, _, _, effects, retained = _training_study(api_client, scalar_fixture, 3)
    supported = _oracle(retained)
    assert len(supported) == 27
    point, forecast = max(supported.items(), key=lambda item: item[1].one_sided[0])
    assert point == (0.5, -0.5, 0.5)
    assert forecast.one_sided[0] == pytest.approx(26.933469547680417, abs=1e-9)
    assert forecast.one_sided[0] < MINIMUM
    reviewed = _prediction(study, effects, dict(zip("ABC", point, strict=True)))
    assert reviewed["prediction"]["support"]["status"] == "untested"
    assert reviewed["prediction"]["one_sided"] == pytest.approx(forecast.one_sided, abs=1e-9)
    assert reviewed["limit"]["bounds"] == pytest.approx(forecast.one_sided, abs=1e-9)
    assert reviewed["limit"]["verdict"] == "unknown"

    grid = _grid(study, effects)
    assert grid["pointwise_status"] == "infeasible"
    assert grid["feasible_points"] == 0 and grid["pointwise"] is None
    assert paired_start(3) == {0: None, 22: None, 48: None}


@pytest.mark.parametrize(
    ("index", "interaction", "regret", "covered", "false_acceptance"),
    [
        pytest.param(1, 0, 0, True, False, id="quadratic"),
        pytest.param(1, 22, 2.5, True, False, id="between-bounds"),
        pytest.param(1, 48, 9, False, True, id="invisible-interaction"),
        pytest.param(27, 22, 2.5, True, True, id="covered-below-minimum"),
    ],
)
def test_selected_setting_is_scored_against_its_prospective_forecast(
    api_client, scalar_fixture, index, interaction, regret, covered, false_acceptance
):
    study, record, plan, effects, retained = _training_study(api_client, scalar_fixture, index)
    # Number of qualifying points and forecast interval from an independent R enumeration.
    feasible, interval = {
        1: (2, (26.94791309455, 32.88820708124)),
        27: (1, (26.27991234003, 33.28535181122)),
    }[index]
    item = _select_and_commit(study, effects, len(record["added_unit_ids"]) + 1, feasible)
    assert item["plan_revision_id"] == plan["id"]
    original = item["original"]
    prediction = original["prediction"]
    selected = tuple(Decimal(prediction["natural"][name]) for name in "ABC")
    passing = [(p, f) for p, f in _oracle(retained).items() if f.one_sided[0] > MINIMUM]
    assert len(passing) == feasible
    point, forecast = max(passing, key=lambda item: item[1].estimate)
    assert point == (0.5, -0.5, 0.5)
    assert forecast.interval == pytest.approx(interval, abs=1e-9)
    assert selected == point
    assert prediction["runs"] == 1 and prediction["support"]["status"] == "untested"
    assert prediction["estimate"] == pytest.approx(forecast.estimate, abs=1e-9)
    assert prediction["prediction"] == pytest.approx(forecast.interval, abs=1e-9)
    assert original["limit"]["bounds"] == pytest.approx(forecast.one_sided, abs=1e-9)

    run = _draft(study)
    _bind(study, item["unit_id"], run)
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {**plan["document"], "effects_model": "main_effects"},
            "reason": "Compare the additive model",
        },
    )
    current, _, _ = _review(study, **prediction["natural"])
    assert current["confirmation"]["model"] == "main_effects"
    assert current["prediction"]["prediction"] != prediction["prediction"]
    assert _history(study)[0]["status"] == "awaiting_result"

    def truth(p):
        return quadratic_mean(p) + interaction * prod(p)

    assert all(truth(row) == quadratic_mean(row) for row in POINTS)
    selected_mean = truth(tuple(map(float, selected)))
    assert max(map(truth, MENU)) - selected_mean == regret
    noise, _ = confirmation(index, selected)
    observed = selected_mean + noise
    if index == 27:
        assert forecast.interval[0] < observed < MINIMUM < forecast.one_sided[0]
    elif interaction == 22:
        assert forecast.interval[0] < MINIMUM < observed < forecast.one_sided[0]
    _publish(study, scalar_fixture.root, run, observed)
    [result] = _history(study)
    assert result["status"] == "compared" and result["run_id"] == str(run)
    assert result["original"] == original
    assert result["observed"] == pytest.approx(observed)
    assert result["meets_original_limit"] is (observed >= MINIMUM)
    assert result["inside"] == (forecast.interval[0] <= observed <= forecast.interval[1])
    assert result["inside"] is covered

    live = study.effects()
    assert live["exclusions"]["validation"] == 1
    assert {key for u in live["fit"]["units"] for key in u["run_ids"]} == {
        key for u in effects["responses"][0]["fit"]["units"] for key in u["run_ids"]
    }
    [group] = live["fit"]["confirmations"]
    assert group["prediction"]["interval"] == current["prediction"]["prediction"]
    low, high = group["prediction"]["interval"]
    assert low <= observed <= high and group["inside"] is True
    [validation] = group["runs"]
    assert validation["run_id"] == str(run)
    [limit] = validation["limits"]
    assert limit["verdict"] == ("pass" if observed >= MINIMUM else "fail")
    accepted = original["limit"]["verdict"] == "pass"
    assert (accepted and limit["verdict"] == "fail") is false_acceptance

    fast = paired_start(index)[interaction]
    assert fast is not None and fast.setting == selected
    assert fast.forecast.estimate == pytest.approx(prediction["estimate"], abs=1e-9)
    assert fast.forecast.one_sided == pytest.approx(original["limit"]["bounds"], abs=1e-9)
    assert fast.forecast.interval == pytest.approx(prediction["prediction"], abs=1e-9)
    assert fast.observed == pytest.approx(result["observed"], abs=1e-9)
    assert fast.regret == regret
    outcomes = score(fast)
    assert outcomes["accepted"] is accepted
    assert outcomes["failure_given_acceptance"] is (limit["verdict"] == "fail")
    assert outcomes["lower_coverage"] is (result["observed"] >= original["limit"]["bounds"][0])
    assert outcomes["two_sided_coverage"] is result["inside"]
