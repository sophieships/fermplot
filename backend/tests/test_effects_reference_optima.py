"""Verify constrained optima and their run labels."""

import numpy as np
import pytest

from scripts.effects_reference import closed_form, least_squares, optimum
from scripts.effects_reference.datasets import datasets
from scripts.effects_reference.hull import Region, point_contains

DATASETS = {
    name: (inputs, truth) for name, inputs, truth in datasets() if name in {"D1", "D5", "D6"}
}


def test_flat_optimum_uses_tolerant_lexicographic_coordinates():
    points = np.array([[a, b, c] for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)])
    region = Region(points, "cube")
    for solve in (optimum.exact, optimum.refined):
        best = solve(region, np.array([0.4, -0.2, 0]), np.diag([-0.8, -0.5, 0]), maximize=True)
        assert best["coded"] == pytest.approx([0.25, -0.2, -1])
        assert region.contains(best["coded"])[0]
        assert point_contains(region.points, best["coded"])


def test_optimum_label_requires_a_fitted_response_at_the_point():
    inputs, _ = DATASETS["D1"]
    levels = [[factor["levels"][0], factor["levels"][-1]] for factor in inputs["factors"]]
    for missing in (False, True):
        units = []
        for unit in inputs["units"]:
            codes = [
                (value == hi) - (value == lo)
                for value, (lo, hi) in zip(unit["levels"], levels, strict=True)
            ]
            response = 7 - 0.33 * sum(code**2 for code in codes) + 0.12 * np.prod(codes)
            units.append({**unit, "response": None if missing and not any(codes) else response})
        for compute in (closed_form.compute, least_squares.compute):
            best = compute({**inputs, "units": units}, inputs["models"]["quadratic"])["optima"][
                "cell-1"
            ]
            assert best["coded"] == pytest.approx([0, 0, 0], abs=1e-9)
            assert best["label"] == ("predicted, not run" if missing else "run design point")
            assert best["interval_scope"] == "pointwise at the chosen point"


def test_large_surface_refuses_the_optimum_after_fitting():
    inputs, _ = DATASETS["D6"]
    result = closed_form.compute(inputs, inputs["models"]["quadratic"])
    assert result["df"] == 54
    assert result["optima"]["cell-1"] == {"refusal": "optimum_too_many_factors"}


def test_four_factor_surface_has_an_interior_optimum():
    inputs, _ = DATASETS["D5"]
    for compute in (closed_form.compute, least_squares.compute):
        result = compute(inputs, inputs["models"]["quadratic"])
        best = result["optima"]["cell-1"]
        assert best["coded"] == pytest.approx(
            [0.1382110, -0.3057625, 0.1586031, 0.2320472], abs=1e-6
        )
        assert not best["boundary"]
