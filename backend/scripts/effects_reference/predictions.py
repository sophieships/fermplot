"""Pointwise predictions, region checks, and block-aware limit verdicts."""

from itertools import product

import numpy as np
from scipy.stats import t

from .hull import TOLERANCE, Region, point_contains
from .optimum import exact, interpolate, polynomial, refined


def display(design, estimate, confidence, limits):
    """Report the block-averaged mean and the single-run interval at each block."""
    transform = np.exp if design.log_scale else np.asarray
    return {
        "scale": "response",
        "mean_label": "average block" if design.blocked else "mean",
        "estimate": transform(estimate).item(),
        "confidence": transform(confidence).tolist(),
        "prediction_by_block": {
            label: transform(interval).tolist()
            for label, interval in zip(design.block_levels, limits, strict=True)
        },
    }


def intervals(design, rows, estimate, se, s, df, one_sided=False):
    """Evaluate confidence and prediction intervals from model rows and their standard errors."""
    mean = rows.mean(axis=0)
    spread = np.array([-1, 1])
    critical = t.isf(design.level / 2, df)
    bound = t.isf(design.level, df) if one_sided else critical
    estimates = estimate(mean)
    confidence = estimates[:, None] + critical * se(mean)[:, None] * spread
    prediction = estimate(rows)[..., None] + bound * np.hypot(s, se(rows))[..., None] * spread
    return [
        display(design, value, ci, pi)
        for value, ci, pi in zip(estimates, confidence, prediction.swapaxes(0, 1), strict=True)
    ]


def region_kind(design, model):
    """Choose the region rule at the model boundary."""
    return "convex_hull" if model["terms"] == "quadratic" and design.squares else "box"


def _region(points, kind, family):
    if kind == "box":
        points = np.array(list(product(*zip(points.min(0), points.max(0), strict=True))))
        family = "cube"
    return Region(points, family)


def _limit(predict, request):
    kind = request["kind"]
    predicted = predict([request["coded"]], one_sided=kind != "range")[0]
    bounds = predicted["prediction_by_block"]
    lower = request["bounds"][0] if kind != "maximum" else -np.inf
    upper = request["bounds"][-1] if kind != "minimum" else np.inf
    labels = ("pass", "unknown", "fail")
    grades = {
        block: 0 if lower <= lo and hi <= upper else 2 if hi < lower or lo > upper else 1
        for block, (lo, hi) in bounds.items()
    }
    return {
        "scale": "response",
        "bounds_by_block": bounds,
        "verdict": labels[max(grades.values())],
        "verdict_by_block": {block: labels[grade] for block, grade in grades.items()},
    }


def evaluate(inputs, model, design, predict, *, coefficients=None, values=None, reference=None):
    """Evaluate predictions, limits, and pointwise intervals at the estimated optima."""
    fitted = np.unique(design.coded[:, : design.factor_width], axis=0)
    categories = fitted[:, design.categorical]
    contexts = {}
    kind = region_kind(design, model)
    natural = values is not None
    for rank, category in enumerate(np.unique(categories, axis=0), start=1):
        context = np.zeros(design.factor_width)
        context[design.categorical] = category
        group = fitted[(categories == category).all(axis=1)][:, design.numeric]
        family = "factorial" if natural else design.family
        contexts[tuple(category)] = (f"cell-{rank}", context, _region(group, kind, family))

    requested = {
        "cells": [context for _, context, _ in contexts.values()],
        "design_points": fitted.tolist(),
        "probes": inputs["probes"],
    }
    results = {}
    for name, rows in requested.items():
        points = np.asarray(rows)
        results[name] = []
        for point, item in zip(points, predict(points), strict=True):
            _, _, region = contexts[tuple(point[design.categorical])]
            numeric = point[design.numeric]
            inside = (
                point_contains(region.points, numeric) if natural else region.contains(numeric)[0]
            )
            results[name].append(
                {"coded": point.tolist(), "extrapolation": bool(not inside), **item}
            )

    if "limits" in inputs:
        results["limits"] = {
            request["name"]: _limit(predict, request) for request in inputs["limits"]
        }
    if kind != "convex_hull" or "objective" not in inputs:
        return results

    results["optima"] = {}
    for name, context, region in contexts.values():

        def point_at(numeric, context=context):
            points = np.tile(context, (len(numeric), 1))
            points[:, design.numeric] = numeric
            return points

        if len(design.numeric) > 5:
            results["optima"][name] = {"refusal": "optimum_too_many_factors"}
            continue
        if reference is not None:
            point = reference["optima"][name]["coded"]
            results["optima"][name] = {
                "prediction": predict([point])[0],
                "interval_scope": "pointwise at the chosen point",
            }
            continue
        if natural:
            _, linear, quadratic = interpolate(
                lambda points: values(point_at(points)), len(design.numeric)
            )
        else:
            _, linear, quadratic = polynomial(design, coefficients, context)
        solver = refined if natural else exact
        optimum = solver(region, linear, quadratic, maximize=inputs["objective"] == "maximize")
        numeric = np.asarray(optimum["coded"])
        point = point_at(numeric[None, :])[0]
        observed = (abs(fitted - point) <= TOLERANCE).all(axis=1).any()
        results["optima"][name] = optimum | {
            "scale": "coded",
            "eigenvalue_scale": "log" if design.log_scale else "response",
            "coded": point.tolist(),
            "label": "run design point" if observed else "predicted, not run",
            "boundary": region.boundary(numeric),
            "interval_scope": "pointwise at the chosen point",
            "prediction": predict(point[None, :])[0],
        }
    return results
