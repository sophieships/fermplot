"""Independent maximum-t references for families with four through seven contrasts."""

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit.comparison_integration import integrated_critical
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.critical_values import ComparisonCriticals
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.result import Scale, StudyEffects
from tests.test_study_effects import _unit

pytestmark = pytest.mark.reference


def _adjusted_groups(difference, plan, *, single_control=False):
    if single_control:
        levels, centers, shifted = "bcdefgh", (-3, -3, -3, 3, 3, 3, 0), "b"
        units = [_unit("a", {"A": "a", "X": "0"}, 0)]
    else:
        levels, centers, shifted = "abcde", (0, -90, -30, 30, 90), "d"
        units = []
    units.extend(
        _unit(
            f"{level}-{j}",
            {"A": level, "X": str(x + j)},
            error + (difference if level == shifted else 0),
        )
        for level, x in zip(levels, centers, strict=True)
        for j, error in zip((-1, 0, 1), (1, -2, 1), strict=True)
    )
    return _adjusted_effects(units, plan)


def _adjusted_effects(units, plan):
    fit = fit_study_effects(
        units,
        ("A", "X"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric={"X"},
        comparisons=plan,
    )
    assert isinstance(fit, StudyEffects)
    return {e.level: e for e in fit.effects if e.factor == "A"}


def test_dunnett_resolves_the_difference_after_adjusting_for_a_nearly_confounded_covariate():
    effects = _adjusted_groups(40.805, ComparisonPlan(controls={"A": "a"}))

    effect = effects["d"]
    assert effect.resolution_threshold == pytest.approx(40.80300598526, abs=1e-8)
    assert effect.low == pytest.approx(0.00199401474, abs=1e-8)
    assert effect.resolved


def test_hsu_keeps_the_control_in_contention_after_covariate_adjustment():
    effects = _adjusted_groups(39.97, ComparisonPlan(objective=ResponseObjective.MAXIMIZE))

    effect = effects["a"]
    assert effect.low < 0
    assert effect.high == pytest.approx(0.01563684366, abs=1e-8)
    assert effect.best_call == "could_be_best"
    assert not effect.resolved


def test_dunnett_keeps_zero_in_the_adjusted_interval_with_one_control_run():
    effects = _adjusted_groups(7.3392093, ComparisonPlan(controls={"A": "a"}), single_control=True)

    effect = effects["b"]
    assert effect.resolution_threshold == pytest.approx(7.33965711736, abs=1e-7)
    assert effect.low == pytest.approx(-0.00044781736, abs=1e-7)
    assert not effect.resolved


def test_hsu_keeps_a_single_control_run_in_contention_after_covariate_adjustment():
    plan = ComparisonPlan(objective=ResponseObjective.MAXIMIZE)
    effect = _adjusted_groups(6.3601542, plan, single_control=True)["a"]

    assert effect.low < 0
    assert effect.high == pytest.approx(0.00060171643, abs=1e-7)
    assert effect.best_call == "could_be_best"
    assert not effect.resolved


@pytest.mark.parametrize(
    ("counts", "starts", "nearest", "two_sided", "one_sided"),
    [
        (
            (3, 3, 2, 1, 3, 3, 3, 3),
            (268154, 313648, 279763, -159284, 23521, -49734, 536572, 53909),
            "c",
            2.1789630,
            2.1788888,
        ),
        (
            (2, 2, 2, 1, 1, 4, 1, 1),
            (215998, -52483, -92624, 269255, -97974, -57340, 3658, 48325),
            "d",
            2.5706333,
            2.5705917,
        ),
        (
            (2, 2, 2, 1, 1, 4, 1),
            (215998, -52483, -92624, 269255, -97974, -57340, 3658),
            "d",
            2.5706300,
            2.5705892,
        ),
    ],
)
def test_near_singular_adjusted_intervals_match_conditioning_on_the_control_and_slope(
    counts, starts, nearest, two_sided, one_sided
):
    """Check Hsu/Dunnett quantiles against conditioning on the control, slope, and scale.

    Reference recipe: set m_i = x_i + (n_i - 1)/2, S = sum n_i(n_i^2 - 1)/12, and
    b_i = (m_i - m_a)/sqrt(S); numerator Z_i/sqrt(n_i) - Z_a/sqrt(n_a) + b_i*W divided by
    sqrt(1/n_i + 1/n_a + b_i^2) and chi_nu/sqrt(nu); condition on (Z_a, W, scale), multiply
    univariate normal probabilities, integrate, and solve for 0.95 coverage.
    """
    units = []
    for level, n, start in zip("abcdefgh"[: len(counts)], counts, starts, strict=True):
        errors = (1, -2, 1, 0) if n >= 3 else (0, 0)
        for j in range(n):
            # The nearest group must set both the Hsu reference and its unclipped upper bound.
            value = errors[j] + int(level == nearest)
            units.append(_unit(f"{level}-{j}", {"A": level, "X": str(start + j)}, value))

    dunnett = _adjusted_effects(units, ComparisonPlan(controls={"A": "a"}))
    assert [(e.high - e.estimate) / e.standard_error for e in dunnett.values()] == pytest.approx(
        [two_sided] * (len(counts) - 1), abs=0.002
    )

    hsu = _adjusted_effects(units, ComparisonPlan(objective=ResponseObjective.MAXIMIZE))["a"]
    assert hsu.reference == nearest
    assert (hsu.high - hsu.estimate) / hsu.standard_error == pytest.approx(one_sided, abs=0.002)
    assert hsu.best_call == "could_be_best" and not hsu.resolved


def _blocked_fit(count, difference, plan, errors):
    units = [
        _unit("a1", {"A": "a"}, 0, block="1"),
        _unit("a2", {"A": "a"}, 0, block="2"),
    ]
    units.extend(
        _unit(
            f"{i}-{j}",
            {"A": level},
            (difference if i == 0 else 0) + error,
            block="1" if i < count // 2 else "2",
        )
        for i, level in enumerate("bcdefgh"[:count])
        for j, error in enumerate(errors)
    )
    fit = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8, comparisons=plan)
    assert isinstance(fit, StudyEffects)
    return {e.level: e for e in fit.effects if e.factor == "A"}


