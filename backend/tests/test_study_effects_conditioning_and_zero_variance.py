"""Reference tests for conditioning thresholds, per-stratum zero-variance floors, and strict alpha."""

import math
from decimal import Decimal

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.services.design_conditioning import column_normalized_svd
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal, RefusalReason, design_matrix
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.outliers import OutlierUnavailableReason
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign

pytestmark = pytest.mark.reference


def _collinear_units(delta: float) -> list[StudyUnit]:
    """Build a 3-factor design where A and B are collinear by ``delta`` and C is orthogonal."""
    rows = [
        (-1.0, -1.0, -1.0),
        (-1.0, -1.0 + delta, 1.0),
        (1.0, 1.0, -1.0),
        (1.0, 1.0 - delta, 1.0),
        (-1.0, -1.0 + delta, -1.0),
        (-1.0, -1.0, 1.0),
        (1.0, 1.0 - delta, -1.0),
        (1.0, 1.0, 1.0),
    ]
    noise = (0.05, -0.05, 0.04, -0.04, -0.03, 0.03, -0.02, 0.02)
    return [
        StudyUnit(
            f"u{i}",
            None,
            {"A": str(Decimal(str(a))), "B": str(Decimal(str(b))), "C": str(Decimal(str(c)))},
            [10.0 + 2.0 * a - 1.5 * b + 3.0 * c + err],
            True,
        )
        for i, ((a, b, c), err) in enumerate(zip(rows, noise, strict=True))
    ]


def _condition_number(units: list[StudyUnit]) -> float:
    design = StudyEffectsDesign(
        units, ("A", "B", "C"), "main_effects", numeric_factors=("A", "B", "C")
    )
    matrix = design_matrix(design.design, design.cells)
    svd = column_normalized_svd(matrix)
    return float(svd.singular[0] / svd.singular[-1])


def test_well_conditioned_design_fits_without_collinearity_warning():
    units = _collinear_units(delta=0.5)
    assert _condition_number(units) <= 100.0
    fit = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=("A", "B", "C"),
    )
    assert isinstance(fit, StudyEffects)
    assert "collinear_design" not in fit.warnings
    assert fit.collinear_factors == ()


def test_moderately_collinear_design_warns_and_names_only_collinear_factors():
    units = _collinear_units(delta=1e-3)
    kappa = _condition_number(units)
    assert 100.0 < kappa <= 1e6
    fit = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=("A", "B", "C"),
    )
    assert isinstance(fit, StudyEffects)
    assert "collinear_design" in fit.warnings
    assert set(fit.collinear_factors) == {"A", "B"}
    assert "C" not in fit.collinear_factors


def test_severely_collinear_design_is_refused_above_condition_limit():
    units = _collinear_units(delta=1e-7)
    assert _condition_number(units) > 1e6
    refusal = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=("A", "B", "C"),
    )
    assert isinstance(refusal, Refusal)
    assert refusal.reason is RefusalReason.COLLINEAR_DESIGN
    assert set(refusal.factors) == {"A", "B"}
    assert "C" not in refusal.factors


def test_plain_qr_accuracy_stays_within_1e_9_up_to_condition_limit():
    units = _collinear_units(delta=1e-4)
    kappa = _condition_number(units)
    assert 1e3 < kappa <= 1e6
    fit = fit_study_effects(
        units,
        ("A", "B", "C"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=("A", "B", "C"),
    )
    assert isinstance(fit, StudyEffects) and fit.predictor is not None
    x = fit.predictor.fit.x
    y = fit.predictor.fit.y
    ref_beta, *_ = np.linalg.lstsq(x, y, rcond=None)
    ref_resid = y - x @ ref_beta
    ref_sd = math.sqrt(float(ref_resid @ ref_resid) / fit.residual_df)
    assert fit.predictor.fit.centered_beta == pytest.approx(ref_beta, rel=1e-9, abs=1e-9)
    assert fit.residual_sd == pytest.approx(ref_sd, rel=1e-9, abs=1e-9)


def test_overall_zero_variance_keeps_estimates_and_withholds_tests_and_intervals():
    units = [
        StudyUnit(f"u{i}", None, {"A": level}, [value], True)
        for i, (level, value) in enumerate(
            [("low", 10.0), ("low", 10.0), ("high", 15.0), ("high", 15.0 + 1e-12)]
        )
    ]
    fit = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )
    assert isinstance(fit, StudyEffects) and fit.predictor is not None
    assert "no_measurable_residual_variation" in fit.warnings
    assert fit.residual_sd == 0.0
    assert all(term.p_value is None and term.resolved is None for term in fit.terms)
    assert all(cell.low is None and cell.high is None for cell in fit.cells)
    assert {cell.levels: cell.estimate for cell in fit.cells} == {
        ("low",): pytest.approx(10.0),
        ("high",): pytest.approx(15.0),
    }
    assert all(
        effect.low is None and effect.high is None and effect.resolved is None
        for effect in fit.effects
    )
    assert abs(fit.effects[0].estimate) == pytest.approx(5.0)
    pred = fit.predictor.predict({"A": "high"})
    assert pred["estimate"] == pytest.approx(15.0)
    assert pred["confidence"] is pred["prediction"] is pred["one_sided"] is None


