"""Decisions that must not depend on replication, model size or a recorded decimal.

Every expected value is planted or follows from setting means in closed form.
"""

import math
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import product

import pytest
from scipy import stats

from tests.test_study_effects_cancellation import _fit

pytestmark = pytest.mark.reference


def _even_df_quantile(df):
    """Invert the 0.95 Student probability from the finite series in Abramowitz and Stegun 26.7.3."""
    low, high = Decimal(0), Decimal(10)
    for _ in range(170):
        middle = (low + high) / 2
        square = df / (df + middle * middle)
        term = total = Decimal(1)
        for i in range(1, df // 2):
            term *= square * (2 * i - 1) / (2 * i)
            total += term
        central = middle / (df + middle * middle).sqrt() * total
        low, high = (middle, high) if central < Decimal("0.9") else (low, middle)
    return middle


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize(("height", "width", "replicates"), [(2, 2, 3), (2, 2, 67), (3, 13, 3)])
def test_an_equivalence_endpoint_on_its_bound_is_exact_at_any_size(
    height, width, replicates, split
):
    """Replicates of 0, 1 and −1 leave an error that is a ratio of small integers."""
    rows, plots, squares = [], [], 0
    for a, plot, b in product(range(height), range(replicates), range(width)):
        # Every deviation is the same across a plot, so the error is all between plots.
        deviation = (0, 1, -1)[plot % 3] if plot < replicates - replicates % 3 else 0
        rows.append(((f"{a:02}", f"{b:02}"), a / 4 + deviation / 8))
        plots.append(f"{a:02}-{plot}")
        squares += deviation**2
    df = height * (replicates - 1) if split else height * width * (replicates - 1)
    variance = Fraction(squares, 64) / df * 2 / (replicates * width)
    with localcontext(prec=50):
        error = (Decimal(variance.numerator) / variance.denominator).sqrt()
        exact = Decimal("0.25") + _even_df_quantile(df) * error
    endpoint = float(exact)
    for bound in (math.nextafter(endpoint, 0), endpoint, math.nextafter(endpoint, 9)):
        fit = _fit(rows, plots if split else None, bounds={"A": ("01", "00", -9, bound)})
        result = fit.equivalence[0].result
        assert result is not None
        assert result.high == endpoint
        assert (result.verdict == "equivalent") == (exact < Decimal(bound) and endpoint < bound)


LONG_CODES = ("-1", "0.20000000000000018", "1")


@pytest.mark.parametrize("split", [False, True])
def test_an_equivalence_endpoint_near_its_bound_is_withheld_above_the_solve_limit(split):
    """Rounding decides which side such an endpoint is on, unless the system can be solved."""
    rows, plots = [], []
    for a, plot, code in product(range(19), range(3), LONG_CODES):
        rows.append(((f"{a:02}", code), a / 4 + (0, 1, -1)[plot] / 8))
        plots.append(f"{a}-{plot}")
    # Of 171 readings in 57 plots, the plot means spend 19 degrees and the whole model 38.
    df = 57 - 19 if split else 171 - 38
    error = math.sqrt(19 * 3 * 2 / 64 / df * 2 / 9)
    endpoint = 0.25 + stats.t.isf(0.05, df) * error
    bounds = [
        (endpoint, None),
        (math.nextafter(endpoint, 0), None),
        (math.nextafter(endpoint, 9), None),
        (endpoint * (1 - 1e-9), "not_shown_equivalent"),
        (endpoint * (1 + 1e-9), "equivalent"),
    ]
    for bound, verdict in bounds:
        fit = _fit(
            rows,
            plots if split else None,
            numeric=("B",),
            bounds={"A": ("01", "00", -9, bound)},
            controls={"A": "00"},
        )
        result = fit.equivalence[0].result
        assert (None if result is None else result.verdict) == verdict
