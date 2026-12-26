"""Check the full quadratic fit and canonical analysis against the reference."""

import json
from decimal import Decimal
from itertools import product

import numpy as np
import pytest

from app.services.effects.fit import model as study_effects
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from tests.test_study_effects_reference import _assert_check, _fit, _fixture


def _term_name(factors):
    if len(factors) == 2 and factors[0] == factors[1]:
        return f"{factors[0]}^2"
    return ":".join(factors) or "block"


@pytest.fixture
def fitted_ols(monkeypatch):
    fits = []
    ols = study_effects.EffectsOLS

    def record_fit(*args, **kwargs):
        fit = ols(*args, **kwargs)
        fits.append(fit)
        return fit

    monkeypatch.setattr(study_effects, "EffectsOLS", record_fit)
    return fits


@pytest.mark.reference
@pytest.mark.parametrize(
    ("name", "classification"),
    [
        ("D1", "maximum"),
        ("D2", "maximum"),
        ("D3", "saddle"),
        ("D4", "maximum"),
        ("E", "maximum"),
        ("E2", "maximum"),
        ("E3", "maximum"),
        ("F", "maximum"),
        ("H3", "maximum"),
        ("K", "maximum"),
    ],
)
def test_quadratic_matches_the_reference(name, classification, fitted_ols, record_property):
    fixture = _fixture(name)
    inputs, expected = fixture["inputs"], fixture["expected"]["quadratic"]
    result = _fit(inputs, model="full_quadratic", numeric=True, authored=True)
    (fit,) = fitted_ols
    columns = ["intercept", *(_term_name(term.factors) for term in result.terms)]
    estimates, errors = zip(*(fit.estimate(row) for row in np.eye(len(columns))), strict=True)
    axial = 1.414213562373095 if name in ("E", "E2", "E3") else 1.0
    differences = {}

    def compare(quantity, actual, reference, *, rel=1e-9, abs_tol=1e-12):
        assert actual == pytest.approx(reference, rel=rel, abs=abs_tol), quantity
        difference = (
            abs(actual - reference) / abs(reference) if reference else abs(actual - reference)
        )
        differences[quantity] = max(differences.get(quantity, 0), difference)

    for column, term, estimate, error in zip(
        columns, ((), *(term.factors for term in result.terms)), estimates, errors, strict=True
    ):
        scale = axial ** len(term)
        compare("coefficient", estimate, expected["coefficients"][column] / scale)
        compare("SE", error, expected["coefficient_se"][column] / scale)
    assert (len(result.units), result.residual_df) == (expected["n"], expected["df"])
    compare("RSS", result.residual_sum_of_squares, expected["rss"])
    compare("residual SD", result.residual_sd, expected["s"])
    for label, term in zip(columns[1:], result.terms, strict=True):
        ref = expected["type_ii"][label]
        assert (term.numerator_df, term.denominator_df) == (ref["df"], expected["df"])
        compare("type II SS", term.sum_of_squares, ref["ss"])
        compare("type II F", term.f_statistic, ref["f"])
        compare("type II p", term.p_value, ref["p"], rel=1e-8)
        assert term.resolved == (ref["p"] < result.test_level)

    checks = result.fit_checks
    _assert_check(checks.pure_error, expected["pure_error"], None)
    _assert_check(checks.lack_of_fit, expected["lack_of_fit"], None)
    _assert_check(checks.curvature, expected["curvature"], "curvature_not_applicable")
    compare("pure error SS", checks.pure_error.sum_of_squares, expected["pure_error"]["ss"])
    compare("lack of fit SS", checks.lack_of_fit.sum_of_squares, expected["lack_of_fit"]["ss"])
    compare("lack of fit F", checks.lack_of_fit.f_statistic, expected["lack_of_fit"]["f"])
    compare("lack of fit p", checks.lack_of_fit.p_value, expected["lack_of_fit"]["p"], rel=1e-8)
    assert result.warnings == (["lack_of_fit_resolved"] if expected["lack_of_fit"]["warn"] else [])

    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == classification
    factor_defs = {item["name"]: item for item in inputs["factors"]}
    categories = [item["levels"] for item in inputs["factors"] if item["kind"] == "categorical"]
    for surface, ref, levels in zip(
        analysis.surfaces, expected["optima"].values(), product(*categories), strict=True
    ):
        assert surface.levels == list(levels)
        for actual, value in zip(analysis.eigenvalues, ref["eigenvalues"], strict=True):
            compare("eigenvalue", actual, value / axial**2)
        assert surface.stationary_point is not None
        for coordinate, coded in zip(surface.stationary_point, ref["stationary"], strict=True):
            compare("stationary coded", coordinate.coded, coded * axial, abs_tol=1e-7)
            planned = list(map(Decimal, factor_defs[coordinate.factor]["levels"]))
            low, high = min(planned), max(planned)
            natural = float((high + low + Decimal(str(coded)) * (high - low)) / 2)
            compare("stationary natural", float(coordinate.natural), natural)
            assert coordinate.in_range == (-1 <= coded <= 1)
    record_property("max_relative_difference", json.dumps(differences))