@pytest.mark.parametrize(
    ("count", "errors", "difference", "threshold", "detected"),
    [
        (4, (-1, 1), 6.7012429, 6.701250608087, False),
        (5, (-1, 1), 6.2899016, 6.289900042353, True),
        (6, (-1, 1), 6.0616846, 6.061638331508, True),
        (7, (-1, 1), 5.9061133, 5.906150978304, False),
        (6, (-1, 0, 1), 3.3992346, 3.399140510623, True),
        (7, (-1, 0, 1), 3.3823571, 3.382251929422, True),
    ],
)
def test_blocked_dunnett_matches_the_conditional_normal_reference(
    count, errors, difference, threshold, detected
):
    effect = _blocked_fit(count, difference, ComparisonPlan(controls={"A": "a"}), errors)["b"]

    assert effect.resolution_threshold == pytest.approx(threshold, abs=1e-8)
    assert (effect.low > 0) == detected
    assert effect.resolved == detected


@pytest.mark.parametrize(
    ("count", "errors", "difference", "upper", "call"),
    [
        (4, (-1, 1), 5.4876387, 0.000010474404, "could_be_best"),
        (5, (-1, 1), 5.2592658, 0.0, "not_best"),
        (6, (-1, 1), 5.1443114, 0.0, "not_best"),
        (7, (-1, 1), 5.0634766, 0.0, "not_best"),
        (6, (-1, 0, 1), 2.9583393, 0.0, "not_best"),
        (7, (-1, 0, 1), 2.9611754, 0.0, "not_best"),
    ],
)
def test_blocked_hsu_matches_the_conditional_normal_reference(
    count, errors, difference, upper, call
):
    plan = ComparisonPlan(objective=ResponseObjective.MAXIMIZE)
    effect = _blocked_fit(count, difference, plan, errors)["a"]

    assert effect.high == pytest.approx(upper, abs=1e-8)
    assert effect.low < 0
    assert effect.best_call == call
    assert effect.resolved == (call == "not_best")


