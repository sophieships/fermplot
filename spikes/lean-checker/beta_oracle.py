"""Exact-rational enclosures of the Student t CDF from the incomplete beta series.

With n degrees of freedom, w = x^2/(n + x^2) and z = 1 - w, w has the
Beta(1/2, n/2) distribution. For x >= 0 this gives (DLMF 8.17.4)

    F(x) = 1/2 + I_w(1/2, n/2)/2 = 1 - I_z(n/2, 1/2)/2.

Both use one positive series (DLMF 8.17.8), where c_0 = 1 and
c_{k+1}/c_k = (a + b + k)/(a + 1 + k):

    a B(a, b) I_v(a, b) = v^a (1 - v)^b sum_k c_k v^k.

Proof: the derivative of the right side is v^(a-1) (1 - v)^(b-1) times
sum_k ((a + k) c_k - (a + b + k - 1) c_{k-1}) v^k, and every term after
k = 0 vanishes. Both forms share R/B, R = sqrt(z^n w), B = B(1/2, n/2):

    F = 1/2 + (R/B) S_w = 1 - (R/(n B)) S_z.

At n = 1, x = 1 the first form reads 3/4 = 1/2 + S/(2 pi), so pi = 2 S.
Every inexact step is an integer rounded outward on a decimal grid.
"""

from fractions import Fraction
from functools import cache
from math import comb, isqrt

Bounds = tuple[Fraction, Fraction]


def series(v: Fraction, p: int, q: int, precision: int) -> Bounds:
    """Enclose 1 + r_0 + r_0 r_1 + ..., r_k = v (p + 2k)/(q + 2k), 0 <= v < 1.

    r_k moves monotonically towards v, so every ratio from step k onwards is at
    most max(r_k, v). The loop ends only after some r_k < 1, which makes that
    maximum less than 1 and bounds the omitted terms by a geometric series.
    """
    if not (0 <= v < 1 and p > 0 and q > 0):
        raise ValueError("series needs 0 <= v < 1 and positive p, q")
    grid = 10**precision
    low = high = low_sum = high_sum = grid
    k = 0
    while low:
        num, den = v.numerator * (p + 2 * k), v.denominator * (q + 2 * k)
        low = low * num // den
        high = -(-high * num // den)
        low_sum += low
        high_sum += high
        k += 1
    ratio = max(v * Fraction(p + 2 * k, q + 2 * k), v)
    return Fraction(low_sum, grid), (high_sum + high * ratio / (1 - ratio)) / grid


@cache
def pi_bounds(precision: int) -> Bounds:
    low, high = series(Fraction(1, 2), 2, 3, precision)
    return 2 * low, 2 * high


def beta_bounds(df: int, precision: int) -> Bounds:
    """Enclose B(1/2, df/2): rational for even df, a rational times pi for odd."""
    m = df // 2
    if df % 2 == 0:
        value = Fraction(4**m, m * comb(2 * m, m))
        return value, value
    low, high = pi_bounds(precision)
    factor = Fraction(comb(2 * m, m), 4**m)
    return factor * low, factor * high


def root_bounds(x: Fraction, precision: int) -> Bounds:
    grid = 10**precision
    k = isqrt(x.numerator * grid**2 // x.denominator)
    return Fraction(k, grid), Fraction(k + 1, grid)


def _scale(df: int, w: Fraction, precision: int) -> Bounds:
    """Enclose R/B."""
    root_low, root_high = root_bounds((1 - w) ** df * w, precision)
    beta_low, beta_high = beta_bounds(df, precision)
    return root_low / beta_high, root_high / beta_low


def central(df: int, x: Fraction, precision: int) -> Bounds:
    """Enclose F(x) for any x > 0 by 1/2 + (R/B) S_w."""
    w = x * x / (df + x * x)
    low, high = _scale(df, w, precision)
    sum_low, sum_high = series(w, df + 1, 3, precision)
    return Fraction(1, 2) + low * sum_low, Fraction(1, 2) + high * sum_high


def upper(df: int, x: Fraction, precision: int) -> Bounds:
    """Enclose F(x) for any x > 0 by 1 - (R/(n B)) S_z."""
    w = x * x / (df + x * x)
    low, high = _scale(df, w, precision)
    sum_low, sum_high = series(1 - w, df + 1, df + 2, precision)
    return 1 - high * sum_high / df, 1 - low * sum_low / df


def cdf_bounds(df: int, x: Fraction, precision: int = 40) -> Bounds:
    """Return rationals low <= F(x) <= high, using the series with argument <= 1/2."""
    if type(df) is not int or df < 1 or type(precision) is not int or precision < 1:
        raise ValueError("df and precision must be positive integers")
    if not isinstance(x, (int, Fraction)):
        raise TypeError("x must be exact: an int or a Fraction")
    x = Fraction(x)
    if x < 0:
        low, high = cdf_bounds(df, -x, precision)
        return 1 - high, 1 - low
    if x == 0:
        return Fraction(1, 2), Fraction(1, 2)
    return (central if x * x <= df else upper)(df, x, precision)


def certifies(df: int, low: Fraction, high: Fraction,
              level: Fraction = Fraction(19, 20), precision: int = 40) -> bool:
    """True only if F(low) < level < F(high) is proved, so the quantile is inside."""
    return (low < high and cdf_bounds(df, low, precision)[1] < level
            < cdf_bounds(df, high, precision)[0])


def quantile_bracket(df: int, digits: int = 20,
                     level: Fraction = Fraction(19, 20)) -> Bounds:
    """Certify adjacent multiples of 10^-digits around the quantile, level > 1/2."""
    if not Fraction(1, 2) < level < 1:
        raise ValueError("level must be between 1/2 and 1")
    unit = 10**digits

    def below(k: int) -> bool:
        low, high = cdf_bounds(df, Fraction(k, unit), 2 * digits)
        if low <= level <= high:
            raise ArithmeticError(f"df {df}: {k}/{unit} cannot be separated from the quantile")
        return high < level

    low, high = 0, unit
    while below(high):
        low, high = high, 2 * high
    while high - low > 1:
        middle = (low + high) // 2
        if below(middle):
            low = middle
        else:
            high = middle
    return Fraction(low, unit), Fraction(high, unit)


if __name__ == "__main__":
    print("df  k, where k/10^20 < t(0.95, df) < (k+1)/10^20")
    for degrees in range(1, 21):
        left, right = quantile_bracket(degrees)
        if not certifies(degrees, left, right, precision=60):
            raise SystemExit(f"df {degrees}: bracket failed certification")
        print(f"{degrees:2}  {left * 10**20}")
