"""Comparison critical-value budgets and caching."""

import math
from uuid import uuid4

import numpy as np
import pytest
from scipy.stats import multivariate_t, studentized_range

from app.core.response_objective import ResponseObjective
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.critical_values import ComparisonCriticals, ComparisonValueCache
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies


def _unbalanced_two_factor_hsu(levels):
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
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )


def test_two_five_level_hsu_factors_fit_within_the_response_limit():
    fit = _unbalanced_two_factor_hsu(5)

    assert isinstance(fit, StudyEffects)
    assert {effect.factor for effect in fit.effects if effect.adjustment == "hsu"} == {"A", "B"}


def test_an_over_budget_response_leaves_room_for_the_next_response(prepared_studies):
    dose, feed = (ActiveFactor(uuid4(), name, 1) for name in ("Dose", "Feed"))
    peak = prepared_studies.response("Peak")
    other = prepared_studies.response("Other").model_copy(
        update={"objective": ResponseObjective.DESCRIPTIVE}
    )
    # Comparing the eight unbalanced doses with the best leaves too little for the feeds.
    runs = [
        prepared_studies.run(
            dict.fromkeys((peak.id, other.id), 3.0 + math.sin(i) / 2),
            {dose.id: f"D{i % 8}", feed.id: f"F{i % 5}"},
        )
        for i in range(14)
    ]
    study = prepared_studies.study([peak, other], runs)

    read, _, _ = study_effects(study, (dose, feed), prepared_studies.raw(study), EFFECTS_PLAN)

    refused, fitted = read.responses
    assert refused.refusal is not None
    assert refused.refusal.reason == "comparison_family_too_large"
    assert refused.refusal.factors == ["Feed"]
    assert (fitted.label, fitted.outcome) == ("Other", "fitted")


def _quadratic_rows(count):
    x = np.linspace(-1, 1, count)
    return np.column_stack((np.ones(count), x, x**2))


def _admit_controls(batch, rows):
    def correlations():
        for i, row in enumerate(rows):
            contrasts = np.delete(rows - row, i, axis=0)
            standardized = contrasts / np.linalg.norm(contrasts, axis=1, keepdims=True)
            yield standardized @ standardized.T

    return batch.admit_hsu(correlations(), rows)


def test_sixty_planar_controls_fit_in_the_remaining_budget_and_are_charged_once():
    batch = ComparisonCriticals(12, 0.05)
    assert all(batch.admit_tukey(count) for count in range(3, 11))

    first = _admit_controls(batch, _quadratic_rows(60))
    assert first is not None
    assert _admit_controls(batch, _quadratic_rows(60)) == first
    assert _admit_controls(batch, _quadratic_rows(61)) is None


def test_repeated_hsu_controls_share_one_simulation_charge():
    batch = ComparisonCriticals(12, 0.05)
    assert all(batch.admit_tukey(count) for count in range(3, 11))
    rows = np.column_stack((np.eye(9), np.arange(9)))

    first = _admit_controls(batch, rows)
    assert first is not None
    assert _admit_controls(batch, rows.copy()) == first
    assert not batch.admit_tukey(11)


def test_large_planar_control_families_still_have_a_bounded_cost():
    assert _admit_controls(ComparisonCriticals(12, 0.05), _quadratic_rows(200)) is None


def test_an_expensive_product_family_is_refused():
    loadings = np.r_[np.linspace(-0.99999, -0.9, 250), np.linspace(0.9, 0.9999, 249)]
    shape = np.outer(loadings, loadings)
    np.fill_diagonal(shape, 1)

    assert ComparisonCriticals(1, 0.05).admit(shape, one_sided=True) is None


def test_a_response_charges_each_distinct_family_once():
    criticals = ComparisonCriticals(12, 0.05)

    assert all(criticals.admit_tukey(count) for count in range(3, 12))
    assert not criticals.admit_tukey(12)
    assert criticals.admit_tukey(3)


def test_independent_blocks_share_one_full_family_reservation():
    criticals = ComparisonCriticals(14, 0.05)
    assert all(criticals.admit_tukey(count) for count in range(3, 10))
    blocks = np.array([0, 0, 0, 1, 1, 1, 1])
    shape = (np.eye(7) + 3 * (blocks[:, None] == blocks)) / 4

    first = criticals.admit(shape, one_sided=True)
    assert first is not None
    assert criticals.admit(shape, one_sided=True) == first
    assert criticals.admit(shape, one_sided=False) is None


def test_cached_families_are_charged_to_each_response():
    families = tuple(range(3, 13))
    warm_values: ComparisonValueCache = {}
    for batch in (families[:-1], families[-1:]):
        previous = ComparisonCriticals(12, 0.05, warm_values)
        for count in batch:
            assert previous.admit_tukey(count)
            previous.tukey_critical(count)
    assert len(warm_values) == len(families)

    cold = ComparisonCriticals(12, 0.05, {})
    warm = ComparisonCriticals(12, 0.05, warm_values)
    cold_admissions = [cold.admit_tukey(count) for count in families]
    warm_admissions = [warm.admit_tukey(count) for count in families]

    assert cold_admissions == warm_admissions == [True] * 9 + [False]
    assert cold._cost == warm._cost == 3_600


def test_a_read_reuses_its_critical_value_through_process_cache_eviction(monkeypatch):
    shape = np.eye(6)
    shape[0, 1] = shape[1, 0] = 0.2
    shape[1, 2] = shape[2, 1] = 0.1
    shape[2, 3] = shape[3, 2] = 0.3
    shape[4, 5] = shape[5, 4] = 0.4
    values = {}
    first = ComparisonCriticals(12, 0.05, values)
    family = first.admit(shape, one_sided=False)
    assert family is not None
    critical = first.critical(family)

    monkeypatch.setattr(studentized_range, "ppf", lambda *args: 4.0)
    for count in range(2, 802):
        other_read = ComparisonCriticals(10_001, 0.05)
        assert other_read.admit_tukey(count)
        other_read.tukey_critical(count)

    def unexpected_integration(*args, **kwargs):
        pytest.fail("A cached family was integrated a second time in the same read.")

    monkeypatch.setattr(multivariate_t, "cdf", unexpected_integration)
    second = ComparisonCriticals(12, 0.05, values)
    family = second.admit(shape, one_sided=False)
    assert family is not None
    assert second.critical(family) == critical
