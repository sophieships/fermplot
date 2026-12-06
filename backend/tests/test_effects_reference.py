"""Verify the independently computed Effects reference fixtures."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from scripts.effects_reference import closed_form, least_squares, optimum
from scripts.effects_reference.datasets import datasets
from scripts.effects_reference.designs import plackett_burman
from tests import independent_check

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = BACKEND / "tests" / "fixtures" / "effects_reference"
DATASETS = {name: (inputs, truth) for name, inputs, truth in datasets()}


def _compare(actual, expected, path):
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys(), path
        for key, value in expected.items():
            _compare(actual[key], value, (*path, key))
    elif isinstance(expected, list):
        assert len(actual) == len(expected), path
        for index, (value, reference) in enumerate(zip(actual, expected, strict=True)):
            _compare(value, reference, (*path, index))
    elif isinstance(expected, float):
        relative = 1e-8 if path[-1] == "p" else 1e-9
        absolute = 1e-12
        if "optima" in path and "coded" in path:
            absolute = 1e-6 if {"natural", "independent"}.intersection(path) else 1e-7
        assert actual == pytest.approx(expected, rel=relative, abs=absolute), path
    else:
        assert actual == expected, path


@pytest.mark.parametrize("name", sorted(DATASETS))
def test_independent_fits_reproduce_the_reference(name):
    fixture = json.loads((FIXTURES / f"{name}.json").read_text())
    inputs = fixture["inputs"]
    generated_inputs, truth = DATASETS[name]
    assert inputs == generated_inputs
    assert fixture["truth"] == truth
    assert fixture["provenance"]["seed"] == truth["seed"]

    for key, model in inputs["models"].items():
        expected = fixture["expected"][key]
        closed = closed_form.compute(inputs, model)
        natural = least_squares.compute(inputs, model)
        _compare(closed, expected, (key, "closed"))
        _compare(natural, expected, (key, "natural"))
        _compare(natural, closed, (key, "independent"))
        separate = independent_check.compute(inputs, model)
        _compare(separate, {field: expected[field] for field in separate}, (key, "from_units"))
        _compare(
            fixture["statsmodels"][key],
            {field: value for field, value in expected.items() if field != "aliases"},
            (key, "statsmodels"),
        )


def test_factorial_corner_inference_is_invariant_under_category_coding():
    inputs, _ = DATASETS["A-corners"]
    numeric = least_squares.compute(inputs, inputs["models"]["numeric"])
    categorical = least_squares.compute(inputs, inputs["models"]["categorical"])
    for key in ("rss", "df", "s", "type_ii", "effects", "pure_error", "lack_of_fit"):
        _compare(categorical[key], numeric[key], (key,))


def test_resolution_threshold_and_detectable_effect_accept_test_level_and_power():
    inputs, _ = DATASETS["C12"]
    model = inputs["models"]["main"]
    selected = {**inputs, "test_level": 0.10, "power": 0.90}
    result = closed_form.compute(selected, model)
    _compare(result, least_squares.compute(selected, model), ("custom_level_and_power",))
    default = closed_form.compute(inputs, model)["effects"]["A"]
    same_level = closed_form.compute({**selected, "power": 0.80}, model)["effects"]["A"]
    effect = result["effects"]["A"]
    assert effect["threshold"] < default["threshold"]
    assert effect["detectable"] > same_level["detectable"]


@pytest.mark.parametrize("name", ["C12", "C20"])
def test_plackett_burman_unused_contrasts_follow_factor_settings(name):
    inputs, _ = DATASETS[name]
    model = inputs["models"]["main"]
    reversed_rows = list(reversed(inputs["units"]))
    reversed_ids = [{**row, "id": f"run-{i:02d}"} for i, row in enumerate(reversed_rows)]
    fit = closed_form.compute(inputs, model)
    assert closed_form.compute({**inputs, "units": reversed_rows}, model) == fit
    _compare(closed_form.compute({**inputs, "units": reversed_ids}, model), fit, ("reindexed",))
    assert fit["unused_ss"] == pytest.approx(fit["rss"], abs=1e-12)


def test_plackett_burman_starts_with_the_published_signs():
    assert plackett_burman(12)[0].tolist() == [1, 1, -1, 1, 1, 1, -1, -1, -1, 1, -1]
    assert plackett_burman(20)[0].tolist() == [
        1,
        1,
        -1,
        -1,
        1,
        1,
        1,
        1,
        -1,
        1,
        -1,
        1,
        -1,
        -1,
        -1,
        -1,
        1,
        1,
        -1,
    ]


def test_residual_df_refusal_precedes_rank_and_preserves_alias_diagnostic():
    saturated, _ = DATASETS["Saturated"]
    fraction, _ = DATASETS["B4"]
    for compute in (closed_form.compute, least_squares.compute, independent_check.compute):
        result = compute(saturated, saturated["models"]["two_factor"])
        assert (result["refusal"], result["n"], result["columns"]) == (
            "no_residual_degrees_of_freedom",
            4,
            4,
        )
        result = compute(fraction, fraction["models"]["two_factor"])
        assert result["refusal"] == "no_residual_degrees_of_freedom"
        assert result["aliased_interaction"] == "B:C"


@pytest.mark.parametrize("name, model", [("J-confounded", "main"), ("Q1-center", "quadratic")])
def test_curvature_refuses_a_dependent_center_indicator(name, model):
    inputs, _ = DATASETS[name]
    for compute in (closed_form.compute, least_squares.compute, independent_check.compute):
        assert compute(inputs, inputs["models"][model])["curvature"] == {
            "refusal": "curvature_not_estimable",
            "reason": "indicator_adds_no_rank",
        }


@pytest.mark.parametrize("fixture", ["I", "A1"])
def test_curvature_excludes_planar_effects(fixture):
    inputs, _ = DATASETS[fixture]
    units = []
    for i, unit in enumerate(inputs["units"]):
        a, b, c = [
            (level == factor["levels"][-1]) - (level == factor["levels"][0])
            for level, factor in zip(unit["levels"], inputs["factors"], strict=True)
        ]
        response = 5 + a + 0.6 * b - 0.4 * c
        if (a, b, c) == (0, 0, 0):
            response += (-1) ** i * 0.02
        units.append({**unit, "response": response if unit["response"] is not None else None})
    for compute in (closed_form.compute, least_squares.compute, independent_check.compute):
        result = compute({**inputs, "units": units}, inputs["models"]["main"])
        if fixture == "I":
            assert result["curvature"] == {
                "refusal": "curvature_not_estimable",
                "reason": "non_centre_points_unbalanced",
            }
            assert result["lack_of_fit"]["f"] == pytest.approx(0, abs=1e-12)
        else:
            assert result["curvature"]["f"] == pytest.approx(0, abs=1e-12)


@pytest.mark.parametrize(
    "fixture, ss",
    [
        pytest.param("J", 0.42082016666666733, id="abc-confounded-blocks"),
        ("J-unequal", 0.5938463674242407),
        ("H1", 0.7820012820512824),
    ],
)
def test_curvature_with_complete_corners_stays_estimable(fixture, ss):
    inputs, _ = DATASETS[fixture]
    for model in inputs["models"].values():
        for compute in (closed_form.compute, least_squares.compute, independent_check.compute):
            assert compute(inputs, model)["curvature"]["ss"] == pytest.approx(ss, abs=1e-12)


def test_three_blocks_share_the_block_term_and_preserve_curvature():
    inputs, _ = DATASETS["J"]
    units = [
        {
            **unit,
            "id": f"{block}-{unit['id']}",
            "block": block,
            "response": unit["response"] + index,
        }
        for index, block in enumerate(("early", "late", "middle"))
        for unit in inputs["units"]
    ]
    for compute in (closed_form.compute, least_squares.compute, independent_check.compute):
        result = compute({**inputs, "units": units}, inputs["models"]["main"])
        assert result["type_ii"]["block"]["df"] == 2
        assert result["coefficients"]["block[late]"] == pytest.approx(1)
        assert result["coefficients"]["block[middle]"] == pytest.approx(2)
        assert result["pure_error"]["df"] == 25
        assert result["curvature"]["f"] > 0


def test_curvature_uses_saturated_corners_independently_of_model_terms():
    inputs, _ = DATASETS["H1"]
    for compute in (closed_form.compute, least_squares.compute):
        main = compute(inputs, inputs["models"]["main"])["curvature"]
        interaction = compute(inputs, inputs["models"]["two_factor"])["curvature"]
        assert main["ss"] == pytest.approx(interaction["ss"], abs=1e-12)
        assert main["main_effects_relative_ss"] == pytest.approx(0.7893463020833335)
        assert main["run_mean_ss"] == pytest.approx(0.589698)
        assert main["ss"] == pytest.approx(0.7820012820512824)


def test_exact_fit_has_zero_error_and_collapsed_intervals():
    inputs, _ = DATASETS["Exact"]
    for compute in (closed_form.compute, least_squares.compute):
        result = compute(inputs, inputs["models"]["two_factor"])
        assert result["rss"] == result["s"] == 0
        assert result["effects"]["A"]["interval"] == pytest.approx([0.68, 0.68])
        assert result["type_ii"]["A"]["p"] == 0
        assert result["type_ii"]["B"]["p"] == 1


def test_three_level_numeric_labels_choose_nine_as_the_reference():
    inputs, _ = DATASETS["Three-level"]
    result = least_squares.compute(inputs, inputs["models"]["two_factor"])
    assert result["effects"]["B[10]"]["estimate"] == pytest.approx(0.38625)
    assert result["type_ii"]["B"]["df"] == result["type_ii"]["A:B"]["df"] == 2
    assert result["screening"] is False
    exact, _ = DATASETS["Saturated"]
    assert least_squares.compute(exact, exact["models"]["main"])["screening"] is True


def test_reference_package_is_independent_of_the_application():
    package = BACKEND / "scripts" / "effects_reference"
    for path in [*package.rglob("*.py"), BACKEND / "tests" / "independent_check.py"]:
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            else:
                continue
            assert all(name.split(".")[0] != "app" for name in names), (path, node.lineno)


def test_generator_writes_identical_json_on_two_runs(tmp_path):
    first, second = (tmp_path / name for name in ("first", "second"))
    commit = json.loads((FIXTURES / "A1.json").read_text())["provenance"]["commit"]
    for out in (first, second):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "scripts.effects_reference",
                "--commit",
                commit,
                "--out",
                str(out),
            ],
            cwd=BACKEND,
            check=True,
        )
    assert sorted(path.stem for path in first.glob("*.json")) == sorted(DATASETS)
    assert sorted(path.stem for path in second.glob("*.json")) == sorted(DATASETS)
    for path in first.glob("*.json"):
        assert path.read_bytes() == (second / path.name).read_bytes()
