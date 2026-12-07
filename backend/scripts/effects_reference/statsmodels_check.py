"""Optional coded-coordinate OLS, nested fits and linear contrasts in statsmodels."""

import numpy as np
from scipy.stats import t
from statsmodels.regression.linear_model import OLS
from statsmodels.stats.weightstats import ttost_ind

from . import equivalence, predictions
from .designs import Design, monomial_columns
from .fit_statistics import analysis_scale, curvature, effect_result, numerical_zero
from .least_squares import pure_error_matrix, pure_error_result, test_result
from .power import f_multipliers


def compute(inputs, model, *, reference=None):
    """Compute a third set of fixture fits using statsmodels."""
    design = Design(inputs, model)
    y = design.y
    names, terms = list(design.terms), list(design.terms.values())
    x = monomial_columns(design.coded, terms)

    def fit(columns):
        return OLS(y, columns).fit()

    status = design.admission(x, np.linalg.matrix_rank)
    if "refusal" in status:
        return status

    full = fit(x)
    rss, df = numerical_zero(full.ssr, y), int(full.df_resid)
    tests = {}
    for name in list(design.groups)[1:]:
        upper, lower, numerator_df = design.comparison(name)
        ss = numerical_zero(fit(x[:, lower]).ssr - fit(x[:, upper]).ssr, y)
        tests[name] = test_result(ss, numerator_df, rss, df)
        if rss == 0:
            tests[name]["p"] = float(ss == 0)

    critical, delta = f_multipliers(df, design.level, design.power)
    effects = {}
    for name, endpoints in design.effect_points():
        low, high = monomial_columns(endpoints, terms)
        weights = high - low
        estimate = weights @ full.params
        se = 0.0 if rss == 0 else full.t_test(weights).sd.item()
        effects[name] = effect_result(design, estimate, se, critical * se, delta * se)

    saturated = fit(pure_error_matrix(design))
    pe = pure_error_result(saturated.ssr, int(saturated.df_resid), y)
    lof_df = df - pe["df"]
    lof = test_result(max(0.0, rss - pe["ss"]) if lof_df else 0.0, lof_df, pe["ss"], pe["df"])
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < design.level)

    def extra_ss(basis):
        return numerical_zero(fit(basis).ssr - fit(np.column_stack([basis, design.centers])).ssr, y)

    result = status | {
        "missing": design.missing,
        "screening": design.screening(),
        "coefficients": dict(zip(names, full.params, strict=True)),
        "coefficient_se": dict(zip(names, full.bse if rss else np.zeros(len(names)), strict=True)),
        "rss": rss,
        "df": df,
        "s": (rss / df) ** 0.5,
        "type_ii": tests,
        "effects": effects,
        "pure_error": pe,
        "lack_of_fit": lof,
        "curvature": curvature(design, x, pe, extra_ss, test_result),
    }
    if design.family == "plackett_burman":
        result["unused_ss"] = rss
    if "probes" in inputs:

        def predict(points, *, block, runs):
            rows = design.prediction_rows(points, block=block)
            predicted = full.get_prediction(rows)
            if rss == 0:
                predicted.var_pred_mean = np.zeros(len(rows))
                predicted.var_resid = 0.0
            one_sided = predicted.conf_int(obs=True, alpha=2 * design.level)
            predicted.var_resid /= runs
            return [
                predictions.display(design, value, ci, pi, bounds, block)
                for value, ci, pi, bounds in zip(
                    predicted.predicted_mean,
                    predicted.conf_int(alpha=design.level),
                    predicted.conf_int(obs=True, alpha=design.level),
                    one_sided,
                    strict=True,
                )
            ]

        result |= predictions.evaluate(
            inputs,
            model,
            design,
            predict,
            full.normalized_cov_params,
            coefficients=result["coefficients"],
            reference=reference,
        )
    if "equivalence_margins" in inputs:
        margins = inputs["equivalence_margins"]
        lower, upper = equivalence.bounds(design, margins)
        _, endpoints = next(design.effect_points())
        low, high = monomial_columns(endpoints, terms)
        weights = high - low
        contrast = full.t_test(weights)
        estimate, se = contrast.effect.item(), contrast.sd.item()
        interval = contrast.conf_int(alpha=2 * design.level)[0]
        groups = equivalence.endpoint_groups(design)
        if groups is None:
            above = full.t_test((weights, lower)).tvalue.item()
            below = full.t_test((weights, upper)).tvalue.item()
            p = max(t.sf(above, df), t.cdf(below, df))
        else:
            low_group, high_group = groups
            p = ttost_ind(high_group, low_group, lower, upper, usevar="pooled")[0]
        result["equivalence"] = equivalence.result(design, margins, estimate, se, df, interval, p)
    return analysis_scale(design, result)
