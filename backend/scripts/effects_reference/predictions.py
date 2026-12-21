"""Pointwise predictions and limit verdicts at fitted or requested settings."""

import numpy as np
from scipy.stats import t

from .leverage import Region
from .optimum import interpolate, polynomial, search


def display(design, estimate, confidence, prediction, one_sided, block):
    """Report estimates and intervals on the response scale."""

    def transform(value):
        shifted = np.asarray(value) + design.origin
        return np.exp(shifted) if design.log_scale else shifted

    return {
        "scale": "response",
        "mean_label": block if block is not None else "average block" if design.blocked else "mean",
        "estimate": transform(estimate).item(),
        "confidence": transform(confidence).tolist(),
        "prediction": transform(prediction).tolist(),
        "one_sided": transform(one_sided).tolist(),
    }


def intervals(design, rows, estimate, se, s, df, *, runs=1, block=None):
    """Evaluate confidence and prediction intervals for a mean of new runs."""
    spread = np.array([-1, 1])
    critical = t.isf(design.level / 2, df)
    bound = t.isf(design.level, df)
    estimates = estimate(rows)
    errors = se(rows)
    mean = estimates[:, None]
    new_run_error = np.hypot(s / np.sqrt(runs), errors)[:, None]
    return [
        display(design, value, ci, pi, one, block)
        for value, ci, pi, one in zip(
            estimates,
            mean + critical * errors[:, None] * spread,
            mean + critical * new_run_error * spread,
            mean + bound * np.hypot(s, errors)[:, None] * spread,
            strict=True,
        )
    ]


def limit_verdict(predicted, kind, limits):
    """Use one-sided bounds for a single limit and a two-sided interval for a range."""
    bounds = predicted["prediction" if kind == "range" else "one_sided"]
    lo, hi = bounds
    lower = limits[0] if kind != "maximum" else -np.inf
    upper = limits[-1] if kind != "minimum" else np.inf
    if hi <= lower or lo >= upper:
        verdict = "fail"
    elif lower < lo and hi < upper:
        verdict = "pass"
    else:
        verdict = "unknown"
    return {"scale": "response", "bounds": bounds, "verdict": verdict}


def evaluate(
    inputs,
    model,
    design,
    predict,
    covariance_factor,
    *,
    coefficients=None,
    values=None,
    reference=None,
):
    """Evaluate requests and pointwise intervals at the supported optima."""
    region = Region(design, covariance_factor)

    def at(coded, *, block=None, runs=1):
        if type(runs) is not int or runs < 1:
            raise ValueError("A prediction requires a positive integer run count")
        point = np.asarray(coded)
        return {
            "coded": point.tolist(),
            **predict(point[None, :], block=block, runs=runs)[0],
            "support": region.support(point, block=block),
        }

    categories = np.unique(region.categories, axis=0)
    contexts = np.zeros((len(categories), design.factor_width))
    contexts[:, design.categorical] = categories
    results: dict[str, object] = {
        "cells": [at(context) for context in contexts],
        "design_points": [at(point) for point in region.points],
        "probes": [
            at(**request) if isinstance(request, dict) else at(request)
            for request in inputs["probes"]
        ],
    }
    if "limits" in inputs:
        limits = {}
        for request in inputs["limits"]:
            predicted = at(request["coded"])
            limits[request["name"]] = limit_verdict(
                predicted, request["kind"], request["bounds"]
            ) | {"support": predicted["support"]}
        results["limits"] = limits

    if model["terms"] != "quadratic" or not design.squares or "objective" not in inputs:
        return results

    optima = {}
    for rank, context in enumerate(contexts, start=1):
        name = f"cell-{rank}"
        if reference is not None:
            point = reference["optima"][name]["coded"]
            optima[name] = {
                "prediction": at(point),
                "interval_scope": "pointwise at the chosen point",
            }
            continue

        def point_at(numeric, context=context):
            points = np.tile(context, (len(numeric), 1))
            points[:, design.numeric] = numeric
            return points

        if values is None:
            _, linear, quadratic = polynomial(design, coefficients, context)
        else:
            _, linear, quadratic = interpolate(
                lambda points: values(point_at(points)), len(design.numeric)
            )
        fitted = region.points[(region.categories == context[design.categorical]).all(axis=1)]
        optimum = search(
            region,
            point_at,
            fitted[:, design.numeric],
            linear,
            quadratic,
            maximize=inputs["objective"] == "maximize",
        )
        numeric = np.asarray(optimum["coded"])
        prediction = at(point_at(numeric[None, :])[0])
        support = prediction["support"]
        optima[name] = optimum | {
            "scale": "coded",
            "eigenvalue_scale": "log" if design.log_scale else "response",
            "coded": prediction["coded"],
            "label": "run design point" if support["status"] == "tested" else "predicted, not run",
            "boundary": region.boundary(numeric, support["leverage"]),
            "interval_scope": "pointwise at the chosen point",
            "prediction": prediction,
        }
    return results | {"optima": optima}
