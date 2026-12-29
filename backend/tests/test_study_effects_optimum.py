"""Verify the supported Effects search against the independent reference."""

from dataclasses import replace
from decimal import Decimal
from uuid import UUID, uuid4

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects import EffectsFit
from app.services.effects.fit.optimum import ResponseConstraint, search_optima
from app.services.effects.fit.prediction_read import named_prediction
from app.services.effects.fit.predictions import EffectsPredictor
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.designs import ordered_labels
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_effects_reference import _compare
from tests.test_effects_reference_optima import _plant
from tests.test_study_effects_reference import FIXTURES, _fixture

REFERENCE_OPTIMA = [
    (path.stem, model)
    for path in sorted(FIXTURES.glob("*.json"))
    for model, expected in _fixture(path.stem)["expected"].items()
    if "optima" in expected
]


def _check_support(optimum):
    support = optimum["prediction"]["support"]
    assert support["status"] in ("tested", "untested")
    assert support["leverage"] <= support["max_leverage"] * (1 + 1e-9)


def test_constrained_search_requires_the_same_fitted_execution_block(effects_prediction_fit):
    inputs = _fixture("E2")["inputs"]
    objective, _ = effects_prediction_fit(inputs, model="full_quadratic")
    for row in inputs["units"]:
        if row["block"] == "late":
            row["block"] = "other"
    limited, _ = effects_prediction_fit(inputs, model="full_quadratic")
    limit = AnalysisPlanResponseLimit(response_id=uuid4(), upper=8)

    def search(block):
        return search_optima(
            *objective,
            model="full_quadratic",
            objective=ResponseObjective.MAXIMIZE,
            limits=[ResponseConstraint(EffectsPredictor(*limited), limit)],
            block=block,
        )

    assert not search(None)
    assert not search("late")
    assert search("early")[()]["prediction"]["estimate"] == pytest.approx(5.252600, abs=1e-6)


def _search(effects_prediction_fit, inputs, *, model="full_quadratic"):
    fit, _ = effects_prediction_fit(inputs, model=model)
    objective = ResponseObjective(inputs.get("objective", "descriptive"))
    results = search_optima(*fit, model=model, objective=objective)
    for optimum in results.values():
        _check_support(optimum)
    return results


@pytest.mark.parametrize(("name", "model"), REFERENCE_OPTIMA)
def test_optima_match_every_reference_fixture(effects_prediction_fit, name, model):
    fixture = _fixture(name)
    inputs = fixture["inputs"]
    expected = fixture["expected"][model]["optima"]
    fit, _ = effects_prediction_fit(inputs, model="full_quadratic")
    design = fit[0]
    actual = search_optima(
        *fit, model="full_quadratic", objective=ResponseObjective(inputs["objective"])
    )
    assert len(actual) == len(expected)
    for cell, reference in expected.items():
        path = (name, model, "optima", cell)
        numeric, category, point = {}, {}, []
        for factor in inputs["factors"]:
            factor_name = factor["name"]
            if factor["kind"] == "numeric":
                numeric[factor_name] = (factor["levels"], len(point))
                point.append(0.0)
            else:
                levels = ordered_labels(factor["levels"])
                indicators = reference["coded"][len(point) : len(point) + len(levels) - 1]
                level = levels[1 + indicators.index(1)] if 1 in indicators else levels[0]
                category[factor_name] = level
                point.extend(indicators)
        optimum = actual[tuple(category.values())]
        assert optimum is not None
        _check_support(optimum)
        for factor_name, (levels, index) in numeric.items():
            low, high = map(Decimal, (levels[0], levels[-1]))
            midpoint = (low + high) / 2
            half_range = (high - low) / 2
            expected_natural = midpoint + half_range * Decimal(str(reference["coded"][index]))
            assert float(optimum["natural"][factor_name]) == pytest.approx(
                float(expected_natural), abs=float(half_range) * 1e-6
            )
            # The application codes axial designs by factorial levels.
            point[index] = float(optimum["coded"][factor_name]) * float(
                design.coding[factor_name].half_range / half_range
            )
        for factor_name, level in category.items():
            assert optimum["coded"][factor_name] == optimum["natural"][factor_name] == level
        _compare(point, reference["coded"], (*path, "coded"))
        expected_prediction = reference["prediction"]
        for field in ("estimate", "confidence", "prediction", "one_sided", "support"):
            _compare(
                optimum["prediction"][field],
                expected_prediction[field],
                (*path, "prediction", field),
            )
        assert optimum["prediction"]["block"] is None
        assert optimum["prediction"]["runs"] == 1
        assert (optimum["on_leverage_boundary"] or optimum["on_box_face"]) == reference["boundary"]
        assert optimum["label"].lower() == reference["label"]


