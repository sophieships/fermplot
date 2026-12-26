"""Student quantiles and F probabilities at decision boundaries."""

from decimal import Decimal, getcontext, localcontext
from fractions import Fraction
from functools import lru_cache

from scipy import stats


def _beta_series(z: Decimal, exponent: Decimal, count: int) -> Decimal:
    """Evaluate the regularized incomplete beta function with an integer second shape."""
    total = term = Decimal(1)
    for i in range(1, count):
        term *= (exponent + i - 1) * (1 - z) / i
        total += term
    return z**exponent * total


def _atan(x: Decimal) -> Decimal:
    """Sum the alternating series after reducing the argument to at most √2 − 1."""
    step = -x * x
    angle = term = x
    k = 1
    while True:
        term *= step
        k += 2
        updated = angle + term / k
        if updated == angle:
            return angle
        angle = updated


@lru_cache(maxsize=8)
def _pi(digits: int) -> Decimal:
    with localcontext(prec=digits):
        return 16 * _atan(Decimal(1) / 5) - 4 * _atan(Decimal(1) / 239)


def student_mass(z: Decimal, df: int) -> tuple[Decimal, Decimal]:
    """Return I_z(1/2, df/2) and the increment for raising the second shape by one."""
    if df % 2:
        pi = _pi(getcontext().prec)
        x = z.sqrt() / (1 + (1 - z).sqrt())
        total = 8 * _atan(x / (1 + (1 + x * x).sqrt())) / pi
        increment = 2 * (z * (1 - z)).sqrt() / pi
    else:
        total = z.sqrt()
        increment = total * (1 - z) / 2
    # DLMF 8.17.21. The increment is also 2 z (1 − z) / df times the density at z.
    for k in range(1 if df % 2 else 2, df, 2):
        total += increment
        increment *= (k + 1) * (1 - z) / (k + 2)
    return total, increment


@lru_cache(maxsize=128)
def student_quantile(df: int, level: float, digits: int) -> Decimal:
    """Invert the two-sided Student tail to the precision of the endpoint subtraction."""
    with localcontext(prec=digits + 10):
        target = 1 - Decimal(str(level))
        square = Decimal.from_float(float(stats.t.isf(level / 2, df))) ** 2
        z = square / (df + square)
        # Newton iteration doubles the accurate digits of the starting quantile.
        for _ in range(digits.bit_length()):
            mass, increment = student_mass(z, df)
            z += (target - mass) * 2 * z * (1 - z) / (df * increment)
        return (df * z / (1 - z)).sqrt()


def f_tail(statistic: Fraction, df1: int, df2: int) -> float:
    """Evaluate the F tail near the cutoff by finite incomplete beta recurrences."""
    with localcontext(prec=50):
        share = df2 / (df2 + df1 * statistic)
        if df1 % 2 and df2 % 2:
            z = Decimal(share.numerator) / share.denominator
            value, increment = student_mass(z, df1)
            # Raise the first shape from 1/2 to df2/2 by the symmetric recurrence.
            increment *= df1
            for k in range(1, df2, 2):
                value -= increment
                increment *= (k + df1) * z / (k + 2)
            return float(value)
        if df1 % 2 == 0:
            exponent, count = Decimal(df2) / 2, df1 // 2
        else:
            share, exponent, count = 1 - share, Decimal(df1) / 2, df2 // 2
        z = Decimal(share.numerator) / share.denominator
        value = _beta_series(z, exponent, count)
        return float(value if df1 % 2 == 0 else 1 - value)
