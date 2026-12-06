"""Two-sided t thresholds and detectable effects."""

from scipy.optimize import brentq
from scipy.stats import f, ncf, nct, t


def _noncentrality(rejection_probability, level, power):
    if not 0 < level <= power < 1:
        raise ValueError("Require 0 < test level <= power < 1")
    if power == level:
        return 0.0

    upper = 1.0
    while rejection_probability(upper) < power:
        upper *= 2
    return brentq(lambda delta: rejection_probability(delta) - power, 0, upper, xtol=1e-13)


def t_multipliers(df, level, power):
    """Return threshold and power multipliers using both noncentral t tails."""
    critical = t.isf(level / 2, df)
    delta = _noncentrality(
        lambda value: nct.sf(critical, df, value) + nct.sf(critical, df, -value), level, power
    )
    return critical, delta


def f_multipliers(df, level, power):
    """Return the same multipliers using the distribution of the squared t statistic."""
    critical = f.isf(level, 1, df)
    delta = _noncentrality(lambda value: ncf.sf(critical, 1, df, value**2), level, power)
    return critical**0.5, delta
