"""Reference grids in physical units and the effects of incomplete checks."""

import math

import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit.equipment import EquipmentAxis, search_equipment_grid
from app.services.effects.fit.predictions import EffectsPredictor
from tests.test_study_effects_equipment import _curve, _limit, _noisy_curve
from tests.test_study_effects_reference import _fit, _fixture

pytestmark = pytest.mark.reference
MAX = ResponseObjective.MAXIMIZE
MIN = ResponseObjective.MINIMIZE


@pytest.mark.parametrize("offset", [0, 2**40])
def test_shifted_quarter_steps_retain_one_run_uncertainty(offset):
    response = _noisy_curve(lambda x: offset + 5 - x * x)
    axes = {"A": EquipmentAxis(low="-1", high="1", step="0.25", half_width="0.1")}
    excluded = search_equipment_grid(
        response, [_limit(response, upper=offset + 6)], axes, objective=MAX
    )
    assert excluded["evaluated_points"] == 9 and excluded["feasible_points"] == 0
    assert excluded["pointwise_status"] == excluded["robust_status"] == "infeasible"
    allowed = search_equipment_grid(
        response, [_limit(response, upper=offset + 10)], axes, objective=MAX
    )
    assert allowed["feasible_points"] == 9
    assert allowed["robust_status"] == "optimal"
    assert allowed["robust"] is not None and allowed["robust"]["natural"] == {"A": "0"}
    assert allowed["robust"]["estimate"] - offset == 5


def test_robust_search_recovers_a_different_setting_when_the_best_center_fails():
    primary = _curve(lambda x: 5 + x - x * x)
    limited = _curve(lambda x: math.exp(3 + x), scale="log", noise=1e-7)
    axes = {"A": EquipmentAxis(low="30.1", high="33.7", step="0.3", half_width="0.5")}
    result = search_equipment_grid(
        primary, [_limit(limited, upper=math.exp(3.21))], axes, objective=MAX
    )
    assert result["pointwise_status"] == result["robust_status"] == "optimal"
    assert result["total_points"] == result["evaluated_points"] == 13
    assert result["feasible_points"] == 8
    assert result["pointwise"] is not None
    assert result["pointwise"]["center"]["natural"] == {"A": "32.2"}
    assert result["pointwise"]["center"]["estimate"] == pytest.approx(5.09)
    assert result["pointwise"]["tolerance"]["status"] == "violation"
    assert result["checked_boxes"] == 2
    assert result["robust"] is not None and result["robust"]["natural"] == {"A": "31.9"}
    assert result["robust"]["estimate"] == result["robust_bound"] == pytest.approx(4.9475)


def test_better_unresolved_box_keeps_a_bound_on_the_best_robust_setting():
    primary = _curve(lambda x: 5 + x - x * x)
    limited = _curve(lambda x: 5 - (x - 0.3) ** 2, noise=1e-7)
    endpoint = limited.predict({"A": 0.2})["one_sided"][1]
    limit = _limit(limited, upper=math.nextafter(endpoint, math.inf))
    axes = {"A": EquipmentAxis(low="30.1", high="32.2", step="0.3", half_width="0.5")}
    result = search_equipment_grid(primary, [limit], axes, objective=MAX)
    assert result["pointwise_status"] == "optimal"
    assert result["robust_status"] == "budget_exhausted"
    assert result["robust_bound"] == pytest.approx(4.9475)
    assert result["robust"] is not None and result["robust"]["natural"] == {"A": "31.6"}
    assert result["robust"]["estimate"] == pytest.approx(4.76)


def test_unresolved_earlier_tie_keeps_the_passing_choice_provisional():
    primary = _curve(lambda x: 0)
    limited = _curve(lambda x: 5 - (x + 0.125) ** 2, noise=1e-7)
    axes = {"A": EquipmentAxis(low="31.5", high="33", step="1.5", half_width="0.75")}
    limit = _limit(limited, upper=5.000001)
    result = search_equipment_grid(primary, [limit], axes, objective=MAX)
    assert result["pointwise"] is not None
    assert result["pointwise"]["center"]["natural"] == {"A": "31.5"}
    assert result["pointwise"]["tolerance"]["status"] == "budget_exhausted"
    assert result["robust"] is not None and result["robust"]["natural"] == {"A": "33"}
    assert result["robust_status"] == "budget_exhausted"
    assert result["robust_bound"] == 0


def test_log_minimum_excludes_unsupported_boxes_and_reports_physical_units():
    primary = _curve(math.exp, scale="log")
    axes = {"A": EquipmentAxis(low="30", high="34", step="1", half_width="0.1")}
    result = search_equipment_grid(primary, [], axes, objective=MIN)
    assert result["pointwise"] is not None and result["pointwise"]["center"]["natural"] == {
        "A": "30"
    }
    assert result["robust_status"] == "optimal"
    assert result["robust"] is not None and result["robust"]["natural"] == {"A": "31"}
    assert result["robust"]["coded"] == {"A": -0.5}
    assert result["robust"]["estimate"] == pytest.approx(0.6065306597126334)


