"""Recompute the ANOVA and curvature from fixture text with a separate design builder."""

from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from itertools import combinations, product

import numpy as np
from scipy.linalg import lstsq
from scipy.stats import f


def _labels(values):
    labels = sorted(set(values))
    try:
        numbers = [Decimal(value) for value in labels]
    except InvalidOperation:
        return labels
    return sorted(labels, key=Decimal) if all(number.is_finite() for number in numbers) else labels


def _fit(x, y):
    beta, _, rank, _ = lstsq(x, y, cond=max(x.shape) * np.finfo(float).eps, lapack_driver="gelsy")
    residual = y - x @ beta
    return float(residual @ residual), rank


def _test(ss, df, error, error_df, *, exact=False):
    statistic = ss * error_df / (df * error) if df and error and error_df else None
    p = f.sf(statistic, df, error_df) if statistic is not None else None
    if exact and not error:
        p = float(ss == 0)
    return {"ss": ss, "df": df, "f": statistic, "p": p}


def compute(inputs, model):
    """Return independently recomputed fit quantities from the literal fixture inputs."""
    supplied = sorted(inputs["units"], key=lambda unit: unit["id"])
    kept = [unit for unit in supplied if unit["response"] is not None]
    with localcontext(prec=60):
        values = [Decimal.from_float(unit["response"]) for unit in kept]
        if inputs.get("scale") == "log":
            values = [value.ln() for value in values]
        origin = sum(values, Decimal(0)) / len(values)
        y = np.array([float(value - origin) for value in values])
    n = len(y)
    floor = 1e-24 * sum(y**2)
    blocks = sorted({unit["block"] for unit in kept})
    block_columns = [
        np.array([unit["block"] == label for unit in kept], float) for label in blocks[1:]
    ]

    def cut(ss):
        return 0.0 if ss <= floor else ss

    def rss(x):
        return _fit(x, y)[0]

    groups = {"intercept": ((), {"intercept": np.ones(n)})}
    if block_columns:
        labels = (
            ["block"] if len(block_columns) == 1 else [f"block[{label}]" for label in blocks[1:]]
        )
        groups["block"] = (("block",), dict(zip(labels, block_columns, strict=True)))
    numeric, category_keys, point_keys = [], [], []
    factor_names = [factor["name"] for factor in inputs["factors"]]
    for axis, factor in enumerate(inputs["factors"]):
        name = factor["name"]
        levels = [unit["levels"][axis] for unit in supplied]
        labels = [unit["levels"][axis] for unit in kept]
        if factor["kind"] == "categorical" or name in model.get("categorical", ()):
            choices = _labels(levels)[1:]
            columns = {
                name if len(choices) == 1 else f"{name}[{choice}]": np.array(
                    [label == choice for label in labels], float
                )
                for choice in choices
            }
            category_keys.append(labels)
            point_keys.append(labels)
        else:
            decimals = list(map(Decimal, levels))
            low, high = min(decimals), max(decimals)
            column = np.array(
                [float((2 * Decimal(label) - low - high) / (high - low)) for label in labels]
            )
            columns = {name: column}
            numeric.append(name)
            point_keys.append(list(map(Decimal, labels)))
        groups[name] = ((name,), columns)

    def interactions():
        return {
            f"{a}:{b}": (
                (a, b),
                {
                    f"{left}:{right}": x * z
                    for (left, x), (right, z) in product(groups[a][1].items(), groups[b][1].items())
                },
            )
            for a, b in combinations(factor_names, 2)
        }

    def matrix(groups_to_fit):
        return np.column_stack([col for _, columns in groups_to_fit for col in columns.values()])

    pairs = interactions()
    two_factor = matrix([*groups.values(), *pairs.values()])
    if model["terms"] != "main":
        groups.update({name: pairs[name] for name in model.get("interactions", pairs)})
    if model["terms"] == "quadratic":
        for name in numeric:
            column = groups[name][1][name]
            groups[f"{name}^2"] = ((name, name), {f"{name}^2": column**2})
    x = matrix(groups.values())
    status = {"n": n, "columns": x.shape[1], "family": inputs["design"]}
    count = 0
    for name, (_, columns) in groups.items():
        count += len(columns)
        if _fit(x[:, :count], y)[1] < count:
            if ":" in name:
                status["aliased_interaction"] = name
            if n > x.shape[1]:
                status.update(refusal="rank_deficient", term=name)
            break
    if n <= x.shape[1]:
        status["refusal"] = "no_residual_degrees_of_freedom"
    if "refusal" in status:
        return status

    residual_ss = cut(rss(x))
    df = n - x.shape[1]
    s = (residual_ss / df) ** 0.5
    solution, _, _, _ = lstsq(x, np.column_stack([y, np.eye(n)]), lapack_driver="gelsy")
    solution[0, 0] += float(origin)
    coefficients = [name for _, columns in groups.values() for name in columns]
    tests = {}
    for name, group in list(groups.items())[1:]:
        powers = Counter(group[0])
        reduced = [other for other in groups.values() if not powers <= Counter(other[0])]
        ss = cut(rss(matrix(reduced)) - rss(matrix([*reduced, group])))
        tests[name] = _test(ss, len(group[1]), residual_ss, df, exact=True)

    points = list(zip(*point_keys, strict=True))
    by_point = {point: np.array([p == point for p in points], float) for point in set(points)}
    saturated = np.column_stack([*by_point.values(), *block_columns])
    ss, rank = _fit(saturated, y)
    pe_df, pe_ss = n - rank, cut(ss)
    lof_df = df - pe_df
    lof = _test(max(0, residual_ss - pe_ss) if lof_df else 0.0, lof_df, pe_ss, pe_df)
    lof["warn"] = bool(lof["p"] is not None and lof["p"] < inputs["test_level"])

    curvature = None
    if numeric:
        numeric_columns = [groups[name][1][name] for name in numeric]
        center = np.logical_and.reduce([col == 0 for col in numeric_columns])
        if center.any() and all(set(col[~center]) == {-1, 1} for col in numeric_columns):
            corners = {point for point, middle in zip(points, center, strict=True) if not middle}
            baseline = {point: by_point[point].copy() for point in corners}
            strata = list(zip(*category_keys, strict=True)) if category_keys else [()] * n
            for i in np.flatnonzero(center):
                matching = {
                    point
                    for point, stratum in zip(points, strata, strict=True)
                    if point in corners and strata[i] == stratum
                }
                for point in matching:
                    baseline[point][i] = 1 / len(matching)
            base = np.column_stack([*baseline.values(), *block_columns])

            def expanded(columns):
                return np.column_stack([columns, center])

            if (
                _fit(expanded(x), y)[1] == x.shape[1]
                or _fit(expanded(base), y)[1] == _fit(base, y)[1]
            ):
                curvature = {
                    "refusal": "curvature_not_estimable",
                    "reason": "indicator_adds_no_rank",
                }
            else:
                fitted = base @ lstsq(base, center.astype(float), lapack_driver="gelsy")[0]
                weights = center - fitted
                for column in two_factor.T:
                    if abs(weights @ column) > 1e-9 * np.linalg.norm(weights) * np.linalg.norm(
                        column
                    ):
                        curvature = {
                            "refusal": "curvature_not_estimable",
                            "reason": "non_centre_points_unbalanced",
                        }
                        break

            if curvature is None:

                def extra(columns):
                    return cut(rss(columns) - rss(expanded(columns)))

                main = matrix(
                    [
                        groups[name]
                        for name in ("intercept", "block", *factor_names)
                        if name in groups
                    ]
                )
                curvature = _test(extra(base), 1, pe_ss, pe_df) | {
                    "model_relative_ss": extra(x),
                    "main_effects_relative_ss": extra(main),
                    "run_mean_ss": extra(np.ones((n, 1))),
                }

    return status | {
        "screening": n <= two_factor.shape[1] or _fit(two_factor, y)[1] < two_factor.shape[1],
        "coefficients": dict(zip(coefficients, solution[:, 0], strict=True)),
        "coefficient_se": dict(
            zip(coefficients, s * np.linalg.norm(solution[:, 1:], axis=1), strict=True)
        ),
        "rss": residual_ss,
        "df": df,
        "s": s,
        "type_ii": tests,
        "curvature": curvature,
        "pure_error": {"ss": pe_ss, "df": pe_df, "available": bool(pe_df and pe_ss)},
        "lack_of_fit": lof,
    }