@pytest.mark.reference
@pytest.mark.parametrize("response_scale", [1, 1e-12])
@pytest.mark.parametrize("objective_type", [str, ResponseObjective])
@pytest.mark.parametrize(
    ("objective", "coded", "estimate"),
    [
        ("maximize", (0.887968, 0.638903, 0.959097), 6.538886),
        ("minimize", (-0.891563, -0.961130, -0.629029), 2.742206),
    ],
)
def test_box_behnken_optimum_lies_on_the_leverage_boundary(
    effects_prediction_fit, objective_type, objective, coded, estimate, response_scale
):
    inputs = _fixture("F")["inputs"]
    for unit in inputs["units"]:
        unit["response"] *= response_scale
    fit, _ = effects_prediction_fit(inputs, model="full_quadratic")
    optimum = search_optima(*fit, model="full_quadratic", objective=objective_type(objective))[()]
    assert optimum is not None
    _check_support(optimum)

    assert tuple(optimum["coded"].values()) == pytest.approx(coded, abs=1e-6)
    assert optimum["prediction"]["estimate"] / response_scale == pytest.approx(estimate, abs=1e-6)
    assert optimum["prediction"]["support"]["leverage"] == pytest.approx(0.75, abs=1e-6)
    assert optimum["on_leverage_boundary"]
    assert not optimum["on_box_face"]


@pytest.mark.reference
@pytest.mark.parametrize(("constrain", "code"), [(False, -5 / 3), (True, -5 / 9)])
def test_check_settings_preserves_the_exact_fitted_face(prepared_studies, constrain, code):
    factors = [ActiveFactor(uuid4(), name, 1, "numeric") for name in "AB"]
    primary = prepared_studies.response("Yield")
    other = prepared_studies.response("Acetate").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE, "is_primary": False, "position": 2}
    )
    points = [(a, b) for a in (12, 18) for b in (-3, 3)]
    points += [(10, 0), (20, 0), (15, -5), (15, 5), (15, 0)]
    if constrain:
        points += [(6, 0), (24, 0)]
    runs = [
        prepared_studies.run(
            {
                primary.id: float(30 - a - b**2),
                other.id: (1.0 + (0.01 if i % 2 else -0.01)) if 10 <= a <= 20 else None,
            },
            {factors[0].id: str(a), factors[1].id: str(b)},
            id=UUID(int=i),
        )
        for i, (a, b) in enumerate(points, 1)
    ]
    study = prepared_studies.study([primary, other], runs)
    limits = {other.id: AnalysisPlanResponseLimit(response_id=other.id, upper=2)}
    plan = replace(
        EFFECTS_PLAN, model="full_quadratic", response_limits=limits, constrain_candidates=constrain
    )
    result, predictors, _ = study_effects(study, factors, prepared_studies.raw(study), plan)
    fit = result.responses[0].fit
    assert isinstance(fit, EffectsFit)
    [candidate] = fit.model_dump(mode="json")["candidates"]
    [limit] = candidate["limits"]
    assert candidate["coded"]["A"] == code
    assert candidate["natural"]["A"] == "10"
    assert candidate["on_box_face"]
    setting = [f"{f.id}:{candidate['natural'][f.name]}" for f in factors]
    for response, expected in zip(
        result.responses, [candidate["prediction"], limit["prediction"]], strict=True
    ):
        key = response.response_id
        checked = named_prediction(
            response, predictors[key], limits.get(key), result.factor_ids, setting, None
        ).model_dump(mode="json")
        prediction = checked["prediction"]
        assert prediction["coded"] == candidate["coded"]
        assert prediction["support"]["status"] == expected["support"]["status"]
        assert prediction["support"]["status"] in ("tested", "untested")
        if key == other.id:
            assert checked["limit"]["verdict"] == limit["verdict"] == "pass"
            assert checked["limit"]["bounds"] == limit["bounds"]


