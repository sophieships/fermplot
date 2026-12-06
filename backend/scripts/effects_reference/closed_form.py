"""Two-level contrasts, grouped pure error and partial contrasts for unequal designs."""

from collections import defaultdict

import numpy as np
from scipy.special import betainc

from .designs import Design, alias_rows, divides, monomial_columns, plackett_burman
from .power import t_multipliers


def _partial_ss(column, adjustment, y):
    gram = adjustment.T @ adjustment
    contrast = column - adjustment @ np.linalg.solve(gram, adjustment.T @ column)
    return (contrast @ y) ** 2 / (contrast @ contrast)


def _pure_error(design):
    groups = defaultdict(list)
    for index, point in enumerate(design.points):
        groups[point].append(index)
    y = design.y.copy()
    block = design.block.copy()
    for indices in groups.values():
        y[indices] -= y[indices].mean()
        block[indices] -= block[indices].mean()
    df = len(y) - len(groups)
    if block.any():
        y -= block * ((block @ y) / (block @ block))
        df -= 1
    ss = y @ y
    tolerance = len(y) * np.finfo(float).eps * np.linalg.norm(design.y)
    available = df > 0 and ss > tolerance**2
    return {"ss": ss if available else 0.0, "df": df, "available": bool(available)}


def _test(ss, df, error, error_df):
    statistic = ss * error_df / (df * error) if df > 0 and error > 0 and error_df > 0 else None
    p = (
        None
        if statistic is None
        else betainc(error_df / 2, df / 2, 1 / (1 + statistic * df / error_df))
    )
    return {"ss": ss, "df": df, "f": statistic, "p": p}


def _aliases(design):
    pairs = design.alias_pairs()
    if not pairs:
        return {}
    terms = design.main | design.interactions
    x = monomial_columns(design.coded, terms.values())
    x -= x.mean(axis=0)
    columns = dict(zip(terms, x.T, strict=True))
    correlations, matrix = {}, {}
    for left, right in pairs:
        a, b = columns[left], columns[right]
        cross = a @ b
        if abs(cross) > 1e-12:
            key = (left, right)
            correlations[key] = cross / ((a @ a) * (b @ b)) ** 0.5
            if left in design.main and right in design.interactions:
                matrix[key] = cross / (a @ a)
    return {"correlations": alias_rows(correlations), "matrix": alias_rows(matrix)}


def compute(inputs, model):
    """Compute fixture quantities from coded contrast algebra."""
    design = Design(inputs, model)
    y = design.y
    terms = list(design.terms.values())
    names = list(design.terms)
    x = monomial_columns(design.coded, terms)
    gram = x.T @ x
    for count, name in enumerate(names, start=1):
        if np.linalg.matrix_rank(gram[:count, :count]) < count:
            return {"refusal": "rank_deficient", "term": name}
    covariance_factor = np.linalg.inv(gram)
    mean = y.mean()
    centered = y - mean
    contrasts = x.T @ centered
    beta = covariance_factor @ contrasts
    if design.family == "plackett_burman":
        unused = plackett_burman(len(y))[:, len(design.factors) :]
        rss = np.sum((unused.T @ centered) ** 2) / len(y)
    else:
        rss = centered @ centered - contrasts @ beta
    beta[0] += mean
    df = len(y) - len(terms)
    s = (rss / df) ** 0.5
    covariance = s**2 * covariance_factor
    tests = {}
    for index, (name, term) in enumerate(design.terms.items()):
        if name != "intercept":
            keep = [j for j, other in enumerate(terms) if not divides(term, other)]
            ss = _partial_ss(x[:, index], x[:, keep], centered)
            tests[name] = _test(ss, 1, rss, df)

    t_critical, delta = t_multipliers(df, design.level, design.power)
    effects = {}
    for name, endpoints in design.effect_points():
        low, high = monomial_columns(endpoints, terms)
        contrast = high - low
        estimate = contrast @ beta
        se = (contrast @ covariance @ contrast) ** 0.5
        threshold = t_critical * se
        effects[name] = {
            "estimate": estimate,
            "se": se,
            "interval": [estimate - threshold, estimate + threshold],
            "threshold": threshold,
            "detectable": delta * se,
        }

    pe = _pure_error(design)
    lof_df = df - pe["df"]
    lof = _test(max(0.0, rss - pe["ss"]) if lof_df else 0.0, lof_df, pe["ss"], pe["df"])
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < design.level)
    curvature = None
    if design.curvature:
        center = design.centers
        n_center, n_corner = np.count_nonzero(center), np.count_nonzero(~center)
        run_mean_ss = n_center * n_corner / len(y) * (y[center].mean() - y[~center].mean()) ** 2
        ss = _partial_ss(center, x, centered)
        curvature = _test(ss, 1, pe["ss"], pe["df"]) | {"run_mean_ss": run_mean_ss}

    return {
        "n": len(y),
        "missing": design.missing,
        "screening": design.family == "plackett_burman",
        "coefficients": dict(zip(names, beta, strict=True)),
        "coefficient_se": dict(zip(names, np.sqrt(covariance.diagonal()), strict=True)),
        "rss": rss,
        "df": df,
        "s": s,
        "type_ii": tests,
        "effects": effects,
        "pure_error": pe,
        "lack_of_fit": lof,
        "curvature": curvature,
        "aliases": _aliases(design),
    }