@pytest.mark.parametrize(
    ("one_sided", "expected"), [(True, 2.295593617206), (False, 2.356830352370)]
)
def test_interleaved_signed_blocks_keep_the_common_scale_at_high_replication(one_sided, expected):
    blocks = np.array([0, 1, 0, 1, 0, 1, 1])
    signs = np.array([1, -1, -1, 1, 1, -1, 1])
    # Sixty observations per level. Conditional block probabilities use independent normals.
    covariance = np.eye(7) / 60 + (blocks[:, None] == blocks) * np.outer(signs, signs)
    batch = ComparisonCriticals(413, 0.05)
    family = batch.admit(covariance / (1 + 1 / 60), one_sided=one_sided)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=1e-8)


@pytest.mark.parametrize(
    ("count", "correlation", "one_sided", "expected"),
    [
        (4, 0.999999999, True, 2.387744948781),
        (4, -0.9999999999, False, 2.712540226732),
        (5, -0.9999999999, True, 2.652915670295),
        (5, 0.999999999, False, 2.867956597691),
    ],
)
def test_near_singular_pairs_match_conditional_bivariate_normal_probabilities(
    count, correlation, one_sided, expected
):
    # Given the chi scale the pairs are independent. Owen's T gives each pair's box probability.
    shape = np.eye(count)
    shape[0, 1] = shape[1, 0] = correlation
    shape[2, 3] = shape[3, 2] = -0.6
    batch = ComparisonCriticals(12, 0.05)
    family = batch.admit(shape, one_sided=one_sided)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=5e-8)


@pytest.mark.parametrize(
    ("count", "one_sided", "expected"), [(4, True, 2.531041296129), (5, False, 3.003961691573)]
)
def test_uncorrelated_numerators_keep_the_common_residual_scale(count, one_sided, expected):
    assert integrated_critical(np.eye(count), 12, 0.05, one_sided=one_sided) == pytest.approx(
        expected, abs=1e-10
    )


@pytest.mark.parametrize(
    ("count", "one_sided", "expected"),
    [(6, True, 2.866698051925), (7, False, 3.324893967310)],
)
def test_two_common_normals_with_signed_loadings(count, one_sided, expected):
    # Reference quadrature uses the original normal axes and 96 nodes on each axis.
    rows = np.array(
        [
            (0.5, 0.1),
            (-0.6, 0.4),
            (0.4, -0.5),
            (0.2, 0.3),
            (-0.25, -0.6),
            (0.65, -0.1),
            (-0.3, -0.1),
        ]
    )[:count]
    shape = rows @ rows.T
    np.fill_diagonal(shape, 1)
    batch = ComparisonCriticals(9, 0.05)
    family = batch.admit(shape, one_sided=one_sided)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=1e-8)


@pytest.mark.parametrize(
    ("count", "one_sided", "expected"),
    [
        (6, True, 2.209226217970),
        (6, False, 2.253914597223),
        (7, True, 2.363594758438),
        (7, False, 2.524653753119),
    ],
)
def test_nearly_confounded_groups_match_conditioning_on_the_control_and_slope(
    count, one_sided, expected
):
    centers = np.array([-150, -90, -30, 30, 90, 150, 0])[:count]
    # Three runs per group, with covariate offsets −1, 0, 1 including in the control.
    covariance = (np.eye(count) + 1) / 3 + np.outer(centers, centers) / (2 * (count + 1))
    sd = np.sqrt(covariance.diagonal())
    batch = ComparisonCriticals(2 * count + 1, 0.05)
    family = batch.admit(covariance / np.outer(sd, sd), one_sided=one_sided)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=1e-7)
