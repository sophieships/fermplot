"""Block-averaged predictions and response-scale intervals over the fitted design."""

import numpy as np
from scipy.stats import t

from .hull import TOLERANCE, Region, lp_contains
from .optimum import exact, interpolate, polynomial, refined


def display(design, estimate, confidence, prediction):
    """Return the estimate, CI, and PI on the original response scale."""
    transform = np.exp if design.log_scale else np.asarray
    return {
        "estimate": transform(estimate).item(),
        "confidence": transform(confidence).tolist(),
        "prediction": transform(prediction).tolist(),
    }


def intervals(design, values, se, s, df):
    """Compute t intervals for the mean and a single future run."""
    critical = t.isf(design.level / 2, df)
    return [
        display(
            design,
            value,
            value + np.array([-1, 1]) * critical * error,
            value + np.array([-1, 1]) * critical * np.hypot(s, error),
        )
        for value, error in zip(values, se, strict=True)
    ]


def _regions(design):
    points = np.unique(design.coded[:, : len(design.factors)], axis=0)
    categories = points[:, design.categorical]
    return {
        tuple(category): points[(categories == category).all(axis=1)]
        for category in np.unique(categories, axis=0)
    }


def evaluate(inputs, model, design, predict, *, coefficients=None, values=None, reference=None):
    """Compute cells, design points and probes, then evaluate any estimated optima."""
    regions = _regions(design)
    contexts = {}
    for rank, category in enumerate(regions, start=1):
        context = np.zeros(len(design.factors))
        context[design.categorical] = category
        contexts[category] = (f"cell-{rank}", context)

    fitted = np.vstack(list(regions.values()))
    requested = {
        "cells": [context for _, context in contexts.values()],
        "design_points": fitted.tolist(),
        "probes": inputs["probes"],
    }
    natural = values is not None
    hulls = {
        category: Region(points[:, design.numeric], "factorial" if natural else design.family)
        for category, points in regions.items()
    }
    results = {}
    for name, rows in requested.items():
        points = np.asarray(rows)
        predicted = predict(points)
        results[name] = []
        for point, item in zip(points, predicted, strict=True):
            category = tuple(point[design.categorical])
            region = hulls[category]
            numeric = point[design.numeric]
            inside = lp_contains(region.points, numeric) if natural else region.contains(numeric)[0]
            results[name].append(
                {"coded": point.tolist(), "extrapolation": bool(not inside), **item}
            )

    if model["terms"] != "quadratic" or "objective" not in inputs:
        return results
    results["optima"] = {}
    for category, (name, context) in contexts.items():
        region = hulls[category]

        def point_at(numeric, context=context):
            points = np.tile(context, (len(numeric), 1))
            points[:, design.numeric] = numeric
            return points

        if reference is not None:
            point = reference["optima"][name]
            if "refusal" in point:
                results["optima"][name] = point
            else:
                results["optima"][name] = {"prediction": predict([point["coded"]])[0]}
            continue
        if len(design.numeric) > 5:
            results["optima"][name] = {"refusal": "optimum_too_many_factors"}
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
        observed = (abs(design.run_points - point) <= TOLERANCE).all(axis=1).any()
        results["optima"][name] = optimum | {
            "coded": point.tolist(),
            "label": "run design point" if observed else "predicted, not run",
            "boundary": region.boundary(numeric),
            "prediction": predict(point[None, :])[0],
        }
    return results
