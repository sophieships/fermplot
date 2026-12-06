"""Optional coded-coordinate OLS, nested fits and linear contrasts in statsmodels."""

import numpy as np
from scipy.stats import t
from statsmodels.regression.linear_model import OLS

from . import equivalence, predictions
from .designs import Design, monomial_columns
from .fit_statistics import curvature, effect_result, numerical_zero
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
    if design.log_scale:
        result["scale"] = "log"
    return result