def test_pure_error_zero_variance_withholds_lof_while_keeping_overall_tests():
    # Quadratic response fitted with main_effects: nonzero lack of fit, zero pure error.
    rows = [
        ("-1", 1.0),
        ("-1", 1.0),
        ("0", 5.0),
        ("0", 5.0 + 1e-12),
        ("1", 1.0),
        ("1", 1.0),
    ]
    units = [
        StudyUnit(f"u{i}", None, {"A": level}, [value], True, center=level == "0")
        for i, (level, value) in enumerate(rows)
    ]
    fit = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=("A",),
    )
    assert isinstance(fit, StudyEffects)
    assert "no_measurable_residual_variation" in fit.warnings
    assert fit.residual_sd > 0.0
    assert fit.terms[0].p_value is not None
    assert fit.fit_checks.pure_error.reason == "zero_pure_error"
    assert fit.fit_checks.lack_of_fit.reason == "zero_pure_error"
    assert fit.fit_checks.lack_of_fit.p_value is None


def test_split_plot_zero_variance_is_enforced_per_stratum():
    # Whole-plot factor W has exact zero whole-plot error; sub-plot factor S has real noise.
    whole_zero_units = [
        StudyUnit("w1s1", None, {"W": "low", "S": "a"}, [10.0], True, whole_plot_label="WP1"),
        StudyUnit("w1s2", None, {"W": "low", "S": "b"}, [14.0], True, whole_plot_label="WP1"),
        StudyUnit("w2s1", None, {"W": "low", "S": "a"}, [10.2], True, whole_plot_label="WP2"),
        StudyUnit("w2s2", None, {"W": "low", "S": "b"}, [13.8], True, whole_plot_label="WP2"),
        StudyUnit("w3s1", None, {"W": "high", "S": "a"}, [20.0], True, whole_plot_label="WP3"),
        StudyUnit("w3s2", None, {"W": "high", "S": "b"}, [24.0], True, whole_plot_label="WP3"),
        StudyUnit("w4s1", None, {"W": "high", "S": "a"}, [20.2], True, whole_plot_label="WP4"),
        StudyUnit("w4s2", None, {"W": "high", "S": "b"}, [23.8], True, whole_plot_label="WP4"),
    ]
    fit = fit_study_effects(
        whole_zero_units,
        ("W", "S"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        factor_strata={"W": "whole_plot", "S": "sub_plot"},
    )
    assert isinstance(fit, StudyEffects)
    assert "no_measurable_residual_variation" in fit.warnings
    terms = {term.factors: term for term in fit.terms}
    assert terms[("W",)].p_value is None and terms[("W",)].resolved is None
    assert terms[("S",)].p_value is not None and terms[("S",)].resolved is True
    effects = {effect.factor: effect for effect in fit.effects}
    assert abs(effects["W"].estimate) == pytest.approx(10.0)
    assert effects["W"].low is None and effects["W"].high is None
    assert abs(effects["S"].estimate) == pytest.approx(3.8)
    assert effects["S"].low is not None and effects["S"].high is not None

    # Reverse: whole-plot error is noisy, sub-plot error is exact zero.
    sub_zero_units = [
        StudyUnit("w1s1", None, {"W": "low", "S": "a"}, [10.0], True, whole_plot_label="WP1"),
        StudyUnit("w1s2", None, {"W": "low", "S": "b"}, [14.0], True, whole_plot_label="WP1"),
        StudyUnit("w2s1", None, {"W": "low", "S": "a"}, [12.0], True, whole_plot_label="WP2"),
        StudyUnit("w2s2", None, {"W": "low", "S": "b"}, [16.0], True, whole_plot_label="WP2"),
        StudyUnit("w3s1", None, {"W": "high", "S": "a"}, [20.0], True, whole_plot_label="WP3"),
        StudyUnit("w3s2", None, {"W": "high", "S": "b"}, [24.0], True, whole_plot_label="WP3"),
        StudyUnit("w4s1", None, {"W": "high", "S": "a"}, [22.0], True, whole_plot_label="WP4"),
        StudyUnit("w4s2", None, {"W": "high", "S": "b"}, [26.0], True, whole_plot_label="WP4"),
    ]
    sub_fit = fit_study_effects(
        sub_zero_units,
        ("W", "S"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        factor_strata={"W": "whole_plot", "S": "sub_plot"},
    )
    assert isinstance(sub_fit, StudyEffects)
    assert "no_measurable_residual_variation" in sub_fit.warnings
    sub_terms = {term.factors: term for term in sub_fit.terms}
    assert sub_terms[("W",)].p_value is not None
    assert sub_terms[("S",)].p_value is None and sub_terms[("S",)].resolved is None
    sub_effects = {effect.factor: effect for effect in sub_fit.effects}
    assert sub_effects["W"].low is not None and sub_effects["W"].high is not None
    assert sub_effects["S"].estimate == pytest.approx(4.0)
    assert sub_effects["S"].low is None and sub_effects["S"].high is None


def test_deleted_outlier_zero_variance_withholds_only_outlier_test():
    # One outlying run on an otherwise exact fit: overall residual SD > 0, deleted SD == 0.
    units = [
        StudyUnit("u1", None, {"A": "low"}, [10.0], True),
        StudyUnit("u2", None, {"A": "low"}, [10.0], True),
        StudyUnit("u3", None, {"A": "low"}, [10.0], True),
        StudyUnit("u4", None, {"A": "high"}, [20.0], True),
        StudyUnit("u5", None, {"A": "high"}, [20.0], True),
        StudyUnit("u6", None, {"A": "high"}, [25.0], True),
    ]
    fit = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(fit, StudyEffects)
    assert "no_measurable_residual_variation" in fit.warnings
    assert fit.residual_sd > 0.0
    assert fit.terms[0].p_value is not None
    assert fit.outlier_test is OutlierUnavailableReason.EXACT_FIT_WITHOUT_ONE_UNIT


def test_replicate_means_are_order_independent():
    samples = [1e12, 1.0, -1e12, 0.25, 0.75]
    forward = [
        StudyUnit("u1", None, {"A": "low"}, samples, True),
        StudyUnit("u2", None, {"A": "low"}, [1.5], True),
        StudyUnit("u3", None, {"A": "high"}, [3.0], True),
        StudyUnit("u4", None, {"A": "high"}, [3.5], True),
    ]
    reversed_units = [
        StudyUnit("u1", None, {"A": "low"}, list(reversed(samples)), True),
        *forward[1:],
    ]
    fit_a = fit_study_effects(forward, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    fit_b = fit_study_effects(reversed_units, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(fit_a, StudyEffects) and isinstance(fit_b, StudyEffects)
    assert fit_a.units[0].response == fit_b.units[0].response == pytest.approx(0.4)
    assert fit_a.residual_sum_of_squares == fit_b.residual_sum_of_squares


@pytest.mark.parametrize("scale", [Scale.RAW, Scale.LOG])
def test_identical_readings_with_unequal_replicate_counts_keep_zero_variance(scale):
    # Replicating 0.1 three times must not introduce 2e-17 rounding spread vs singletons.
    counts = [
        ("low", 1),
        ("low", 1),
        ("low", 1),
        ("low", 1),
        ("high", 3),
        ("high", 3),
        ("high", 3),
        ("high", 1),
    ]
    units = [
        StudyUnit(f"u{i}", None, {"A": level}, [0.1] * count, True)
        for i, (level, count) in enumerate(counts)
    ]
    fit = fit_study_effects(units, ("A",), scale, test_level=0.05, power=0.8)
    assert isinstance(fit, StudyEffects)
    assert "no_measurable_residual_variation" in fit.warnings
    assert fit.residual_sd == 0.0
    assert all(term.p_value is None and term.resolved is None for term in fit.terms)


def test_split_plot_midpoint_preserves_whole_plot_interval_when_subplot_is_zero_variance():
    from app.services.effects.fit.model import fit_effects_design
    from app.services.effects.fit.selection import StudyEffectsDesign

    units = [
        StudyUnit("w1s1", None, {"W": "low", "S": "-1"}, [10.0], True, whole_plot_label="WP1"),
        StudyUnit("w1s2", None, {"W": "low", "S": "0"}, [12.0], True, whole_plot_label="WP1"),
        StudyUnit("w1s3", None, {"W": "low", "S": "1"}, [14.0], True, whole_plot_label="WP1"),
        StudyUnit("w2s1", None, {"W": "low", "S": "-1"}, [11.0], True, whole_plot_label="WP2"),
        StudyUnit("w2s2", None, {"W": "low", "S": "0"}, [13.0], True, whole_plot_label="WP2"),
        StudyUnit("w2s3", None, {"W": "low", "S": "1"}, [15.0], True, whole_plot_label="WP2"),
        StudyUnit("w3s1", None, {"W": "high", "S": "-1"}, [20.0], True, whole_plot_label="WP3"),
        StudyUnit("w3s2", None, {"W": "high", "S": "0"}, [22.0], True, whole_plot_label="WP3"),
        StudyUnit("w3s3", None, {"W": "high", "S": "1"}, [24.0], True, whole_plot_label="WP3"),
        StudyUnit("w4s1", None, {"W": "high", "S": "-1"}, [21.0], True, whole_plot_label="WP4"),
        StudyUnit("w4s2", None, {"W": "high", "S": "0"}, [23.0], True, whole_plot_label="WP4"),
        StudyUnit("w4s3", None, {"W": "high", "S": "1"}, [25.0], True, whole_plot_label="WP4"),
    ]
    design = StudyEffectsDesign(
        units,
        ("W", "S"),
        model="main_effects",
        numeric_factors=("S",),
        factor_strata={"W": "whole_plot", "S": "sub_plot"},
    )
    fit = fit_effects_design(
        design,
        [u.responses for u in design.units],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=("S",),
    )
    assert isinstance(fit, StudyEffects)
    margins = {(m.factor, m.level): m for m in fit.margins}
    mid = margins[("S", "0")]
    assert mid.estimate == pytest.approx(17.5)
    assert mid.low is not None and mid.high is not None
    assert margins[("S", "-1")].low is None and margins[("S", "-1")].high is None
    assert margins[("S", "1")].low is None and margins[("S", "1")].high is None


def test_split_plot_quadratic_preserves_collinear_design_refusal():
    from app.services.effects.fit.model import fit_effects_design
    from app.services.effects.fit.selection import StudyEffectsDesign

    levels = ("0", "0.000001", "1")
    units = []
    for wp_idx, (w_level, offset) in enumerate(
        [("low", 0.0), ("low", 1.0), ("high", 5.0), ("high", 6.0)], start=1
    ):
        for s_idx, s_level in enumerate(levels):
            units.append(
                StudyUnit(
                    f"w{wp_idx}s{s_idx}",
                    None,
                    {"W": w_level, "S": s_level},
                    [offset + float(s_level) * 2.0 + s_idx * 0.1],
                    True,
                    whole_plot_label=f"WP{wp_idx}",
                )
            )
    design = StudyEffectsDesign(
        units,
        ("W", "S"),
        model="full_quadratic",
        numeric_factors=("S",),
        factor_strata={"W": "whole_plot", "S": "sub_plot"},
    )
    result = fit_effects_design(
        design,
        [u.responses for u in design.units],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=("S",),
    )
    assert isinstance(result, Refusal)
    assert result.reason is RefusalReason.COLLINEAR_DESIGN
    assert "S" in result.factors


def test_predict_effects_returns_point_without_confirmation_on_zero_variance(monkeypatch):
    from types import SimpleNamespace
    from typing import Any
    from uuid import uuid4

    from app.services.effects.fit.payload import fit_payload
    from app.services.effects.retained import commitments

    units = [
        StudyUnit("u1", None, {"A": "low"}, [10.0], True),
        StudyUnit("u2", None, {"A": "low"}, [10.0], True),
        StudyUnit("u3", None, {"A": "high"}, [20.0], True),
        StudyUnit("u4", None, {"A": "high"}, [20.0], True),
    ]
    fit = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(fit, StudyEffects)
    response_id = uuid4()
    factor_id = uuid4()
    runs = {u.unit_id: [uuid4()] for u in units}
    names = {u.unit_id: u.unit_id for u in units}
    response_read = SimpleNamespace(
        response_id=response_id,
        label="Titer",
        scale="raw",
        output_unit=None,
        inputs_digest="0" * 64,
        fit=fit_payload(fit, runs, names, {}, {}),
        refusal=None,
    )
    fitted = SimpleNamespace(
        effects=SimpleNamespace(responses=[response_read], factor_ids={"A": factor_id}),
        predictors={response_id: fit.predictor},
    )
    monkeypatch.setattr(commitments, "fit_effects", lambda inputs, purpose: fitted)
    inputs: Any = SimpleNamespace(plan=None)
    result = commitments.predict_effects(inputs, response_id, [f"{factor_id}:high"], None)
    assert result.prediction is not None
    assert result.prediction.estimate == pytest.approx(20.0)
    assert result.prediction.prediction is None
    assert result.confirmation_reason == "no_measurable_residual_variation"
    assert result.confirmation is None
