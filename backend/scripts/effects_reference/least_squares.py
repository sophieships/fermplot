"""Natural-unit SVD fits with affine coefficient mapping and nested-model tests."""

from math import comb, prod

import numpy as np
from scipy.stats import f

from . import equivalence, predictions
from .designs import Design, alias_rows, divides, monomial_columns
from .fit_statistics import analysis_scale, curvature, effect_result, numerical_zero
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


def pure_error_matrix(design):
    """Return the saturated design-point indicators with the additive block columns."""
    point_levels = sorted(set(design.points))
    points = np.array(
        [[point == level for level in point_levels] for point in design.points], float
    )
    for block in design.block.T:
        expanded = np.column_stack([points, block])
        if np.linalg.matrix_rank(expanded) > points.shape[1]:
            points = expanded
    return points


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
    ss = numerical_zero(ss, y)
    available = df > 0 and ss > 0
    return {"ss": ss if available else 0.0, "df": int(df), "available": bool(available)}


def _aliases(design, x, mapping):
    pairs = design.alias_pairs()
    if not pairs:
        return {}
    omitted = (
        design.interactions | design.squares
        if design.family == "definitive_screening"
        else design.interactions
    )
    interactions = monomial_columns(design.coded, omitted.values())
    weights = mapping @ np.linalg.lstsq(x, interactions, rcond=None)[0]
    terms = design.main | omitted
    correlations = np.corrcoef(monomial_columns(design.coded, terms.values()), rowvar=False)
    index = {name: i for i, name in enumerate(terms)}
    fit_index = {name: i for i, name in enumerate(design.terms)}
    omitted_index = {name: i for i, name in enumerate(omitted)}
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
                for b in omitted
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
    status = design.admission(x, np.linalg.matrix_rank)
    if "refusal" in status:
        return status

    solution, _, rank, _ = np.linalg.lstsq(x, np.column_stack([y, np.eye(len(y))]), rcond=None)
    natural_beta, inverse = solution[:, 0], solution[:, 1:]
    residual = y - x @ natural_beta
    rss, df = numerical_zero(residual @ residual, y), len(y) - rank
    s = (rss / df) ** 0.5
    mapping = affine_map(design)
    tests = {}
    for name in list(design.groups)[1:]:
        upper, lower, numerator_df = design.comparison(name)
        ss = numerical_zero(_rss(x[:, lower], y)[0] - _rss(x[:, upper], y)[0], y)
        tests[name] = test_result(ss, numerator_df, rss, df)
        if rss == 0:
            tests[name]["p"] = float(ss == 0)

    critical, delta = f_multipliers(df, design.level, design.power)
    effects = {}
    for name, endpoints in design.effect_points():
        low, high = monomial_columns(design.midpoints + endpoints * design.half_ranges, terms)
        contrast = high - low
        estimate = contrast @ natural_beta
        se = s * np.linalg.norm(contrast @ inverse)
        threshold = critical * se
        effects[name] = effect_result(design, estimate, se, threshold, delta * se)

    pe = pure_error_result(*_rss(pure_error_matrix(design), y), y)
    lof_df = df - pe["df"]
    lof = test_result(max(0.0, rss - pe["ss"]) if lof_df else 0.0, lof_df, pe["ss"], pe["df"])
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < design.level)

    def extra_ss(basis):
        return numerical_zero(
            _rss(basis, y)[0] - _rss(np.column_stack([basis, design.centers]), y)[0], y
        )

    result = status | {
        "missing": design.missing,
        "screening": design.screening(),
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
        "curvature": curvature(design, x, pe, extra_ss, test_result),
        "aliases": _aliases(design, x, mapping),
    }
    if design.family == "plackett_burman":
        result["unused_ss"] = rss
    if "probes" in inputs:

        def predict(points, *, block, runs):
            rows = design.prediction_rows(points, natural=True, block=block)
            return predictions.intervals(
                design,
                rows,
                lambda r: r @ natural_beta,
                lambda r: s * np.linalg.norm(r @ inverse, axis=-1),
                s,
                df,
                runs=runs,
                block=block,
            )

        coded_inverse = mapping @ inverse
        result |= predictions.evaluate(
            inputs,
            model,
            design,
            predict,
            coded_inverse @ coded_inverse.T,
            values=lambda points: design.prediction_rows(points, natural=True) @ natural_beta,
        )
    if "equivalence_margins" in inputs:
        result["equivalence"] = equivalence.contrast(
            design, inputs["equivalence_margins"], effects["A"], df
        )
    return analysis_scale(design, result)