def test_rotatable_composite_defaults_to_the_factorial_step_quadratic(fitted_ols):
    result = _fit(_fixture("E")["inputs"], numeric=True)

    assert result.model == "full_quadratic"
    assert result.residual_df == 7
    (fit,) = fitted_ols
    assert fit.beta == pytest.approx(
        [4.7006, 0.9641285527528702, -0.008780330085890704, 0.065, -0.4012375, -0.3214875],
        abs=1e-12,
    )
    points = {tuple(point.levels): point.coded for point in result.design_points}
    assert points["3.25", "2.15"] == [1.0, 1.0]
    assert points["3.78847763108502350", "0.35"] == pytest.approx([1.414213562373095, 0.0])
    cells = {cell.levels: cell.estimate for cell in result.interaction_means["A", "B"]}
    assert [
        cells[point]
        for point in (
            ("1.95", "0.35"),
            ("3.25", "2.15"),
            ("3.25", "0.35"),
            ("3.78847763108502350", "2.15"),
        )
    ] == pytest.approx([4.7006, 4.998223222666992, 5.263491052752872, 5.02326472664263])


def test_the_default_quadratic_drops_back_when_responses_leave_no_error_df():
    inputs = _fixture("E")["inputs"]
    for row in inputs["units"][6:]:
        row["response"] = None

    result = _fit(inputs, numeric=True)
    assert (result.model, result.residual_df) == ("two_factor_interactions", 2)
    refused = _fit(inputs, numeric=True, model="full_quadratic", kind=Refusal)
    assert refused.reason == "no_residual_degrees_of_freedom"


def test_missing_corner_correlates_the_square_and_interaction(fitted_ols, record_property):
    result = _fit(_fixture("D4")["inputs"], model="full_quadratic", numeric=True, authored=True)
    (fit,) = fitted_ols
    columns = ["intercept", *(_term_name(term.factors) for term in result.terms)]
    r = np.corrcoef(fit.x[:, columns.index("A^2")], fit.x[:, columns.index("A:B")])[0, 1]
    reference = -0.09174698042719671
    assert r == pytest.approx(reference, rel=1e-9, abs=1e-12)
    record_property("relative_correlation_difference", float(abs(r - reference) / abs(reference)))


@pytest.mark.parametrize("name", ["G", "G2", "H2", "A1"])
def test_quadratic_refuses_with_the_first_dependency_or_insufficient_df(name):
    fixture = _fixture(name)
    result = _fit(
        fixture["inputs"], kind=Refusal, model="full_quadratic", numeric=True, authored=True
    )
    expected = fixture["expected"].get("quadratic")
    if name == "A1":
        assert (result.reason, result.factors) == ("rank_deficient", ("B", "B"))
    else:
        assert result.reason == expected["refusal"]
        if result.reason == "rank_deficient":
            assert _term_name(result.factors) == expected["term"]


def test_saturated_quadratic_checks_residual_df_before_aliased_squares():
    corners_with_centers = _fixture("A1")["inputs"]
    inputs = {**corners_with_centers, "units": corners_with_centers["units"][:10]}
    result = _fit(inputs, kind=Refusal, model="full_quadratic", numeric=True)

    assert result.reason == "no_residual_degrees_of_freedom"


@pytest.mark.parametrize("response_multiplier", [3600, 1 / 3600])
@pytest.mark.parametrize(
    ("second_order", "classification"),
    [(-2.0, "saddle"), (2.0, "minimum"), (5e-10, "ridge")],
)
def test_constructed_surfaces_classify_curvature_in_either_response_unit(
    second_order, classification, response_multiplier
):
    response_scale = 1e-10 * response_multiplier
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(20 + 8 * a), "B": str(100 + 20 * b)},
            [response_scale * (4 + (a - 0.25) ** 2 + second_order * (b + 0.5) ** 2)],
            True,
        )
        for i, (a, b) in enumerate(product((-1, 0, 1), repeat=2))
        if (a, b) != (1, 1)
    ]
    result = fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="full_quadratic",
        declared_numeric={"A", "B"},
    )

    assert isinstance(result, StudyEffects)
    assert result.cells[0].estimate / response_scale == pytest.approx(
        4 + 2 / 3 + 0.25**2 + second_order * (2 / 3 + 0.5**2)
    )
    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == classification
    assert [value / response_scale for value in analysis.eigenvalues] == pytest.approx(
        sorted([1, second_order]), abs=1e-12
    )
    (surface,) = analysis.surfaces
    if classification == "ridge":
        assert surface.stationary_point is None
    else:
        assert surface.stationary_point is not None
        assert [item.coded for item in surface.stationary_point] == pytest.approx([0.25, -0.5])
        assert [float(item.natural) for item in surface.stationary_point] == pytest.approx([22, 90])


