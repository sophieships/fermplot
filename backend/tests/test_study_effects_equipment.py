"""Physical support and strict one-run decisions for fitted equipment settings."""

import math
from decimal import Decimal
from itertools import product
from uuid import uuid4

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects_equipment import EquipmentInputError, EquipmentValue
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.equipment_bounds import PredictionSurface
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.optimum import ResponseConstraint, search_optima
from app.services.effects.fit.predictions import EffectsPredictor, limit_verdict
from app.services.effects.fit.result import Scale, StudyEffects
from scripts.effects_reference.designs import box_behnken, monomial_columns
from tests.test_effects_reference_optima import _plant
from tests.test_study_effects_cancellation import _fit as _fit_rows
from tests.test_study_effects_reference import _fit, _fixture

pytestmark = pytest.mark.reference


def _curve(surface, *, scale="raw"):
    inputs = _plant(_fixture("Q1-center")["inputs"], lambda x: surface(float(x[0])))
    return _fit(inputs | {"scale": scale}, model="full_quadratic", numeric=True).predictor


def _noisy_curve(surface):
    units = [
        StudyUnit(str(i), None, {"A": str(x)}, [float(surface(x) + error)], True, center=x == 0)
        for i, (x, error) in enumerate(product((-1, 0, 1), (-1, 1)))
    ]
    result = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="full_quadratic",
        declared_numeric=("A",),
    )
    assert isinstance(result, StudyEffects) and result.predictor is not None
    return result.predictor


def _limit(response, **bounds):
    return ResponseConstraint(response, AnalysisPlanResponseLimit(response_id=uuid4(), **bounds))


def _check(primary, limits, center, width, **kwargs):
    return check_equipment_setting(
        primary, limits, {"A": center}, half_widths={"A": width}, **kwargs
    )


def test_equipment_accepts_the_exact_natural_values_of_a_fitted_optimum(effects_prediction_fit):
    inputs = _fixture("F")["inputs"]
    for row in (*inputs["factors"], *inputs["units"]):
        row["levels"] = [str(Decimal(value) * Decimal("0.01")) for value in row["levels"]]
    fit, _ = effects_prediction_fit(inputs, model="full_quadratic")
    optima = search_optima(*fit, model="full_quadratic", objective=ResponseObjective.MAXIMIZE)
    candidate = optima[()]
    assert candidate is not None
    values = {name: str(x) for name, x in candidate["natural"].items()}
    result = check_equipment_setting(
        EffectsPredictor(*fit), [], values, half_widths=dict.fromkeys("ABC", "0")
    )
    center = result["center"]
    assert center["status"] == result["tolerance"]["status"] == "pass"
    assert center["estimate"] == pytest.approx(6.538886)
    assert {name: Decimal(x) for name, x in center["natural"].items()} == candidate["natural"]


def test_equipment_accepts_a_midpoint_between_stored_levels():
    inputs = _fixture("Q1")["inputs"]
    for row in (*inputs["factors"], *inputs["units"]):
        row["levels"] = ["34.000000000000000001" if x == "34" else x for x in row["levels"]]
    response = _fit(inputs, numeric=True).predictor
    result = _check(response, [], str(response.design.coding["A"].center), "2")
    assert result["center"]["natural"] == {"A": "32.0000000000000000005"}
    assert result["tolerance"]["status"] == "pass"


def test_equipment_preserves_the_last_place_at_an_outside_endpoint():
    setting = EquipmentValue(value="1.00000000000000000000000000000000000000e-100", half_width="1")
    result = _check(_noisy_curve(lambda x: x), [], setting.value, setting.half_width)
    assert result["center"]["status"] == "pass"
    witness = result["tolerance"]["counterexample"]
    assert witness is not None and witness["reason"] == "outside_range"
    assert witness["natural"] == {"A": "1." + "0" * 99 + "1"}


@pytest.mark.parametrize(
    "value", ["NaN", "1_0", "1e", "1e999999999999999999999", "1e38", "1e1000000", "1e-1000000"]
)
def test_equipment_refuses_malformed_or_unbounded_settings(value):
    with pytest.raises(EquipmentInputError, match="Equipment settings for A"):
        _check(_curve(lambda x: x), [], value, "0")


def test_equipment_names_the_factor_with_negative_tolerance():
    with pytest.raises(EquipmentInputError, match="nonnegative tolerance for A"):
        _check(_curve(lambda x: x), [], "32", "-1")


