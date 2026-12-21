"""Compare Effects least squares and ANOVA with NIST certified values.

The log relative error floors allow for binary64 rounding and differences between QR libraries.
"""

import gzip
import math
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.ols import EffectsOLS, term_tests
from tests.high_precision_ols import fit_high_precision_ols

pytestmark = pytest.mark.reference

FIXTURES = Path(__file__).parent / "fixtures" / "nist_strd"
REGRESSION_LRE = {"lower": 11, "average": 13, "higher": 7}


def _dataset(series, name):
    with gzip.open(FIXTURES / series / f"{name}.dat.gz", "rt", encoding="ascii") as file:
        header, _, data = file.read().rpartition("\nData:")
    return header, [line.split() for line in data.splitlines()[1:] if line.strip()]


def _certified_row(header, label):
    lines = (line.strip() for line in header.splitlines())
    return next(line[len(label) :].split() for line in lines if line.startswith(label))


def _assert_certified(actual, certified, minimum_lre):
    expected = float(certified)
    if expected == 0 or math.isinf(expected):
        assert actual == expected
        return
    relative_error = abs((actual - expected) / expected)
    lre = -math.log10(relative_error) if relative_error else math.inf
    assert lre >= minimum_lre, f"{actual} versus {certified}: LRE {lre:.2f} < {minimum_lre}"


def _assert_anova(fit, term, header, sources, minimum_lre, *, r_squared_label="R-Squared", scale=1):
    df, ss, f = term
    model_df, model_ss, model_ms, f_expected = _certified_row(header, sources[0])
    residual_df, residual_ss, residual_ms = _certified_row(header, sources[1])
    assert df == int(model_df)
    assert fit.df == int(residual_df)
    for actual, certified in (
        (ss / scale**2, model_ss),
        (ss / df / scale**2, model_ms),
        (f, f_expected),
        (fit.rss / scale**2, residual_ss),
        (fit.rss / fit.df / scale**2, residual_ms),
        (fit.sd / scale, _certified_row(header, "Standard Deviation ")[0]),
        (ss / (ss + fit.rss), _certified_row(header, r_squared_label)[0]),
    ):
        _assert_certified(actual, certified, minimum_lre)


@pytest.mark.parametrize(
    ("name", "factor"),
    [
        ("SiRstv", "Instrument"),
        ("SmLs01", "Treatment"),
        ("SmLs02", "Treatment"),
        ("SmLs03", "Treatment"),
        ("AtmWtAg", "Instrument"),
        ("SmLs04", "Treatment"),
        ("SmLs05", "Treatment"),
        ("SmLs06", "Treatment"),
        ("SmLs07", "Treatment"),
        ("SmLs08", "Treatment"),
        ("SmLs09", "Treatment"),
    ],
)
def test_nist_one_way_anova(name, factor):
    header, data = _dataset("anova", name)
    design = EffectsDesign([(None, (level,)) for level, _ in data], (factor,), ())
    x = np.array([design.row({0: level}) for level, _ in data])
    # Keep the variation in the stiff data by shifting in decimal before converting to binary64.
    offset = Decimal(data[0][1])
    y = np.array([float(Decimal(value) - offset) for _, value in data])
    fit = EffectsOLS(x, y, log_scale=False, test_level=0.05)

    groups = defaultdict(list)
    for (level, _), value in zip(data, y, strict=True):
        groups[level].append(value)
    for level, group in groups.items():
        mean, _ = fit.estimate(design.row({0: level}))
        assert mean == pytest.approx(math.fsum(group) / len(group), rel=1e-12, abs=1e-12)
    expected = [1 / len(groups[level]) for level, _ in data]
    np.testing.assert_allclose(fit.leverage, expected, rtol=0, atol=1e-12)

    (term,) = term_tests(design, fit)

    assert term.denominator_df == fit.df
    _assert_anova(
        fit,
        (term.numerator_df, term.sum_of_squares, term.f_statistic),
        header,
        (f"Between {factor}", f"Within {factor}"),
        12,
        r_squared_label="Certified R-Squared",
    )


@pytest.mark.parametrize(
    ("name", "degree", "intercept", "difficulty"),
    [
        ("Norris", 1, True, "lower"),
        ("Pontius", 2, True, "lower"),
        ("NoInt1", 1, False, "average"),
        ("NoInt2", 1, False, "average"),
        ("Filip", 10, True, "higher"),
        ("Longley", None, True, "higher"),
        ("Wampler1", 5, True, "higher"),
        ("Wampler2", 5, True, "higher"),
        ("Wampler3", 5, True, "higher"),
        ("Wampler4", 5, True, "higher"),
    ],
)
def test_nist_linear_least_squares(name, degree, intercept, difficulty):
    minimum_lre = REGRESSION_LRE[difficulty]
    header, data = _dataset("lls", name)
    y, *predictors = np.array(data, dtype=float).T
    # Wampler2 is an exact decimal polynomial. Rounding its five-place responses
    # separately to binary64 introduces a nonzero residual before the fit.
    scale = 100_000 if name == "Wampler2" else 1
    if scale != 1:
        y = np.array([float(Decimal(row[0]) * scale) for row in data])
    start = int(not intercept)
    x = (
        np.polynomial.polynomial.polyvander(predictors[0], degree)[:, start:]
        if degree is not None
        else np.column_stack((np.ones_like(y), *predictors))
    )
    # Powers of two keep the input columns exact during rescaling.
    _, exponents = np.frexp(np.max(np.abs(x), axis=0))
    scales = np.exp2(exponents - 1)
    x = x / scales
    fit = EffectsOLS(x, y, log_scale=False, test_level=0.05)
    reference = fit_high_precision_ols(x.tolist(), y.tolist())
    # Filip's monomial columns are much closer to dependence than the other examples.
    np.testing.assert_allclose(
        fit.leverage,
        list(map(float, reference.leverage)),
        rtol=0,
        atol=1e-7 if name == "Filip" else min(1e-11, 10**-minimum_lre),
    )
    np.testing.assert_allclose(
        fit.beta, list(map(float, reference.beta)), rtol=10**-minimum_lre, atol=0
    )
    for index, row in enumerate(np.eye(x.shape[1])):
        weights = row.tolist()
        exact_se = reference.sd * math.sqrt(reference.covariance(weights, weights))
        beta, se = fit.estimate(row)
        assert se == pytest.approx(exact_se, rel=10**-minimum_lre, abs=1e-11)
        beta_expected, se_expected = _certified_row(header, f"B{index + start} ")
        _assert_certified(beta / scales[index] / scale, beta_expected, minimum_lre)
        _assert_certified(se / scales[index] / scale, se_expected, minimum_lre)

    reduced = [0] if intercept else []
    added = list(range(len(reduced), x.shape[1]))
    ss, f, _ = fit.nested_test(reduced, added)
    _assert_anova(
        fit, (len(added), ss, f), header, ("Regression", "Residual "), minimum_lre, scale=scale
    )
