"""Natural-unit SVD fits with affine coefficient mapping and nested-model tests."""

from math import comb, prod

import numpy as np
from scipy.stats import f

from .designs import Design, alias_rows, divides, monomial_columns
from .power import f_multipliers


def affine_map(design):
    """Map coefficients of the natural-coordinate polynomials to coded coordinates."""
    terms = list(design.terms.values())

    def coefficient(coded, natural):
        return prod(
            comb(n, c) * m ** (n - c) * h**c
            for c, n, m, h in zip(coded, natural, design.midpoints, design.half_ranges, strict=True)
        )

    return np.array(
        [
            [coefficient(coded, natural) if divides(coded, natural) else 0.0 for natural in terms]
            for coded in terms
        ]
    )


def nested_columns(terms, tested):
    """Select columns with and without the tested term, excluding its strict multiples."""
    with_term = [
        index for index, other in enumerate(terms) if tested == other or not divides(tested, other)
    ]
    return with_term, [index for index in with_term if terms[index] != tested]


def pure_error_matrix(design):
    """Return the saturated design-point indicators with the additive block columns."""
    point_levels = sorted(set(design.points))
    points = np.array(
        [[point == level for level in point_levels] for point in design.points], float
    )
    return np.column_stack([points, design.block]) if "block" in design.terms else points


def test_result(ss, df, error, error_df):
    """Return a nested test against the supplied residual sum of squares and df."""
    ss = max(0.0, ss)
    statistic = ss / df / (error / error_df) if df > 0 and error > 0 and error_df > 0 else None
    return {
        "ss": ss,
        "df": df,
        "f": statistic,
        "p": None if statistic is None else f.sf(statistic, df, error_df),
    }


def _rss(x, y):
    beta, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    residual = y - x @ beta
    return residual @ residual, len(y) - rank


def pure_error_result(ss, df, y):
    """Express numerical zero in the saturated residual on the response's scale."""
    tolerance = len(y) * np.finfo(float).eps * np.linalg.norm(y)
    available = df > 0 and ss > tolerance**2
    return {"ss": ss if available else 0.0, "df": int(df), "available": bool(available)}


def _aliases(design, x, mapping):
    pairs = design.alias_pairs()
    if not pairs:
        return {}
    interactions = monomial_columns(design.coded, design.interactions.values())
    weights = mapping @ np.linalg.lstsq(x, interactions, rcond=None)[0]
    terms = design.main | design.interactions
    correlations = np.corrcoef(monomial_columns(design.coded, terms.values()), rowvar=False)
    index = {name: i for i, name in enumerate(terms)}
    fit_index = {name: i for i, name in enumerate(design.terms)}
    omitted_index = {name: i for i, name in enumerate(design.interactions)}
    return {
        "correlations": alias_rows(
            {
                (a, b): value
                for a, b in pairs
                if abs(value := correlations[index[a], index[b]]) > 1e-12
            }
        ),
        "matrix": alias_rows(
            {
                (a, b): value
                for a in design.main
                for b in design.interactions
                if abs(value := weights[fit_index[a], omitted_index[b]]) > 1e-12
            }
        ),
    }


def compute(inputs, model):
    """Compute fixture quantities by fitting natural-coordinate nested models."""
    design = Design(inputs, model)
    y = design.y
    names, terms = list(design.terms), list(design.terms.values())
    x = monomial_columns(design.natural, terms)
    for count, name in enumerate(names, start=1):
        if np.linalg.matrix_rank(x[:, :count]) < count:
            return {"refusal": "rank_deficient", "term": name}

    solution, _, rank, _ = np.linalg.lstsq(x, np.column_stack([y, np.eye(len(y))]), rcond=None)
    natural_beta, inverse = solution[:, 0], solution[:, 1:]
    residual = y - x @ natural_beta
    rss, df = residual @ residual, len(y) - rank
    s = (rss / df) ** 0.5
    mapping = affine_map(design)
    tests = {}
    for name, term in list(design.terms.items())[1:]:
        upper, lower = nested_columns(terms, term)
        ss = _rss(x[:, lower], y)[0] - _rss(x[:, upper], y)[0]
        tests[name] = test_result(ss, 1, rss, df)

    critical, delta = f_multipliers(df, design.level, design.power)
    effects = {}
    for name, endpoints in design.effect_points():
        low, high = monomial_columns(design.midpoints + endpoints * design.half_ranges, terms)
        contrast = high - low
        estimate = contrast @ natural_beta
        se = s * np.linalg.norm(contrast @ inverse)
        threshold = critical * se
        effects[name] = {
            "estimate": estimate,
            "se": se,
            "interval": [estimate - threshold, estimate + threshold],
            "threshold": threshold,
            "detectable": delta * se,
        }

    pe = pure_error_result(*_rss(pure_error_matrix(design), y), y)
    lof_df = df - pe["df"]
    lof = test_result(max(0.0, rss - pe["ss"]) if lof_df else 0.0, lof_df, pe["ss"], pe["df"])
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < design.level)
    curvature = None
    if design.curvature:
        ss = rss - _rss(np.column_stack([x, design.centers]), y)[0]
        means = np.column_stack([np.ones(len(y)), design.centers])
        run_mean_ss = _rss(means[:, :1], y)[0] - _rss(means, y)[0]
        curvature = test_result(ss, 1, pe["ss"], pe["df"]) | {"run_mean_ss": run_mean_ss}

    return {
        "n": len(y),
        "missing": design.missing,
        "screening": design.family == "plackett_burman",
        "coefficients": dict(zip(names, mapping @ natural_beta, strict=True)),
        "coefficient_se": dict(
            zip(names, s * np.linalg.norm(mapping @ inverse, axis=1), strict=True)
        ),
        "rss": rss,
        "df": int(df),
        "s": s,
        "type_ii": tests,
        "effects": effects,
        "pure_error": pe,
        "lack_of_fit": lof,
        "curvature": curvature,
        "aliases": _aliases(design, x, mapping),
    }