def test_zero_curvature_is_a_ridge():
    inputs = _fixture("E")["inputs"]
    for unit in inputs["units"]:
        unit["response"] = 0.0
    result = _fit(inputs, model="full_quadratic", numeric=True)

    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == "ridge"
    (surface,) = analysis.surfaces
    assert surface.stationary_point is None


@pytest.mark.reference
@pytest.mark.parametrize(
    ("response_scale", "a_slope", "b_slope"),
    [(1e-3, 3, -2), (1, 3, -2), (1e4, 3, -2), (1, 0, 0)],
    ids=["linear-small", "linear", "linear-large", "constant"],
)
def test_affine_responses_have_no_canonical_stationary_point(response_scale, a_slope, b_slope):
    levels = (-1, 0, 1)
    inputs = {
        "factors": [
            {"name": name, "kind": "numeric", "levels": list(map(str, levels))}
            for name in ("A", "B")
        ],
        "units": [
            {
                "id": str(i),
                "block": None,
                "levels": [str(a), str(b)],
                "response": response_scale * (4 + a_slope * a + b_slope * b),
            }
            for i, (a, b) in enumerate(product(levels, repeat=2))
        ],
        "test_level": 0.05,
        "power": 0.8,
    }
    result = _fit(inputs, model="full_quadratic", numeric=True, authored=True)

    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == "ridge"
    (surface,) = analysis.surfaces
    assert surface.stationary_point is None


# The clones share their curvature. In L a slope of 2**34 is far larger, which says nothing about R.
@pytest.mark.reference
def test_a_steep_category_does_not_make_the_surface_a_ridge():
    levels = ("-1", "0", "1")
    settings = [(a, b, clone) for a, b, clone in product(levels, levels, "LR")]
    inputs = {
        "factors": [
            *({"name": name, "kind": "numeric", "levels": list(levels)} for name in "AB"),
            {"name": "Clone", "kind": "categorical", "levels": ["L", "R"]},
        ],
        "units": [
            {
                "id": str(i),
                "block": None,
                "levels": list(setting),
                "response": (2.0**34 if setting[2] == "L" else 0.5) * float(setting[0])
                - float(setting[0]) ** 2
                - float(setting[1]) ** 2,
            }
            for i, setting in enumerate(settings)
        ],
        "test_level": 0.05,
        "power": 0.8,
    }
    result = _fit(inputs, model="full_quadratic", numeric=True, authored=True)

    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == "maximum"
    stationary = {
        tuple(surface.levels): [coordinate.coded for coordinate in surface.stationary_point]
        for surface in analysis.surfaces
    }
    assert stationary[("R",)] == pytest.approx([0.25, 0], abs=1e-6)
    assert stationary[("L",)] == pytest.approx([2.0**33, 0], rel=1e-6, abs=1e-6)


@pytest.mark.reference
@pytest.mark.parametrize("intercept", [0, 1e6, 1e8])
@pytest.mark.parametrize(
    ("a_square", "classification", "eigenvalues", "stationary"),
    [(-0.01, "maximum", [-0.02, -0.01], [50, -25]), (0, "ridge", [-0.02, 0], None)],
    ids=["curved", "flat-in-A"],
)
def test_adding_a_constant_to_the_response_keeps_the_classification(
    intercept, a_square, classification, eigenvalues, stationary
):
    levels = (-1, 0, 1)
    inputs = {
        "factors": [
            {"name": name, "kind": "numeric", "levels": list(map(str, levels))}
            for name in ("A", "B")
        ],
        "units": [
            {
                "id": str(i),
                "block": None,
                "levels": [str(a), str(b)],
                "response": intercept + a - b + a_square * a**2 - 0.02 * b**2,
            }
            for i, (a, b) in enumerate(product(levels, repeat=2))
        ],
        "test_level": 0.05,
        "power": 0.8,
    }
    result = _fit(inputs, model="full_quadratic", numeric=True, authored=True)

    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == classification
    assert analysis.eigenvalues == pytest.approx(eigenvalues, abs=1e-6)
    (surface,) = analysis.surfaces
    if stationary is None:
        assert surface.stationary_point is None
    else:
        assert surface.stationary_point is not None
        assert [item.coded for item in surface.stationary_point] == pytest.approx(
            stationary, rel=1e-5
        )