@pytest.mark.reference
def test_strict_lower_limit_excludes_the_closed_boundary_minimum(effects_prediction_fit):
    inputs = _fixture("F")["inputs"]
    primary = _plant(inputs, lambda x: (x[0] + 0.75) ** 2 + x[1] ** 2 + x[2] ** 2)
    limited = _plant(inputs, lambda x: x[0])
    # Add tiny center-point noise so prediction intervals are defined while the boundary sits near A = 0.
    limited["units"] = [
        unit | {"response": unit["response"] + (1e-4 if i == 12 else -1e-4 if i == 14 else 0.0)}
        for i, unit in enumerate(limited["units"])
    ]
    fit, _ = effects_prediction_fit(primary, model="full_quadratic")
    other, _ = effects_prediction_fit(limited, model="full_quadratic")
    predictor = EffectsPredictor(*other)
    one_sided = predictor.predict({"A": 0.0, "B": 0.0, "C": 0.0})["one_sided"]
    assert one_sided is not None
    boundary = one_sided[0]
    constraint = ResponseConstraint(
        predictor, AnalysisPlanResponseLimit(response_id=uuid4(), lower=boundary)
    )
    result = search_optima(
        *fit,
        model="full_quadratic",
        objective=ResponseObjective.MINIMIZE,
        limits=[constraint],
    )[()]
    assert result is not None
    assert not constraint.passes({"A": 0.0, "B": 0.0, "C": 0.0}, None)
    assert constraint.passes(result["coded"], None)
    assert 0 < float(result["coded"]["A"]) < 1e-4
    assert Decimal(result["natural"]["A"]) > Decimal("1.95")
    assert result["prediction"]["estimate"] == pytest.approx(0.5625, abs=1e-4)


@pytest.mark.reference
def test_constrained_search_finds_an_interior_or_stationary_optimum_per_level(
    effects_prediction_fit,
):
    inputs = {
        "factors": [
            {"name": "X", "kind": "numeric", "levels": ["-1", "0", "1"]},
            {"name": "Group", "kind": "categorical", "levels": ["M", "N"]},
        ],
        "units": [
            {
                "id": f"{group}-{x}-{error}",
                "block": None,
                "levels": [str(x), group],
                "response": float(peak - x * x + error),
            }
            for group, peak in [("M", 5), ("N", 1)]
            for x in (-1, 0, 1)
            for error in (-2, 2)
        ],
        "test_level": 0.05,
        "power": 0.8,
    }
    fit, _ = effects_prediction_fit(inputs, model="full_quadratic")
    limit = AnalysisPlanResponseLimit(response_id=uuid4(), upper=10.25)
    constraint = ResponseConstraint(EffectsPredictor(*fit), limit)
    optima = search_optima(
        *fit, model="full_quadratic", objective=ResponseObjective.MAXIMIZE, limits=[constraint]
    )
    # R predict.lm(interval = "prediction", level = 0.9) for 5 - x^2 +- 2 (M) and
    # 1 - x^2 +- 2 (N) gives the negative 95% one-sided upper-bound root -0.62544785 in M.
    for group, expected in [("M", -0.62544785), ("N", 0)]:
        optimum = optima[(group,)]
        assert optimum is not None
        point = optimum["coded"]
        assert point["Group"] == group
        assert point["X"] == pytest.approx(expected, abs=1e-6)
        assert constraint.passes(point, None)


