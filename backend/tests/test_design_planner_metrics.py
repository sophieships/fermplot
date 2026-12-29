"""Reference cases for prospective independent-unit inference."""

from itertools import product

import numpy as np
import pytest

from app.services.design_conditioning import column_normalized_svd
from app.services.design_planner.generate import worst_variance
from app.services.design_planner.metrics import (
    Precision,
    design_matrix,
    model_terms,
    prediction_points,
    score,
)
from scripts.effects_reference.designs import fraction, plackett_burman

pytestmark = pytest.mark.reference


def _main(x, column=1):
    terms = model_terms(x.shape[1], "main_effects", ())
    grid = design_matrix(prediction_points(x.shape[1], "main_effects"), terms)
    return score(x, terms, column, grid, 1, 1)


def test_narrowing_another_factor_cannot_inflate_target_power():
    x = np.array([(1, 13), (-1, -10), (0, 0), (-1, -7), (1, 13), (-1, -7), (-1, -13), (1, 10)])
    # Rescaling X2 leaves the X1 variance, noncentral F power, and VIF unchanged.
    for scale in (1.0, 0.0052, 0.005, 1e-15):
        result = _main(x * [1, scale])
        assert result is not None
        assert result.standard_error == pytest.approx(1.900882894873, rel=1e-10)
        assert result.power == pytest.approx(0.071773297656, abs=1e-10)
        assert result.max_vif == pytest.approx(24.841820987654, rel=1e-10)


def test_collinear_design_withholds_scores_above_normalized_condition_limit():
    clear = np.array([[1.0], [1.0 - 0.047], [1.0], [1.0]])
    collinear = np.array([[1.0], [1.0 - 0.045], [1.0], [1.0]])
    for scale in (1.0, 1e-12, 1e6):
        accepted = _main(clear * scale)
        assert accepted is not None
        assert accepted.standard_error == pytest.approx((4 / 3) ** 0.5 / (0.047 * scale), rel=1e-10)
        assert _main(collinear * scale) is None


def test_column_normalized_svd_handles_zero_columns_and_rescaled_estimability():
    orthogonal = np.array([[1.0, -1e-12], [1.0, 1e-12]])
    svd = column_normalized_svd(orthogonal)
    assert svd.rank == 2
    assert svd.condition == pytest.approx(1.0)

    with_zero = np.array([[1.0, 1.0, 0.0], [1.0, -1.0, 0.0], [1.0, 1.0, 0.0]])
    zero_svd = column_normalized_svd(with_zero, full_vt=True)
    assert zero_svd.rank == 2
    assert zero_svd.scales.tolist() == pytest.approx([3**0.5, 3**0.5, 1.0])

    # Col 0 == Col 1 are confounded while tiny orthogonal Col 2 stays estimable.
    deficient = np.array([[1.0, 1.0, -1e-15], [1.0, 1.0, 1e-15], [1.0, 1.0, 0.0]])
    fit = Precision(deficient)
    assert fit.rank == 2
    assert not fit.ill_conditioned
    assert fit.confounded.tolist() == [True, True, False]
    contrasts = np.array([[1.0, 1.0, 1.0], [1.0, -1.0, 1.0], [0.0, 0.0, 1.0]])
    assert fit.estimable(contrasts).tolist() == [True, False, True]
    se, _ = fit.coefficient(2, 1.0, 1.0)
    assert se == pytest.approx(1.0 / (2**0.5 * 1e-15), rel=1e-10)

    scaled = np.array([[1.0, -1e-12], [1.0, 1e-12], [1.0, -1e-12], [1.0, 1e-12]])
    scaled_fit = Precision(scaled)
    variance = worst_variance(
        scaled,
        scaled_fit.fitted_space,
        scaled_fit.normalized_weights,
        scaled_fit.scales,
        1,
        existing=0,
        cutoff=scaled_fit.cutoff,
    )
    assert variance == pytest.approx(3.0 / (8 * 1e-24), rel=1e-10)