@pytest.mark.parametrize("width", ["0.15", "0.5"])
def test_setting_and_physical_tolerance_have_separate_decisions(width):
    primary = _curve(lambda x: 5 + x - x * x)
    limited = _curve(lambda x: math.exp(3 + x), scale="log")
    limit = _limit(limited, upper=math.exp(3.2))
    result = _check(primary, [limit], "32.20", width)
    assert result["center"]["status"] == "pass"
    assert result["center"]["natural"] == {"A": "32.2"}
    assert result["center"]["coded"] == {"A": 0.1}
    assert result["center"]["estimate"] == pytest.approx(5.09)
    if width == "0.15":
        assert result["tolerance"]["status"] == "pass"
        assert result["tolerance"]["counterexample"] is None
    else:
        assert result["tolerance"]["status"] == "violation"
        witness = result["tolerance"]["counterexample"]
        assert witness is not None and witness["response_id"] == limit.limit.response_id
        assert witness["natural"] == {"A": "32.7"}
        assert witness["coded"] == {"A": 0.35}
        assert limited.predict(witness["coded"])["one_sided"][1] > math.exp(3.2)


@pytest.mark.parametrize("multiplier", [1, 2**100])
def test_strict_one_run_endpoints_use_the_actual_reported_precision(multiplier):
    predictor = _curve(lambda x: multiplier * math.exp(1 + x - x * x), scale="log")
    endpoint = predictor.predict({"A": 0.25})["one_sided"][1]
    equal = _check(predictor, [_limit(predictor, upper=endpoint)], "32.5", "0")
    assert equal["center"]["reason"] == "limit_not_passed"
    assert equal["tolerance"]["counterexample"] == equal["center"]
    interior = _limit(predictor, upper=math.nextafter(endpoint, math.inf))
    assert _check(predictor, [interior], "32.5", "0")["tolerance"]["status"] == "pass"
    window = _limit(predictor, lower=2 * multiplier, upper=4 * multiplier)
    assert _check(predictor, [window], "32.5", "0.1")["tolerance"]["status"] == "pass"


def test_log_underflow_leaves_the_point_and_a_box_containing_it_unresolved():
    response = _curve(lambda x: 1e-100 if x == 1 else 1e-300, scale="log")
    limit = _limit(response, lower=0)
    point = _check(_curve(lambda x: x), [limit], "31", "0")
    assert point["center"]["status"] == "unresolved"
    assert point["tolerance"]["counterexample"] is None

    # The center and both ends are representable, but the minimum at 31 is not.
    box = _check(response, [], "31.3", "0.6")
    assert box["center"]["status"] == "pass"
    assert box["tolerance"]["status"] == "unresolved"
    assert box["tolerance"]["counterexample"] is None


def test_origin_is_restored_after_widening_at_a_strict_endpoint():
    response = _noisy_curve(lambda x: 2**40 + 5 - x * x)
    # At x = 0.3, rounding the mean first would reduce this endpoint by one ulp.
    endpoint = 1099511627784.90185546875
    assert response.predict({"A": 0.3})["one_sided"][1] == endpoint
    equal = _check(response, [_limit(response, upper=endpoint)], "0.3", "0")
    assert equal["center"]["status"] == "violation"
    above = _limit(response, upper=math.nextafter(endpoint, math.inf))
    assert _check(response, [above], "0.3", "0")["center"]["status"] == "pass"


@pytest.mark.parametrize("offset", [0, 2**40, -(2**40), 2**48])
def test_shifted_one_run_interval_passes_only_on_the_narrower_box(offset):
    response = _noisy_curve(lambda x: offset + 5 - x * x)
    limit = _limit(response, upper=offset + 9)
    narrow = _check(response, [limit], "0.4", "0.1")
    assert narrow["center"]["status"] == narrow["tolerance"]["status"] == "pass"
    wide = _check(response, [limit], "0.4", "0.4")
    assert wide["center"]["status"] == "pass"
    witness = wide["tolerance"]["counterexample"]
    assert witness is not None and witness["natural"] == {"A": "0"}
    assert response.predict(witness["coded"])["one_sided"][1] > offset + 9


def test_row_precision_preserves_a_tiny_nonzero_interval_and_rejects_contact():
    response = _curve(lambda x: x)
    limit = _limit(response, lower=0)
    inside = _check(response, [limit], "32.000000000000000002", "0.000000000000000001")
    assert inside["tolerance"]["status"] == "pass"
    assert inside["center"]["estimate"] == pytest.approx(1e-18, abs=1e-29)
    edge = _check(response, [limit], "32.000000000000000001", "0.000000000000000001")
    witness = edge["tolerance"]["counterexample"]
    assert witness is not None and witness["natural"] == {"A": "32"}
    assert witness["estimate"] == 0