def test_box_optimum_is_outside_the_supported_region(effects_prediction_fit):
    inputs = _fixture("F")["inputs"]
    fit, _ = effects_prediction_fit(inputs, model="full_quadratic")
    setting = {"A": 1, "B": 0.784, "C": 1}
    box = EffectsPredictor(*fit).predict(setting)
    optimum = search_optima(*fit, model="full_quadratic", objective=ResponseObjective.MAXIMIZE)[()]

    assert optimum is not None
    _check_support(optimum)
    assert box["support"]["leverage"] == pytest.approx(1.0828, abs=5e-5)
    assert box["support"]["status"] == "hidden_extrapolation"
    assert optimum["coded"] != setting


@pytest.mark.parametrize("direction", [(1, 1, 1), (-1, 1, -1)])
def test_corner_seeking_surfaces_stay_inside_box_behnken_support(effects_prediction_fit, direction):
    inputs = _fixture("F")["inputs"]
    planted = _plant(inputs, lambda x: 4.0 + x @ x + x @ direction)
    optimum = _search(effects_prediction_fit, planted)[()]

    assert min(map(abs, optimum["coded"].values())) < 1 - 1e-9
    assert optimum["prediction"]["estimate"] > 8


@pytest.mark.parametrize("missing", [False, True])
def test_run_design_point_label_requires_a_fitted_unit(effects_prediction_fit, missing):
    inputs = _fixture("D1")["inputs"]
    planted = _plant(
        inputs,
        lambda x: None if missing and not x.any() else 7 - 0.33 * (x @ x) + 0.12 * np.prod(x),
    )
    optimum = _search(effects_prediction_fit, planted)[()]

    assert tuple(optimum["coded"].values()) == pytest.approx((0, 0, 0), abs=1e-9)
    assert optimum["label"] == ("Predicted, not run" if missing else "Run design point")


def test_optimum_uses_lexicographically_smallest_equivalent_setting(effects_prediction_fit):
    inputs = _fixture("D1")["inputs"]
    planted = _plant(
        inputs, lambda x: 5 + 0.4 * x[0] - 0.2 * x[1] - 0.8 * x[0] ** 2 - 0.5 * x[1] ** 2
    )
    optimum = _search(effects_prediction_fit, planted)[()]

    assert tuple(optimum["coded"].values()) == pytest.approx((0.25, -0.2, -1), abs=1e-6)
    assert optimum["prediction"]["estimate"] == pytest.approx(5.07)


@pytest.mark.parametrize(
    ("model", "objective"),
    [("main_effects", "maximize"), ("full_quadratic", "descriptive")],
)
def test_only_full_quadratic_optimizing_responses_are_searched(
    effects_prediction_fit, model, objective
):
    inputs = _fixture("F")["inputs"] | {"objective": objective}
    assert _search(effects_prediction_fit, inputs, model=model) == {}


@pytest.mark.reference
def test_a_curvature_below_fit_precision_leaves_the_setting_to_the_tie_rule(
    effects_prediction_fit,
):
    inputs = _fixture("D1")["inputs"]
    planted = _plant(
        inputs,
        lambda x: (
            5
            + 0.4 * x[0]
            - 0.2 * x[1]
            - 0.8 * x[0] ** 2
            - 0.5 * x[1] ** 2
            - 1e-12 * (x[2] - 0.1) ** 2
        ),
    )
    optimum = _search(effects_prediction_fit, planted)[()]

    assert tuple(optimum["coded"].values()) == pytest.approx((0.25, -0.2, -1), abs=1e-6)
