"""Check the full quadratic fit and canonical analysis against the reference."""

import json
from decimal import Decimal
from itertools import product

import numpy as np
import pytest

from app.services import study_effects
from app.services.study_effects import Refusal, Scale, StudyEffects, StudyUnit, fit_study_effects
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


@pytest.mark.core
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
    differences = {}

    def compare(quantity, actual, reference, *, rel=1e-9, abs_tol=1e-12):
        assert actual == pytest.approx(reference, rel=rel, abs=abs_tol), quantity
        difference = (
            abs(actual - reference) / abs(reference) if reference else abs(actual - reference)
        )
        differences[quantity] = max(differences.get(quantity, 0), difference)

    for column, estimate, error in zip(columns, estimates, errors, strict=True):
        compare("coefficient", estimate, expected["coefficients"][column])
        compare("SE", error, expected["coefficient_se"][column])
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
            compare("eigenvalue", actual, value)
        assert surface.stationary_point is not None
        for coordinate, coded in zip(surface.stationary_point, ref["stationary"], strict=True):
            compare("stationary coded", coordinate.coded, coded, abs_tol=1e-7)
            planned = list(map(Decimal, factor_defs[coordinate.factor]["levels"]))
            low, high = min(planned), max(planned)
            natural = float((high + low + Decimal(str(coded)) * (high - low)) / 2)
            compare("stationary natural", float(coordinate.natural), natural)
            assert coordinate.in_range == (-1 <= coded <= 1)
    record_property("max_relative_difference", json.dumps(differences))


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


@pytest.mark.parametrize(
    ("second_order", "classification"),
    [(-2.0, "saddle"), (2.0, "minimum"), (5e-10, "ridge")],
)
def test_constructed_surfaces_classify_the_fitted_curvature(second_order, classification):
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(a), "B": str(b)},
            [4 + (a - 0.25) ** 2 + second_order * (b + 0.5) ** 2],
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
    assert result.cells[0].estimate == pytest.approx(
        4 + 2 / 3 + 0.25**2 + second_order * (2 / 3 + 0.5**2)
    )
    analysis = result.canonical_analysis
    assert analysis is not None and analysis.classification == classification
    assert analysis.eigenvalues == pytest.approx(sorted([1, second_order]), abs=1e-12)
    (surface,) = analysis.surfaces
    if classification == "ridge":
        assert surface.stationary_point is None
    else:
        assert surface.stationary_point is not None
        assert [item.coded for item in surface.stationary_point] == pytest.approx([0.25, -0.5])