def test_losing_either_repeat_gives_the_variance_of_the_remaining_rows():
    # Both additions are identical. Close to rank loss the intact variance can round higher.
    x = 0.9999999999999813
    rows = np.array(
        [
            [1, -1, -1, 1],
            *[[1, x, x, 1]] * 3,
            [1, x, 1, 1],
            [1, 1, 1, 1],
            [1, 1, 1, 0],
            [1, 1, 1, 0],
        ]
    )
    fit = Precision(rows)
    variance = worst_variance(
        rows, fit.fitted_space, fit.normalized_weights, fit.scales, 1, existing=6, cutoff=fit.cutoff
    )
    remaining = rows[:-1]
    scales = np.hypot.reduce(remaining, axis=0)
    sensitivity = np.linalg.pinv(remaining / scales)[1] / scales[1]
    assert variance == pytest.approx(sensitivity @ sensitivity, rel=1e-12)


def test_fraction_aliases_the_first_factor_with_the_product_of_the_others():
    x = fraction(2, (0, 1))
    result = _main(x)
    assert result.strongest_alias == "X2 × X3"
    assert result.max_alias_shift == pytest.approx(1)
    assert result.exact_alias_count == 3
    assert result.estimable and not result.worst_loss_estimable
    assert result.residual_df == 0
    assert result.standard_error == pytest.approx(0.5)
    assert result.power is result.worst_loss_power is None
    full = _main(np.vstack((x, -x)))
    assert full.strongest_alias is None
    assert full.max_alias_shift == full.exact_alias_count == 0


def test_row_order_preserves_every_metric_including_alias_ties():
    x = np.delete(plackett_burman(12)[:, :8], [3, 10], axis=0)
    result = _main(x, 3)
    assert result.exact_alias_count == 14
    assert result.max_alias_shift == pytest.approx(0.666666666667)
    assert result.strongest_alias == "X1 × X4"
    assert _main(x[::-1], 3) == result
    assert _main(x[[1, 4, 2, 7, 9, 8, 3, 0, 5, 6]], 3) == result


def test_confounded_terms_do_not_hide_an_estimable_target():
    x = np.array([(a, b, b) for a in (-1, 1) for b in (-1, 1)] * 2)
    result = _main(x)
    assert result.confounded_terms == ["X2", "X3"]
    assert result.estimable and result.worst_loss_estimable
    assert not result.worst_loss_full_rank
    assert result.residual_df == 5
    assert result.power == pytest.approx(0.622802674481)
    assert result.max_vif is result.mean_prediction_se is result.worst_prediction_se is None
    assert result.worst_loss_power is result.exact_alias_count is None
    assert result.center_prediction_se == pytest.approx(0.353553390593)
    confounded = _main(x, 2)
    assert not confounded.estimable
    assert confounded.standard_error is confounded.power is None


def test_quadratic_grid_matches_independent_noncentral_f_and_prediction_references():
    x = np.array([*product((-1, 0, 1), repeat=2), (0, 0)])
    terms = model_terms(2, "full_quadratic", ())
    grid = design_matrix(prediction_points(2, "full_quadratic"), terms)
    result = score(x, terms, 4, grid, 2, 3)
    assert result is not None
    assert result.standard_error == pytest.approx(1.309307341416)
    assert result.power == pytest.approx(0.417109734001)
    assert result.worst_loss_power == pytest.approx(0.274659434597)
    assert result.mean_prediction_se == pytest.approx(1.569996130649)
    assert result.median_prediction_se == pytest.approx(1.447493728911)
    assert result.p90_prediction_se == pytest.approx(1.786190412715)
    assert result.worst_prediction_se == pytest.approx(1.786190412715)
    assert result.center_prediction_se == pytest.approx(1.195228609334)
    assert result.strongest_alias is result.max_alias_shift is result.exact_alias_count is None