def test_box_within_the_row_zero_threshold_keeps_the_prediction_width():
    response = _noisy_curve(lambda x: x)
    limit = _limit(response, upper=4.076145037752)
    inside = _check(response, [limit], "0.000000000001", "0.0000000000005")
    assert inside["center"]["estimate"] == 0
    assert inside["tolerance"]["status"] == "pass"
    outside = _check(response, [limit], "0.000000000001", "0.000000000001")
    witness = outside["tolerance"]["counterexample"]
    assert witness is not None and witness["natural"] == {"A": "0.000000000002"}
    assert witness["estimate"] > 1.9e-12


def test_a_box_cannot_pass_contact_near_the_numerical_zero_threshold():
    """At √3 × 10⁻¹², one correction can move the fitted line across the zero threshold."""
    response = _noisy_curve(lambda x: x)
    x = 1.73196e-12
    lower = response.predict({"A": x})["one_sided"][0]
    surface = PredictionSurface(response, _limit(response, lower=lower))
    assert not surface.passes(None, ((x - 1e-18, x + 1e-18),))


def test_sub_ulp_range_violation_has_a_physical_witness_even_at_the_same_code():
    predictor = _curve(lambda x: x)
    result = _check(predictor, [], "34", "0.000000000000000001")
    assert result["center"]["status"] == "pass"
    witness = result["tolerance"]["counterexample"]
    assert witness is not None and witness["reason"] == "outside_range"
    assert witness["natural"] == {"A": "34.000000000000000001"}
    assert witness["coded"] == {"A": 1.0}
    assert _check(predictor, [], "34.000000000000000001", "0")["center"]["status"] == "violation"


def test_entire_physical_interval_has_one_passing_code():
    predictor = _curve(lambda x: 5 + x)
    endpoint = predictor.predict({"A": 0.1})["one_sided"][1]
    limit = _limit(predictor, upper=math.nextafter(endpoint, math.inf))
    result = _check(predictor, [limit], "32.2", "0.000000000000000001")
    assert result["center"]["status"] == "pass"
    assert result["tolerance"]["status"] == "pass"
    assert result["tolerance"]["counterexample"] is None


