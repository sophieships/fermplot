"""Optional coded-coordinate OLS, nested fits and linear contrasts in statsmodels."""

import numpy as np
from statsmodels.regression.linear_model import OLS
from statsmodels.tools.tools import matrix_rank

from .designs import Design, monomial_columns
from .least_squares import nested_columns, pure_error_matrix, pure_error_result, test_result
from .power import f_multipliers


def compute(inputs, model):
    """Compute a third set of fixture fits using statsmodels."""
    design = Design(inputs, model)
    y = design.y
    names, terms = list(design.terms), list(design.terms.values())
    x = monomial_columns(design.coded, terms)

    def fit(columns):
        return OLS(y, columns).fit()

    for count, name in enumerate(names, start=1):
        if matrix_rank(x[:, :count], method="qr") < count:
            return {"refusal": "rank_deficient", "term": name}

    full = OLS(y, x).fit(method="qr")
    rss, df = full.ssr, int(full.df_resid)
    tests = {}
    for name, term in list(design.terms.items())[1:]:
        upper, lower = nested_columns(terms, term)
        ss = fit(x[:, lower]).ssr - fit(x[:, upper]).ssr
        tests[name] = test_result(ss, 1, rss, df)

    _, delta = f_multipliers(df, design.level, design.power)
    effects = {}
    for name, endpoints in design.effect_points():
        low, high = monomial_columns(endpoints, terms)
        contrast = full.t_test(high - low)
        estimate, se = contrast.effect.item(), contrast.sd.item()
        interval = contrast.conf_int(alpha=design.level)[0].tolist()
        effects[name] = {
            "estimate": estimate,
            "se": se,
            "interval": interval,
            "threshold": (interval[1] - interval[0]) / 2,
            "detectable": delta * se,
        }

    saturated = fit(pure_error_matrix(design))
    pe = pure_error_result(saturated.ssr, int(saturated.df_resid), y)
    lof_df = df - pe["df"]
    lof = test_result(max(0.0, rss - pe["ss"]) if lof_df else 0.0, lof_df, pe["ss"], pe["df"])
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < design.level)
    curvature = None
    if design.curvature:
        ss = rss - fit(np.column_stack([x, design.centers])).ssr
        means = np.column_stack([np.ones(len(y)), design.centers])
        run_mean_ss = fit(means[:, :1]).ssr - fit(means).ssr
        curvature = test_result(ss, 1, pe["ss"], pe["df"]) | {"run_mean_ss": run_mean_ss}

    return {
        "n": len(y),
        "missing": design.missing,
        "screening": design.family == "plackett_burman",
        "coefficients": dict(zip(names, full.params, strict=True)),
        "coefficient_se": dict(zip(names, full.bse, strict=True)),
        "rss": rss,
        "df": df,
        "s": full.mse_resid**0.5,
        "type_ii": tests,
        "effects": effects,
        "pure_error": pe,
        "lack_of_fit": lof,
        "curvature": curvature,
    }
