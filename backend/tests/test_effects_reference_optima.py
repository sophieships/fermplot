"""Verify prediction support, pointwise intervals, and constrained optima."""

import numpy as np
import pytest

from scripts.effects_reference import closed_form, least_squares
from scripts.effects_reference.datasets import datasets
from scripts.effects_reference.designs import box_behnken, monomial_columns

pytestmark = pytest.mark.reference

DATASETS = {name: (inputs, truth) for name, inputs, truth in datasets()}


def test_reference_row_rounds_the_square_once():
    row = monomial_columns(np.array([[0.7787297210837612, -1]]), [(0, 0), (2, 0), (1, 1)])
    assert row.tolist() == [[1, 0.6064199784991924, -0.7787297210837612]]


def _plant(inputs, surface):
    levels = [[factor["levels"][0], factor["levels"][-1]] for factor in inputs["factors"]]
    units = []
    for unit in inputs["units"]:
        codes = np.array(
            [
                (value == hi) - (value == lo)
                for value, (lo, hi) in zip(unit["levels"], levels, strict=True)
            ]
        )
        units.append(unit | {"response": surface(codes)})
    return inputs | {"units": units}


@pytest.mark.parametrize("slope, best", [(1e-16, 1), (-1e-16, -1)])
def test_reference_optimum_keeps_a_small_slope(slope, best):
    inputs, _ = DATASETS["D1"]
    selected = _plant(inputs, lambda x: slope * x[0])
    for compute in (closed_form.compute, least_squares.compute):
        optimum = compute(selected, selected["models"]["quadratic"])["optima"]["cell-1"]
        assert optimum["coded"][0] == pytest.approx(best)


def test_flat_optimum_uses_tolerant_lexicographic_coordinates():
    inputs, _ = DATASETS["D1"]
    selected = _plant(
        inputs, lambda x: 5 + 0.4 * x[0] - 0.2 * x[1] - 0.8 * x[0] ** 2 - 0.5 * x[1] ** 2
    )
    for compute in (closed_form.compute, least_squares.compute):
        best = compute(selected, selected["models"]["quadratic"])["optima"]["cell-1"]
        assert best["coded"] == pytest.approx([0.25, -0.2, -1])
        assert best["prediction"]["estimate"] == pytest.approx(5.07)


@pytest.mark.parametrize("missing", [False, True])
def test_optimum_label_requires_a_fitted_response_at_the_point(missing):
    inputs, _ = DATASETS["D1"]
    selected = _plant(
        inputs,
        lambda x: None if missing and not x.any() else 7 - 0.33 * (x @ x) + 0.12 * np.prod(x),
    )
    for compute in (closed_form.compute, least_squares.compute):
        best = compute(selected, inputs["models"]["quadratic"])["optima"]["cell-1"]
        assert best["coded"] == pytest.approx([0, 0, 0], abs=1e-8)
        assert best["label"] == ("predicted, not run" if missing else "run design point")
        assert best["interval_scope"] == "pointwise at the chosen point"


@pytest.mark.parametrize(
    "name, coded",
    [
        ("D5", [0.1382110, -0.3057625, 0.1586031, 0.2320472]),
        ("D6", [0.1686294, -0.2838423, 0.1540247, 0.2470805, -0.2482971, 0.1571719]),
    ],
)
def test_larger_surface_has_an_interior_optimum(name, coded):
    inputs, _ = DATASETS[name]
    for compute in (closed_form.compute, least_squares.compute):
        result = compute(inputs, inputs["models"]["quadratic"])
        best = result["optima"]["cell-1"]
        assert best["coded"] == pytest.approx(coded, abs=1e-6)
        assert not best["boundary"]


def _quadratic_rows(points):
    a, b, c = points.T
    return np.column_stack(
        [np.ones(len(points)), a, b, c, a * b, a * c, b * c, a * a, b * b, c * c]
    )


@pytest.mark.parametrize(
    "objective, coded, estimate",
    [
        ("maximize", [0.88797, 0.63890, 0.95910], 6.538886),
        ("minimize", [-0.89156, -0.96113, -0.62903], 2.742206),
    ],
)
def test_box_behnken_optimum_matches_the_leverage_boundary_and_beats_a_grid(
    objective, coded, estimate
):
    inputs, _ = DATASETS["F"]
    selected = inputs | {"objective": objective}
    fitted = _quadratic_rows(box_behnken())
    responses = [unit["response"] for unit in inputs["units"]]
    beta, *_ = np.linalg.lstsq(fitted, responses, rcond=None)
    inverse = np.linalg.pinv(fitted)
    axis = np.linspace(-1, 1, 101)
    grid = np.stack(np.meshgrid(axis, axis, axis, indexing="ij"), axis=-1).reshape(-1, 3)
    rows = _quadratic_rows(grid)
    feasible_grid = rows[np.linalg.norm(rows @ inverse, axis=1) ** 2 <= 0.75 + 1e-12]
    values = feasible_grid @ beta
    grid_best = values.max() if objective == "maximize" else values.min()
    direction = 1 if objective == "maximize" else -1

    for compute in (closed_form.compute, least_squares.compute):
        best = compute(selected, inputs["models"]["quadratic"])["optima"]["cell-1"]
        response = best["prediction"]["estimate"]
        row = _quadratic_rows(np.array([best["coded"]]))[0]
        assert best["coded"] == pytest.approx(coded, abs=5e-6)
        assert response == pytest.approx(estimate, abs=5e-7)
        assert response == pytest.approx(row @ beta)
        assert np.linalg.norm(row @ inverse) ** 2 == pytest.approx(0.75, abs=1e-6)
        assert best["boundary"]
        assert 0 <= direction * (response - grid_best) < 0.015