def test_multidimensional_grid_excludes_hidden_extrapolation_in_design_order():
    primary = _fit(_fixture("F")["inputs"], model="full_quadratic", numeric=True).predictor
    axes = {
        "B": EquipmentAxis(low="-1.45", high="2.15", step="1.8"),
        "C": EquipmentAxis(low="1.35", high="6.15", step="2.4"),
        "A": EquipmentAxis(low="0.65", high="3.25", step="1.3"),
    }
    result = search_equipment_grid(primary, [], axes, objective=MIN)
    assert result["pointwise_status"] == result["robust_status"] == "optimal"
    assert result["evaluated_points"] == 27 and result["feasible_points"] == 19
    assert result["robust"] is not None
    assert result["robust"]["natural"] == {"A": "0.65", "B": "-1.45", "C": "3.75"}
    assert result["robust"]["estimate"] == pytest.approx(2.940875)
    assert primary.predict(result["robust"]["coded"])["estimate"] == result["robust"]["estimate"]


def test_large_decimal_grid_stops_at_a_prefix_and_keeps_the_first_passing_tie():
    primary = _curve(lambda x: 0.0)
    axes = {"A": EquipmentAxis(low="31", high="41", step="0.000000000000000001")}
    result = search_equipment_grid(primary, [], axes, objective=MAX)
    assert result["total_points"] == 10000000000000000001
    assert result["evaluated_points"] == result["feasible_points"] == 4096
    assert result["pointwise_status"] == result["robust_status"] == "budget_exhausted"
    assert result["robust"] is not None and result["robust"]["natural"] == {"A": "31"}
    assert result["robust_bound"] is None


@pytest.mark.parametrize(
    ("step", "status", "bound"),
    [("1", "infeasible", None), ("0.05", "budget_exhausted", pytest.approx(-0.2))],
)
def test_excluding_the_grid_requires_all_boxes_to_fail(step, status, bound):
    primary = _curve(lambda x: x)
    axes = {"A": EquipmentAxis(low="30", high="34", step=step, half_width="4")}
    result = search_equipment_grid(primary, [], axes, objective=MIN)
    assert result["pointwise_status"] == "optimal"
    assert result["robust_status"] == status
    assert result["robust"] is None and result["robust_bound"] == bound


def test_failed_prediction_replay_prevents_an_optimum_even_after_a_passing_point(monkeypatch):
    primary = _curve(lambda x: x)
    predict = EffectsPredictor.predict

    def mutated(self, setting, **kwargs):
        result = predict(self, setting, **kwargs)
        if setting["A"] == 0.5:
            result["estimate"] = -1.0
        return result

    monkeypatch.setattr(EffectsPredictor, "predict", mutated)
    axes = {"A": EquipmentAxis(low="32", high="33", step="1")}
    result = search_equipment_grid(primary, [], axes, objective=MAX)
    assert result["pointwise_status"] == result["robust_status"] == "unresolved"
    assert result["robust"] is not None and result["robust"]["natural"] == {"A": "32"}
    assert result["robust_bound"] is None


@pytest.mark.parametrize("step", ["0", "-0.1", "0.300000000000000001"])
def test_grid_rejects_inexact_or_nonpositive_increments(step):
    axes = {"A": EquipmentAxis(low="30.1", high="33.7", step=step)}
    with pytest.raises(ValueError, match="increment for A that divides"):
        search_equipment_grid(_curve(lambda x: x), [], axes, objective=MAX)


def test_single_setting_failing_its_own_limit_excludes_the_whole_grid():
    primary = _curve(lambda x: x, noise=1e-7)
    axes = {"A": EquipmentAxis(low="32", high="32", step="0.1")}
    endpoint = primary.predict({"A": 0})["one_sided"][1]
    result = search_equipment_grid(primary, [_limit(primary, upper=endpoint)], axes, objective=MAX)
    assert result["pointwise_status"] == result["robust_status"] == "infeasible"
    assert result["pointwise"] is result["robust"] is None
    assert result["evaluated_points"] == 1 and result["checked_boxes"] == 0


def test_box_behnken_grid_finds_the_best_center_and_the_best_robust_setting():
    fit = _fit(_fixture("F")["inputs"], model="full_quadratic", numeric=True, authored=True)
    assert fit.predictor is not None
    axes = {
        "B": EquipmentAxis(low="-1.45", high="2.15", step="1.8", half_width="0.1"),
        "C": EquipmentAxis(low="1.35", high="6.15", step="2.4", half_width="0.1"),
        "A": EquipmentAxis(low="0.65", high="3.25", step="1.3", half_width="0.1"),
    }
    result = search_equipment_grid(fit.predictor, [], axes, objective=MIN)
    assert (result["total_points"], result["feasible_points"]) == (27, 19)
    assert result["pointwise_status"] == result["robust_status"] == "optimal"
    assert result["pointwise"] is not None and result["robust"] is not None
    best = result["pointwise"]
    assert best["center"]["natural"] == {"A": "0.65", "B": "-1.45", "C": "3.75"}
    assert best["center"]["estimate"] == pytest.approx(2.940875)
    witness = best["tolerance"]["counterexample"]
    assert witness is not None and witness["reason"] == "outside_range"
    assert witness["natural"] == {"A": "0.55", "B": "-1.45", "C": "3.75"}
    assert result["robust"]["natural"] == {"A": "1.95", "B": "0.35", "C": "3.75"}
