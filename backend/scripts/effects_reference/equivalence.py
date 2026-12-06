"""Two one-sided equivalence tests for differences and log-scale ratios."""

import numpy as np
from scipy.special import stdtr
from scipy.stats import t


def bounds(design, margins):
    """Return input margins on the model's analysis scale."""
    return np.log(margins) if design.log_scale else margins


def result(design, margins, estimate, se, df, interval, p):
    """Report the TOST interval, p-value and verdict on the requested scale."""
    lower, upper = bounds(design, margins)
    equivalent = lower < interval[0] and interval[1] < upper
    transform = np.exp if design.log_scale else np.asarray
    return {
        "scale": "ratio" if design.log_scale else "difference",
        "estimate": transform(estimate).item(),
        "interval": transform(interval).tolist(),
        "log_se" if design.log_scale else "se": se,
        "df": df,
        "p": p,
        "verdict": "equivalent" if equivalent else "not shown equivalent",
    }


def endpoint_groups(design):
    """Return samples for a simple unblocked, two-endpoint design."""
    levels = design.coded[:, 0]
    if not design.blocked and len(design.factors) == 1 and set(levels) == {-1, 1}:
        return design.y[levels == -1], design.y[levels == 1]


def pooled(design, margins, effect, df):
    """Use pooled variance for two samples and a fitted contrast for other designs."""
    groups = endpoint_groups(design)
    if groups is None:
        estimate, se = (
            (effect["log_contrast"], effect["log_se"])
            if design.log_scale
            else (effect["estimate"], effect["se"])
        )
    else:
        low, high = groups
        pooled_variance = (
            (len(low) - 1) * low.var(ddof=1) + (len(high) - 1) * high.var(ddof=1)
        ) / (len(low) + len(high) - 2)
        estimate, se = (
            high.mean() - low.mean(),
            (pooled_variance * (1 / len(low) + 1 / len(high))) ** 0.5,
        )
    lower, upper = bounds(design, margins)
    critical = t.isf(design.level, df)
    p = max(stdtr(df, (lower - estimate) / se), stdtr(df, (estimate - upper) / se))
    return result(
        design, margins, estimate, se, df, estimate + np.array([-1, 1]) * critical * se, p
    )


def contrast(design, margins, effect, df):
    """Evaluate TOST from an independently fitted linear contrast."""
    estimate, se = (
        (effect["log_contrast"], effect["log_se"])
        if design.log_scale
        else (effect["estimate"], effect["se"])
    )
    lower, upper = bounds(design, margins)
    interval = estimate + np.array([-1, 1]) * t.isf(design.level, df) * se
    p = max(t.sf((estimate - lower) / se, df), t.cdf((estimate - upper) / se, df))
    return result(design, margins, estimate, se, df, interval, p)
