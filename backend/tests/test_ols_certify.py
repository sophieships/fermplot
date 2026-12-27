"""Numerical agreement of the Effects prediction covariance on fixed designs."""

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit import EffectsOLS, Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound
from app.services.effects.fit.optimum import search_optima
from app.services.effects.fit.split_plot import SplitPlot, SplitPlotOLS
from tests.test_study_effects_reference import _fit, _fixture

pytestmark = pytest.mark.reference


@pytest.mark.parametrize("name", ["E", "F", "D6"])
def test_fitted_quadratic_predictions_have_small_covariance_error(name):
    result = _fit(_fixture(name)["inputs"], model="full_quadratic", numeric=True, authored=True)
    bound = prediction_covariance_error_bound(result.predictor.fit)
    assert bound is not None and bound < 1e-12


@pytest.mark.parametrize("scale", [2.0**-34, 1.0, 2.0**34])
@pytest.mark.parametrize(("origin", "noise"), [(0, 0), (0, 2.0**-60), (2**40, 0), (2**40, 1)])
def test_off_diagonal_fault_changes_a_prediction_but_no_training_leverage(scale, origin, noise):
    axes = np.eye(4)
    axes[0, 0] = scale
    x = np.column_stack((np.ones(16), np.vstack([axes, -axes] * 2)))
    y = origin + np.tile([1.0, 2.0, 3.0, 4.0], 4) * noise
    fit = EffectsOLS(x, y, log_scale=False, test_level=0.05)
    query = np.array([1.0, 0.5 * scale, 0.5, 0.5, 0.5])
    assert prediction_covariance_error_bound(fit) is not None
    assert fit.prediction_leverage(query) == pytest.approx(0.3125)
    np.testing.assert_allclose(fit.leverage, 0.3125, rtol=0, atol=1e-14)

    # The four slope rows keep their norms but the first now correlates with the rest.
    fit.r_inv[:] = np.diag([0.25, 0.5, 0.5, 0.5, 0.5])
    fit.r_inv[1, 1:] = 0.25 / scale
    assert [fit.prediction_leverage(row) for row in x] == [0.3125] * 16
    assert fit.prediction_leverage(query) == 0.5
    assert prediction_covariance_error_bound(fit) is None


def test_nearly_linked_factors_pass_rank_but_leave_quadratic_covariance_unresolved():
    units = [
        StudyUnit(str(i), None, {"A": str(i), "B": str(50_000 * i + d)}, [float(i % 3)], True)
        for i, d in enumerate([0, 1, -2, 3, -1, 2, -3, 1, 0])
    ]
    result = fit_study_effects(
        units,
        ["A", "B"],
        Scale.RAW,
        model="full_quadratic",
        declared_numeric=["A", "B"],
        test_level=0.05,
        power=0.8,
    )
    assert isinstance(result, StudyEffects) and result.predictor is not None
    predictor = result.predictor
    assert prediction_covariance_error_bound(predictor.fit) is None
    box = check_equipment_setting(
        predictor, [], {"A": "4", "B": "200000"}, half_widths={"A": "0", "B": "0.1"}
    )
    assert box["center"]["reason"] == "covariance_unresolved"
    assert box["tolerance"]["status"] == "unresolved"
    for unit in units:
        assert predictor.predict(unit.levels)["support"]["status"] == "tested"
    assert predictor.predict({"A": 0.0, "B": 0.1})["support"]["status"] == "hidden_extrapolation"
    assert (
        search_optima(
            predictor.design,
            predictor.fit,
            predictor.settings,
            model="full_quadratic",
            objective=ResponseObjective.MAXIMIZE,
        )
        == {}
    )


def test_comparison_includes_diagonal_errors_smaller_than_one_binary64_step():
    x = np.array([[1.0, -1.0], [1.0, 1.0]] * 2)
    fit = EffectsOLS(x, np.zeros(4), log_scale=False, test_level=0.05)
    fit.r_inv[:] = [[0.5, 0.0], [0.0, 0.5]]
    assert prediction_covariance_error_bound(fit) == 0

    # For off-diagonal b, the largest row sum is 2b + 4b². Rounding 1 + 4b²
    # to binary64 loses the term that puts the second case over the limit.
    fit.r_inv[0, 1] = 4.99999994e-9
    bound = prediction_covariance_error_bound(fit)
    assert bound is not None and float(bound) == pytest.approx(9.99999998e-9, abs=1e-23)
    fit.r_inv[0, 1] = 4.99999999e-9
    assert prediction_covariance_error_bound(fit) is None


def test_exact_inverse_does_not_override_the_effects_rank_policy():
    delta = 2.0**-41
    x = np.array([[1.0, 1.0 - delta], [1.0, 1.0 + delta]] * 2)
    fit = EffectsOLS(x, np.zeros(4), log_scale=False, test_level=0.05)
    fit.r_inv[:] = [[0.5, -(2.0**40)], [0.0, 2.0**40]]
    assert prediction_covariance_error_bound(fit) is None


@pytest.fixture
def intercept_fit():
    return EffectsOLS(np.ones((4, 1)), np.zeros(4), log_scale=False, test_level=0.05)


@pytest.mark.parametrize(
    ("rows", "columns", "scale"),
    [(2, 2, 1), (34, 33, 1), (200_001, 1, 1), (17, 16, 2.0**-256)],
)
def test_saturated_or_excessive_designs_withhold_agreement(intercept_fit, rows, columns, scale):
    intercept_fit.x = np.eye(rows, columns)
    intercept_fit.x[0, 0] = scale
    intercept_fit.r_inv = np.eye(columns)
    intercept_fit.r_inv[0, 0] = 1 / scale
    assert prediction_covariance_error_bound(intercept_fit) is None


@pytest.mark.parametrize(
    ("field", "matrix"),
    [
        ("x", np.ones(4)),
        ("x", np.array([[1.0], [np.nan]])),
        ("r_inv", np.eye(2)),
        ("r_inv", np.array([[0.5]], dtype=object)),
        ("r_inv", np.array([[0.5]], dtype=complex)),
        ("r_inv", np.array([[np.inf]])),
        ("r_inv", np.zeros((1, 1))),
    ],
)
def test_invalid_design_or_inverse_cannot_verify(intercept_fit, field, matrix):
    setattr(intercept_fit, field, matrix)
    assert prediction_covariance_error_bound(intercept_fit) is None


def test_underflow_in_column_scaling_withholds_agreement():
    # The column norm rounds to two, so normalization loses the smallest entry.
    x = np.array([[1.0]] * 4 + [[np.finfo(float).smallest_subnormal]])
    fit = EffectsOLS(x, np.zeros(5), log_scale=False, test_level=0.05)
    with np.errstate(under="ignore"):
        assert prediction_covariance_error_bound(fit) is None


def test_unresolved_numerical_rank_withholds_agreement(intercept_fit, monkeypatch):
    def no_convergence(*args, **kwargs):
        raise np.linalg.LinAlgError

    monkeypatch.setattr(np.linalg, "svd", no_convergence)
    assert prediction_covariance_error_bound(intercept_fit) is None


def test_split_plot_needs_separate_covariance_by_stratum():
    layout = SplitPlot(np.arange(8).reshape(4, 2), frozenset({"A"}), 2, 2)
    a = np.repeat([-1, 1], 4)
    b = np.tile([-1, 1], 4)
    x = np.column_stack((np.ones(8), a, b, a * b))
    fit = SplitPlotOLS(x, np.arange(8.0), layout, log_scale=False, test_level=0.05)
    assert prediction_covariance_error_bound(fit) is None
