"""Check the actual Lean table against the Student t CDF with rational bounds.

For the standard t density (NIST e-Handbook §1.3.6.6.4), substitute
x = sqrt(df) tan(theta). The density times dx becomes proportional to
cos(theta)^n dtheta, n = df - 1. Write I_n(a) for its unscaled integral
from 0 to a. By symmetry F(x) = (1 + I_n(theta)/I_n(pi/2))/2, so the
beta normalization cancels. Integration by parts gives

    n I_n(a) = (n - 1) I_{n-2}(a) + sin(a) cos(a)^(n-1), n >= 2.

The boundary term vanishes at pi/2. All terms are nonnegative, so each
bound uses the opposite rounding direction only for the denominator.
Strictly positive density makes strict endpoint comparisons sufficient.
"""

import os
import subprocess
from fractions import Fraction
from functools import cache
from math import isqrt
from pathlib import Path

from beta_oracle import certifies


def root(x: Fraction, upper: bool) -> Fraction:
    """Enclose sqrt(x) to one grid step by flooring its scaled square first."""
    scale = 10**24
    k = isqrt(x.numerator * scale**2 // x.denominator)
    return Fraction(k + int(upper), scale)


def atan(x: Fraction, upper: bool) -> Fraction:
    """Bound atan on (-1, 1) by adjacent alternating sums, using odd symmetry."""
    if x < 0:
        return -atan(-x, not upper)
    square = x * x
    total = Fraction(0)
    term = x
    for k in range(96 + int(upper)):
        total += term / (2 * k + 1)
        term *= -square
    return total


def quarter_pi(upper: bool) -> Fraction:
    """The tangent addition formula gives atan(1/2) + atan(1/3) = pi/4."""
    return atan(Fraction(1, 2), upper) + atan(Fraction(1, 3), upper)


def cdf(df: int, x: Fraction, *, upper: bool) -> Fraction:
    """Bound F(x) for positive x, starting from I_0(a) = a or I_1(a) = sin(a)."""
    n = df - 1
    s = root(x**2 / (df + x**2), upper)
    c = root(df / (df + x**2), upper)
    if n % 2:
        integral = s
        norm = Fraction(1)
    else:
        # Subtracting pi/4 keeps the argument of the atan series inside (-1, 1).
        r = root(x**2 / df, upper)
        integral = quarter_pi(upper) + atan((r - 1) / (r + 1), upper)
        norm = 2 * quarter_pi(not upper)
    for k in range(2 + n % 2, n + 1, 2):
        integral = ((k - 1) * integral + s * c ** (k - 1)) / k
        norm = (k - 1) * norm / k
    return (1 + integral / norm) / 2


@cache
def table() -> dict[int, tuple[Fraction, Fraction]]:
    directory = Path(__file__).resolve().parent
    source = (directory / "Quantile.lean").read_text() + """
#eval show IO Unit from do
  for df in [0:22] do
    if let some t := Spike.Linear.quantile df then
      IO.println s!"{df} {t.lo} {t.hi}"
"""
    output = subprocess.check_output(
        ["lean", "-DwarningAsError=true", "--stdin"],
        input=source,
        text=True,
        cwd=directory,
        env={**os.environ, "LEAN_PATH": ".build"},
    )
    rows = [line.split() for line in output.splitlines()]
    if [int(row[0]) for row in rows] != list(range(1, 21)):
        raise ValueError(f"expected df 1 through 20, got {rows}")
    for key, left, right in rows:
        df, lo, hi = int(key), Fraction(left), Fraction(right)
        if not (0 < lo < hi and hi - lo == Fraction(1, 10**17)):
            raise ValueError(f"df {df} invalid interval [{lo}, {hi}]")
        if not certifies(df, lo, hi):
            raise ValueError(f"df {df} failed the incomplete beta check")
        if not cdf(df, lo, upper=True) < Fraction(19, 20) < cdf(df, hi, upper=False):
            raise ValueError(f"df {df} cannot certify 95th percentile in [{lo}, {hi}]")
    return {int(key): (Fraction(left), Fraction(right)) for key, left, right in rows}


if __name__ == "__main__":
    table()
    print("Verified 20 one-sided Student t intervals at 95% (df 1–20).")
