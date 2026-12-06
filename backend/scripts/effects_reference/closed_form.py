"""Two-level contrasts, grouped pure error and partial contrasts for unequal designs."""

from collections import defaultdict

import numpy as np
from scipy.special import betainc

from . import equivalence, predictions
from .designs import Design, alias_rows, monomial_columns, plackett_burman
from .fit_statistics import analysis_scale, curvature, effect_result, numerical_zero
from .power import t_multipliers


def _partial_ss(column, adjustment, y):
    gram = adjustment.T @ adjustment
    contrast = column - adjustment @ np.linalg.pinv(gram, hermitian=True) @ (adjustment.T @ column)
    return (contrast @ y) ** 2 / (contrast @ contrast)


def _pure_error(design):
    groups = defaultdict(list)
    for index, point in enumerate(design.points):
        groups[point].append(index)
    y = design.y.copy()
    block = design.block.copy()
    for indices in groups.values():
        y[indices] -= y[indices].mean()
        block[indices] -= block[indices].mean(axis=0)
    df = len(y) - len(groups)
    if block.any():
        y -= block @ (np.linalg.pinv(block.T @ block, hermitian=True) @ (block.T @ y))
        df -= np.linalg.matrix_rank(block)
    ss = numerical_zero(y @ y, design.y)
    available = df > 0 and ss > 0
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
    omitted = (
        design.interactions | design.squares
        if design.family == "definitive_screening"
        else design.interactions
    )
    terms = design.main | omitted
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
            if left in design.main and right in omitted:
                matrix[key] = cross / (a @ a)
    return {"correlations": alias_rows(correlations), "matrix": alias_rows(matrix)}


def compute(inputs, model):
    """Compute fixture quantities from coded contrast algebra."""
    design = Design(inputs, model)
    y = design.y
    terms = list(design.terms.values())
    names = list(design.terms)
    x = monomial_columns(design.coded, terms)
    status = design.admission(x, np.linalg.matrix_rank) | {
        "region_kind": predictions.region_kind(design, model),
    }
    if "refusal" in status:
        return status
    covariance_factor = np.linalg.inv(x.T @ x)
    centered = y - y.mean()
    beta = covariance_factor @ (x.T @ centered)
    residual = centered - x @ beta
    rss = numerical_zero(residual @ residual, y)
    beta[0] += y.mean()
    df = len(y) - len(terms)
    s = (rss / df) ** 0.5
    covariance = s**2 * covariance_factor
    tests = {}
    for name in list(design.groups)[1:]:
        _, keep, numerator_df = design.comparison(name)
        tested = design.groups[name][1]
        target, adjustment = x[:, tested], x[:, keep]
        partial = target - adjustment @ np.linalg.solve(
            adjustment.T @ adjustment, adjustment.T @ target
        )
        contrast = partial.T @ centered
        ss = numerical_zero(contrast @ np.linalg.solve(partial.T @ partial, contrast), y)
        tests[name] = _test(ss, numerator_df, rss, df)
        if rss == 0:
            tests[name]["p"] = float(ss == 0)

    t_critical, delta = t_multipliers(df, design.level, design.power)
    effects = {}
    for name, endpoints in design.effect_points():
        low, high = monomial_columns(endpoints, terms)
        contrast = high - low
        estimate = contrast @ beta
        se = (contrast @ covariance @ contrast) ** 0.5
        threshold = t_critical * se
        effects[name] = effect_result(design, estimate, se, threshold, delta * se)

    pe = _pure_error(design)
    lof_df = df - pe["df"]
    lof = _test(max(0.0, rss - pe["ss"]) if lof_df else 0.0, lof_df, pe["ss"], pe["df"])
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < design.level)

    def extra_ss(basis):
        return numerical_zero(_partial_ss(design.centers, basis, centered), y)

    result = status | {
        "missing": design.missing,
        "screening": design.screening(),
        "coefficients": dict(zip(names, beta, strict=True)),
        "coefficient_se": dict(zip(names, np.sqrt(covariance.diagonal()), strict=True)),
        "rss": rss,
        "df": df,
        "s": s,
        "type_ii": tests,
        "effects": effects,
        "pure_error": pe,
        "lack_of_fit": lof,
        "curvature": curvature(design, x, pe, extra_ss, _test),
        "aliases": _aliases(design),
    }
    if design.family == "plackett_burman":
        runs = len({tuple(point) for point in design.points})
        width = len(design.factors)
        table = plackett_burman(runs)
        by_point = {tuple(row[:width]): row[width:] for row in table}
        unused = np.array([by_point[tuple(row)] for row in design.coded])
        result["unused_ss"] = np.sum((unused.T @ centered) ** 2) / len(y)
    if "probes" in inputs:

        def predict(points, one_sided=False):
            rows = design.prediction_rows(points)
            return predictions.intervals(
                design,
                rows,
                lambda r: r @ beta,
                lambda r: np.sqrt(np.sum((r @ covariance) * r, axis=-1)),
                s,
                df,
                one_sided,
            )

        result |= predictions.evaluate(
            inputs, model, design, predict, coefficients=result["coefficients"]
        )
    if "equivalence_margins" in inputs:
        result["equivalence"] = equivalence.pooled(
            design, inputs["equivalence_margins"], effects["A"], df
        )
    return analysis_scale(design, result)
