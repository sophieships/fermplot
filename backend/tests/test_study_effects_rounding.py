"""Check floating-point boundaries in Effects fits."""

from itertools import product

import numpy as np
import pytest

from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.ols import EffectsOLS, unsupported_term
from app.services.effects.fit.outliers import OutlierTest
from app.services.effects.fit.result import Scale, StudyEffects

pytestmark = pytest.mark.core

LEVELS = {"A": ("lo", "hi"), "B": ("x", "y", "z")}


def test_rank_tolerance_accepts_and_refuses_on_either_side_of_the_cutoff():
    matrix = np.eye(4, 2)
    matrix[1, 1] = 1e-15
    assert unsupported_term(matrix, [2]) is None
    fit = EffectsOLS(matrix, np.array([3.0, 5.0, 0.0, 0.0]), log_scale=False, test_level=0.05)
    assert fit.interval(np.array([0.0, 1e-15])) == pytest.approx((5.0, 5.0, 5.0))

    matrix[1, 1] = 8e-16
    assert unsupported_term(matrix, [2]) == 0


def _fit(value, scale=Scale.RAW) -> StudyEffects:
    units = [
        StudyUnit(
            f"{block}-{a}-{b}-{copy}", block, {"A": a, "B": b}, [value(block, a, b, copy)], True
        )
        for block, a, b, copy in product("12", LEVELS["A"], LEVELS["B"], range(2))
    ]
    result = fit_study_effects(units, ("A", "B"), scale, test_level=0.05, power=0.80)
    assert isinstance(result, StudyEffects), result
    return result


def _wobble(block, a, b, copy):
    return (1 + int(block) + 2 * LEVELS["A"].index(a) + 3 * LEVELS["B"].index(b) + copy) * 1e-15


@pytest.mark.parametrize("scale", list(Scale))
def test_a_constant_response_has_no_effect_and_no_term(scale):
    result = _fit(lambda *unit: 3.3 * (1 + _wobble(*unit)), scale)

    assert result.residual_sum_of_squares == 0
    assert result.residual_sd == 0
    assert [(term.sum_of_squares, term.f_statistic, term.p_value) for term in result.terms] == [
        (0, 0, 1)
    ] * 4
    assert not any(term.resolved for term in result.terms)
    null = 1 if scale is Scale.LOG else 0
    assert {(effect.estimate, effect.low, effect.high) for effect in result.effects} == {
        (null, null, null)
    }
    assert not any(effect.resolved for effect in result.effects)
    assert result.outlier_test == "zero_residual_sum_of_squares"


def test_an_exact_fit_keeps_its_real_terms_and_drops_the_rounding():
    def value(block, a, b, copy):
        planted = 7.1 + 0.3 * LEVELS["A"].index(a) + 0.7 * (block == "2")
        return planted * (1 + _wobble(block, a, b, copy))

    result = _fit(value)

    terms = {term.factors: term for term in result.terms}
    assert result.residual_sum_of_squares == 0
    assert terms[()].f_statistic == terms[("A",)].f_statistic == float("inf")
    assert terms[()].resolved and terms[("A",)].resolved
    assert (terms[("B",)].sum_of_squares, terms[("B",)].f_statistic) == (0, 0)
    assert (terms[("A", "B")].sum_of_squares, terms[("A", "B")].f_statistic) == (0, 0)
    effects = {(effect.factor, effect.level): effect for effect in result.effects}
    assert effects[("A", "lo")].estimate == pytest.approx(-0.3)
    assert effects[("A", "lo")].resolved
    assert effects[(None, "2")].estimate == pytest.approx(0.7)
    assert [effects[("B", level)].estimate for level in ("y", "z")] == [0, 0]
    assert not any(effects[("B", level)].resolved for level in ("y", "z"))


def test_a_small_real_residual_is_kept():
    result = _fit(lambda block, a, b, copy: 5.0 + 1e-6 * copy)

    assert result.residual_sum_of_squares == pytest.approx(12 * 2 * (0.5e-6) ** 2, rel=1e-3)
    assert isinstance(result.outlier_test, OutlierTest)


@pytest.mark.parametrize("value", [0.1, 2.0, 3.3, 7.77, 12.5, 1234.5678])
def test_identical_values_fit_exactly_on_any_arithmetic(value):
    units = [
        StudyUnit(str(index), None, {"Dose": "1" if index < 2 else "2"}, [value], True)
        for index in range(4)
    ]

    result = fit_study_effects(units, ("Dose",), Scale.RAW, test_level=0.05, power=0.80)

    assert isinstance(result, StudyEffects), result
    (term,) = result.terms
    assert (result.residual_sum_of_squares, term.sum_of_squares, term.f_statistic) == (0, 0, 0)
    assert not term.resolved
    assert _fit(lambda *unit: value).residual_sum_of_squares == 0