@pytest.mark.parametrize("direction", [[1, 1, 1], [-1, 1, -1]])
def test_box_behnken_search_rejects_corners_on_planted_surfaces(direction):
    inputs, _ = DATASETS["F"]
    selected = _plant(inputs, lambda x: 4.0 + (x @ x) + x @ direction)
    best = closed_form.compute(selected, inputs["models"]["quadratic"])["optima"]["cell-1"]
    assert abs(np.asarray(best["coded"])).min() < 1
    assert 8 < best["prediction"]["estimate"] < 10
    assert best["prediction"]["support"]["status"] == "untested"


@pytest.mark.parametrize(
    "name, model, index, leverage, maximum, status",
    [
        ("F", "quadratic", 0, 1.3958, 0.75, "hidden_extrapolation"),
        ("Lost-corner", "main", 0, 1.5, 0.5, "hidden_extrapolation"),
        ("C12", "main", 0, 7 / 12, 7 / 12, "untested"),
        ("C12", "main", 1, 1 / 12, 7 / 12, "untested"),
        ("F", "quadratic", 2, 1.083, 0.75, "hidden_extrapolation"),
    ],
)
def test_support_compares_the_prediction_leverage_to_the_fitted_run_maximum(
    name, model, index, leverage, maximum, status
):
    inputs, _ = DATASETS[name]
    support = closed_form.compute(inputs, inputs["models"][model])["probes"][index]["support"]
    assert support["leverage"] == pytest.approx(leverage, abs=5e-4 if index == 2 else 5e-5)
    assert support["max_leverage"] == pytest.approx(maximum)
    assert support["status"] == status
    if status == "untested":
        assert support["message"] == "Within tested ranges. Combination untested."


def test_prediction_intervals_at_a_fitted_setting_and_screening_midpoint():
    f, _ = DATASETS["F"]
    c12, _ = DATASETS["C12"]
    tested = closed_form.compute(f, f["models"]["quadratic"])["probes"][1]
    midpoint = closed_form.compute(c12, c12["models"]["main"])["probes"][1]
    assert tested["support"]["status"] == "tested"
    assert tested["estimate"] == pytest.approx(6.044125, abs=5e-7)
    assert tested["prediction"] == pytest.approx([5.848966, 6.239284], abs=5e-7)
    assert midpoint["estimate"] == pytest.approx(6.873083, abs=5e-7)
    assert midpoint["prediction"] == pytest.approx([5.130851, 8.615316], abs=5e-7)


def test_confirmation_prediction_uses_the_mean_of_three_runs():
    inputs, _ = DATASETS["F"]
    confirmation = closed_form.compute(inputs, inputs["models"]["quadratic"])["probes"][-1]
    assert confirmation["support"]["leverage"] == pytest.approx(0.745465, abs=5e-7)
    assert confirmation["estimate"] == pytest.approx(6.537932, abs=5e-7)
    assert confirmation["prediction"] == pytest.approx([6.384703, 6.691161], abs=5e-7)
    assert confirmation["one_sided"] == pytest.approx([6.385147, 6.690716], abs=5e-7)
    assert (
        confirmation["prediction"][0] < np.mean([6.50, 6.62, 6.41]) < confirmation["prediction"][1]
    )


def test_losing_a_run_changes_support_for_its_strain():
    inputs, _ = DATASETS["H3"]
    model = inputs["models"]["quadratic"]
    selected = {
        **inputs,
        "units": [
            {**unit, "response": None} if unit["id"] == "run-04" else unit
            for unit in inputs["units"]
        ],
    }
    for compute in (closed_form.compute, least_squares.compute):
        result = compute(selected, model)
        assert [point["support"]["status"] for point in result["probes"]] == [
            "hidden_extrapolation",
            "tested",
        ]
        a, b = result["optima"].values()
        assert a["coded"][0] < 0 < b["coded"][0]


def test_support_names_factors_outside_the_fitted_numeric_ranges():
    inputs, _ = DATASETS["E3"]
    result = closed_form.compute(inputs, inputs["models"]["quadratic"])
    assert result["probes"][0]["support"]["status"] == "outside_range"
    assert result["probes"][0]["support"]["factors"] == ["A"]
    assert result["probes"][1]["support"]["status"] == "untested"


def test_support_requires_a_fitted_categorical_combination():
    inputs, _ = DATASETS["Lost-corner"]
    result = closed_form.compute(inputs, {"terms": "main", "categorical": ["A", "B"]})
    support = result["probes"][0]["support"]
    assert support["status"] == "outside_range"
    assert support["factors"] == ["A", "B"]


def test_tested_status_requires_the_observed_point_within_the_category():
    inputs, _ = DATASETS["F"]
    selected = inputs | {"probes": [[1, 1, 0.0], [1, 1, 0.9e-9]]}
    result = closed_form.compute(selected, inputs["models"]["quadratic"])
    assert [point["support"]["status"] for point in result["probes"]] == ["tested", "untested"]
