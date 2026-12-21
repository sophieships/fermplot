"""Output conventions for fitted quantities shared by the in-repo fit paths."""

import numpy as np


def numerical_zero(ss, y):
    """Measure projection noise against the variation about the mean."""
    return 0.0 if ss <= 1e-24 * len(y) * np.var(y) else ss


def effect_result(design, estimate, se, half_width, detectable):
    """Report differences or ratios and keep log-domain inputs for contrasts."""
    interval = [estimate - half_width, estimate + half_width]
    if design.log_scale:
        return {
            "scale": "ratio",
            "estimate": np.exp(estimate),
            "interval": np.exp(interval).tolist(),
            "threshold": np.exp(half_width),
            "detectable": np.exp(detectable),
            "log_contrast": estimate,
            "log_se": se,
        }
    return {
        "estimate": estimate,
        "se": se,
        "interval": interval,
        "threshold": half_width,
        "detectable": detectable,
    }


def curvature(design, x, pe, extra_ss, test):
    """Test curvature only when estimable and orthogonal to lower-order effects."""
    if not design.curvature:
        return None
    center = design.centers
    basis = design.curve_basis()
    if np.linalg.matrix_rank(np.column_stack([x, center])) == x.shape[1] or np.linalg.matrix_rank(
        np.column_stack([basis, center])
    ) == np.linalg.matrix_rank(basis):
        return {"refusal": "curvature_not_estimable", "reason": "indicator_adds_no_rank"}
    contrast = center - basis @ (np.linalg.pinv(basis) @ center)
    columns = design.two_factor
    if (
        abs(contrast @ columns) > 1e-9 * np.linalg.norm(contrast) * np.linalg.norm(columns, axis=0)
    ).any():
        return {"refusal": "curvature_not_estimable", "reason": "non_centre_points_unbalanced"}
    center_count = center.sum()
    run_mean_ss = (
        center_count
        * (len(center) - center_count)
        / len(center)
        * (design.y[center].mean() - design.y[~center].mean()) ** 2
    )
    main_columns = [
        index
        for name in ("intercept", "block", *design.factors)
        if name in design.groups
        for index in design.groups[name][1]
    ]
    return test(extra_ss(basis), 1, pe["ss"], pe["df"]) | {
        "model_relative_ss": extra_ss(x),
        "main_effects_relative_ss": extra_ss(x[:, main_columns]),
        "run_mean_ss": run_mean_ss,
    }


def analysis_scale(design, result):
    """Label each block of fitted quantities on the log scale."""
    result["coefficients"]["intercept"] += design.origin
    if design.log_scale:
        result["scale"] = "log"
        for name in ("coefficients", "coefficient_se", "pure_error", "lack_of_fit", "curvature"):
            if result[name] is not None:
                result[name]["scale"] = "log"
        for row in result["type_ii"].values():
            row["scale"] = "log"
    return result
