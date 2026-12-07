"""Comparison critical-value budgets per response and per read."""

import numpy as np
import pytest
from scipy.stats import multivariate_t, studentized_range

from app.core.response_objective import ResponseObjective
from app.services.study_effects import Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.study_effects_contrasts import ComparisonPlan
from app.services.study_effects_critical_values import ComparisonBudget, ComparisonCriticals
from app.services.study_effects_matrix import Refusal, RefusalReason


def _unbalanced_two_factor_hsu(levels, budget=None):
    rng = np.random.default_rng(levels * 10 + 2)
    units = [
        StudyUnit(
            f"u{u}",
            "1",
            {name: f"{name}{int(rng.integers(levels))}" for name in "AB"},
            (float(rng.normal()),),
            True,
        )
        for u in range(levels * levels * 2)
    ]
    units += [
        StudyUnit(
            f"fill-{name}{level}",
            "1",
            {other: f"{name}{level}" if other == name else f"{other}0" for other in "AB"},
            (float(rng.normal()),),
            True,
        )
        for name in "AB"
        for level in range(levels)
    ]
    return fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE, budget=budget),
    )


def test_two_five_level_hsu_factors_fit_within_the_response_limit():
    fit = _unbalanced_two_factor_hsu(5)

    assert isinstance(fit, StudyEffects)
    assert {effect.factor for effect in fit.effects if effect.adjustment == "hsu"} == {"A", "B"}


def test_a_short_read_budget_refuses_a_response_instead_of_changing_its_critical_values():
    alone = _unbalanced_two_factor_hsu(5)
    after_others = _unbalanced_two_factor_hsu(5, ComparisonBudget(remaining=2_500))
    short = _unbalanced_two_factor_hsu(5, ComparisonBudget(remaining=1_000))

    assert isinstance(alone, StudyEffects)
    assert isinstance(after_others, StudyEffects)
    assert after_others.effects == alone.effects
    assert isinstance(short, Refusal)
    assert short.reason == RefusalReason.COMPARISON_FAMILY_TOO_LARGE


def test_an_expensive_product_family_is_refused():
    loadings = np.r_[np.linspace(-0.99999, -0.9, 250), np.linspace(0.9, 0.9999, 249)]
    shape = np.outer(loadings, loadings)
    np.fill_diagonal(shape, 1)

    assert ComparisonCriticals(1, 0.05).admit(shape, one_sided=True) is None


def test_each_response_and_the_whole_read_have_a_comparison_budget():
    budget = ComparisonBudget()
    counts = iter(range(3, 100))
    for _ in range(3):
        response = ComparisonCriticals(12, 0.05, budget)
        assert all(response.admit_tukey(next(counts)) for _ in range(9))
        assert not response.admit_tukey(next(counts))
        response.charge_response()

    last = ComparisonCriticals(12, 0.05, budget)

    assert not last.admit_tukey(next(counts))
    assert last.admit_tukey(3)


def test_a_read_reuses_its_critical_value_through_process_cache_eviction(monkeypatch):
    shape = np.array([[1.0, 0.2, 0.3], [0.2, 1.0, -0.1], [0.3, -0.1, 1.0]])
    budget = ComparisonBudget()
    first = ComparisonCriticals(12, 0.05, budget)
    family = first.admit(shape, one_sided=False)
    assert family is not None
    first.charge_response()
    critical = first.critical(family)

    monkeypatch.setattr(studentized_range, "ppf", lambda *args: 4.0)
    for count in range(2, 802):
        other_read = ComparisonCriticals(10_001, 0.05)
        assert other_read.admit_tukey(count)
        other_read.tukey_critical(count)

    def unexpected_integration(*args, **kwargs):
        pytest.fail("A charged family was integrated a second time in the same read.")

    monkeypatch.setattr(multivariate_t, "cdf", unexpected_integration)
    second = ComparisonCriticals(12, 0.05, budget)
    family = second.admit(shape, one_sided=False)
    assert family is not None
    assert second.critical(family) == critical