def _surface(values, *, model="full_quadratic"):
    units = [
        StudyUnit(
            str(i),
            None,
            dict(zip("ABC", map(str, point), strict=True)),
            [value],
            True,
            center=i >= 12,
        )
        for i, (point, value) in enumerate(zip(box_behnken(), values, strict=True))
    ]
    fit = fit_study_effects(
        units,
        tuple("ABC"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model=model,
        declared_numeric=tuple("ABC"),
    )
    assert isinstance(fit, StudyEffects) and fit.predictor is not None
    return fit.predictor


@pytest.mark.parametrize("offset", [0, 2**40, -(2**40)])
def test_noisy_interaction_violates_a_limit_between_passing_corners_and_center(offset):
    primary = _surface([1.0] * 15)
    values = []
    for i, (a, b, c) in enumerate(box_behnken()):
        x, y = a - 0.25, b + 0.25
        noise = (i - 13) / 8 if i >= 12 else 0
        values.append(float(offset + x * y - x * x - y * y - c * c + noise))
    limited = _surface(values)
    upper = offset + 0.13
    limits = [_limit(primary, lower=0, upper=2), _limit(limited, upper=upper)]
    for a, b in product((-0.125, 0.625), (-0.5, 0.5)):
        assert limited.predict({"A": a, "B": b, "C": 0})["one_sided"][1] < upper
    result = check_equipment_setting(
        primary,
        limits,
        {"A": "0.25", "B": "0", "C": "0"},
        half_widths={"A": "0.375", "B": "0.5", "C": "0"},
    )
    assert result["center"]["status"] == "pass"
    witness = result["tolerance"]["counterexample"]
    assert witness is not None and witness["response_id"] == limits[1].limit.response_id
    assert witness["natural"] == {"A": "0.25", "B": "-0.25", "C": "0"}
    prediction = limited.predict(witness["coded"])
    assert prediction["estimate"] - offset == pytest.approx(0, abs=1e-12)
    assert prediction["one_sided"][1] > upper
    assert limit_verdict(prediction, upper=upper)["verdict"] == "unknown"


def test_hidden_extrapolation_can_disqualify_a_supported_center():
    response = _surface([1.0] * 15)
    result = check_equipment_setting(
        response, [], dict.fromkeys("ABC", "0.75"), half_widths=dict.fromkeys("ABC", "0.25")
    )
    assert result["center"]["status"] == "pass"
    witness = result["tolerance"]["counterexample"]
    assert witness is not None and witness["reason"] == "hidden_extrapolation"
    assert response.predict(witness["coded"])["support"]["leverage"] > 0.75


def test_narrow_axis_can_control_leverage_despite_passing_face_centers():
    levels = [("-1", "0"), ("1", "0"), ("0", "-1"), ("0", "1"), ("1", "1e-15")]
    units = [
        StudyUnit(str(i), None, {"A": a, "B": b}, [float(i == 4)], True)
        for i, (a, b) in enumerate(levels)
    ]
    fit = fit_study_effects(
        units, ("A", "B"), Scale.RAW, test_level=0.05, power=0.8, declared_numeric=("A", "B")
    )
    assert isinstance(fit, StudyEffects) and fit.predictor is not None
    response = fit.predictor
    center = {"A": "0", "B": "0"}
    widths = {"A": "0.3", "B": "0.000000000000001"}
    inside = check_equipment_setting(response, [], center, half_widths=widths)
    assert inside["tolerance"]["status"] == "pass"
    wider = check_equipment_setting(
        response, [], center, half_widths=widths | {"B": "0.000000000000002"}
    )
    assert wider["center"]["status"] == "pass"
    witness = wider["tolerance"]["counterexample"]
    assert witness is not None and witness["reason"] == "hidden_extrapolation"
    assert abs(witness["coded"]["A"]) <= 0.3 and abs(witness["coded"]["B"]) <= 2e-15
    assert response.predict(witness["coded"])["support"]["leverage"] > 1


def test_range_intersection_uses_the_runs_contributing_to_each_response():
    primary = _surface([1.0] * 15)
    limited = _surface([None if b == 1 else 1.0 for _, b, _ in box_behnken()], model="main_effects")
    result = check_equipment_setting(
        primary,
        [_limit(limited, upper=100)],
        dict.fromkeys("ABC", "0"),
        half_widths={"A": "0.1", "B": "0.1", "C": "0"},
    )
    assert result["center"]["status"] == "pass"
    witness = result["tolerance"]["counterexample"]
    assert witness is not None and witness["reason"] == "outside_range"
    assert witness["natural"] == {"A": "0", "B": "0.1", "C": "0"}


@pytest.mark.parametrize("block", ["early", "late"])
def test_block_row_is_shared_by_objective_and_interval_checks(block):
    inputs = _fixture("Q1-center")["inputs"]
    rows = [
        row
        | {"block": label, "id": f"{label}-{i}", "response": delta + float(row["levels"][0]) - 32}
        for label, delta in (("early", -10), ("late", 10))
        for i, row in enumerate(inputs["units"])
    ]
    fitted = _fit(inputs | {"units": rows}, model="full_quadratic", numeric=True).predictor
    with pytest.raises(ValueError, match="execution_block_required"):
        _check(fitted, [], "32", "0.1")
    with pytest.raises(ValueError, match="block_unknown"):
        _check(fitted, [], "32", "0.1", execution_block="new")
    limit = _limit(fitted, lower=-1, upper=1)
    result = _check(fitted, [limit], "32", "0.1", execution_block=block)
    assert result["center"]["reason"] == "limit_not_passed"
    assert result["center"]["estimate"] == pytest.approx(-10 if block == "early" else 10)
    passing = _limit(fitted, lower=9, upper=11) if block == "late" else _limit(fitted, upper=-9)
    assert (
        _check(fitted, [passing], "32", "0.1", execution_block=block)["tolerance"]["status"]
        == "pass"
    )


def test_only_the_shared_execution_block_can_supply_a_limit():
    inputs = _fixture("E2")["inputs"]
    primary = _fit(inputs, model="full_quadratic", numeric=True).predictor
    for row in inputs["units"]:
        if row["block"] == "late":
            row["block"] = "before"
    limited = _fit(inputs, model="full_quadratic", numeric=True).predictor
    limit = _limit(limited, upper=5)

    def check(block):
        return check_equipment_setting(
            primary,
            [limit],
            {"A": "1.95", "B": "0.35"},
            half_widths={"A": "0.01", "B": "0.01"},
            execution_block=block,
        )

    assert check("early")["tolerance"]["status"] == "pass"
    unavailable = check("late")
    assert unavailable["center"]["reason"] == "execution_block_not_fitted"
    assert unavailable["center"]["response_id"] == limit.limit.response_id
    assert unavailable["tolerance"]["status"] == "unresolved"
    assert unavailable["tolerance"]["counterexample"] is None


@pytest.mark.parametrize("fault", ["objective", "limit"])
def test_inconsistent_covariance_withholds_setting_and_box(fault):
    primary = _noisy_curve(lambda x: 5 - x**2)
    limited = _noisy_curve(lambda x: 2 + x)
    limits = [_limit(limited, upper=12)]
    assert _check(primary, limits, "0", "0.1")["tolerance"]["status"] == "pass"

    affected = primary if fault == "objective" else limited
    affected.fit.r_inv[1, 1] *= 0.5
    result = _check(primary, limits, "0", "0.1")
    assert result["center"]["reason"] == "covariance_unresolved"
    assert result["center"]["status"] == result["tolerance"]["status"] == "unresolved"
    assert result["tolerance"]["counterexample"] is None


def test_exhausted_cover_cannot_pass_without_a_complete_bound():
    predictor = _curve(lambda x: 5 - (x - 0.125) ** 2)
    limit = _limit(predictor, upper=5.000000000001)
    result = _check(predictor, [limit], "32", "1.5")
    assert result["center"]["status"] == "pass"
    assert result["tolerance"]["status"] == "budget_exhausted"
    assert result["tolerance"]["counterexample"] is None


@pytest.mark.parametrize("fault", ["estimate", "one_sided", "support", "nonfinite"])
def test_replay_withholds_a_mutated_reported_prediction(monkeypatch, fault):
    predictor = _curve(lambda x: 5 + x)
    predict = EffectsPredictor.predict

    def mutated(self, setting, **kwargs):
        result = predict(self, setting, **kwargs)
        if fault == "support":
            result["support"]["leverage"] = 0
        elif fault == "nonfinite":
            result["confidence"] = (math.nan, math.inf)
        elif fault == "estimate":
            result["estimate"] += 1
        else:
            result["one_sided"] = (0, 0)
        return result

    monkeypatch.setattr(EffectsPredictor, "predict", mutated)
    result = _check(predictor, [_limit(predictor, upper=4)], "32", "0.1")
    assert result["center"]["status"] == result["tolerance"]["status"] == "unresolved"
    assert result["tolerance"]["counterexample"] is None


def test_noisy_range_uses_both_two_sided_endpoints():
    response = _surface([0.0] * 12 + [-0.125, 0.0, 0.125])
    center = dict.fromkeys("ABC", "0")
    widths = dict.fromkeys("ABC", "0.01")
    for limit, expected in [
        (_limit(response, upper=0.2), "pass"),
        (_limit(response, lower=-0.2), "pass"),
        (_limit(response, lower=-1, upper=0.2), "violation"),
        (_limit(response, lower=-0.2, upper=1), "violation"),
    ]:
        result = check_equipment_setting(response, [limit], center, half_widths=widths)
        assert result["center"]["status"] == result["tolerance"]["status"] == expected


def test_mismatched_coordinates_refuse_before_a_limit_can_pass():
    inputs = _fixture("Q1-center")["inputs"]
    rows = [row | {"levels": [str(int(row["levels"][0]) + 5)]} for row in inputs["units"]]
    shifted = _fit(inputs | {"units": rows}, model="full_quadratic", numeric=True).predictor
    with pytest.raises(ValueError, match="incompatible_design"):
        _check(_curve(lambda x: x), [_limit(shifted, upper=100)], "32", "0.2")


@pytest.mark.parametrize(
    "level, square",
    [("0.7787297210837612", 0.6064199784991924), ("-0.5362902931285212", 0.2876072785038752)],
)
def test_training_and_equipment_use_the_same_rounded_square_as_the_reference(level, square):
    rows = [(("-1",), 1), (("0",), 0), (("1",), 1), ((level,), square)] * 2
    predictor = _fit_rows(rows, numeric=("A",), model="full_quadratic").predictor
    assert [row[-1] for row in predictor.fit.x if row[1] == float(level)] == [square, square]
    assert monomial_columns(np.array([[float(level)]]), [(2,)])[0, 0] == square
    result = _check(predictor, [], level, "0")
    assert result["center"]["estimate"] == square
    assert result["tolerance"]["status"] == "pass"
