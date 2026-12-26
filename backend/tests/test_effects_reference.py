"""Verify the independently computed Effects reference fixtures."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from scripts.effects_reference import closed_form, least_squares
from scripts.effects_reference.datasets import _data, datasets
from scripts.effects_reference.designs import plackett_burman
from scripts.effects_reference.power import f_multipliers, t_multipliers
from scripts.effects_reference.predictions import limit_verdict
from tests import independent_check

pytestmark = pytest.mark.reference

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
        if "optima" in path and ("coded" in path or "prediction" in path):
            absolute = 1e-6
        assert actual == pytest.approx(expected, rel=relative, abs=absolute), path
    else:
        assert actual == expected, path


def _fields(shape, reference):
    if isinstance(shape, dict):
        return {key: _fields(value, reference[key]) for key, value in shape.items()}
    return reference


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
        _compare(separate, _fields(separate, expected), (key, "from_units"))
        third = {field: value for field, value in expected.items() if field != "aliases"}
        if "optima" in third:
            third["optima"] = {
                cell: value
                if "refusal" in value
                else {field: value[field] for field in ("prediction", "interval_scope")}
                for cell, value in third["optima"].items()
            }
        _compare(fixture["statsmodels"][key], third, (key, "statsmodels"))


def test_a_probe_counts_only_runs_in_the_requested_block():
    inputs, _ = DATASETS["E2"]
    requests = [{"coded": [1, 0], "block": "early"}, {"coded": [1, 0], "block": "late"}, [1, 0]]
    result = least_squares.compute({**inputs, "probes": requests}, inputs["models"]["quadratic"])
    assert [p["support"]["status"] for p in result["probes"]] == ["untested", "tested", "tested"]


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


def test_block_averaged_predictions_and_limits():
    inputs, _ = DATASETS["E2"]
    result = least_squares.compute(inputs, inputs["models"]["quadratic"])
    cell = result["cells"][0]
    assert cell["mean_label"] == "average block"
    assert cell["estimate"] == pytest.approx(5.080167, abs=5e-7)
    assert cell["support"]["leverage"] == pytest.approx(1 / 6)
    assert cell["confidence"] == pytest.approx([5.020842, 5.139492], abs=5e-7)
    assert cell["one_sided"] == pytest.approx([4.954408, 5.205925], abs=5e-7)
    assert cell["prediction"] == pytest.approx([4.923208, 5.237126], abs=5e-7)
    late = result["probes"][-1]
    assert late["mean_label"] == "late"
    assert late["estimate"] == pytest.approx(5.488452, abs=5e-7)
    assert late["support"]["leverage"] == pytest.approx(0.2381, abs=5e-5)
    assert {name: value["verdict"] for name, value in result["limits"].items()} == {
        "minimum_4.9": "pass",
        "minimum_5.3": "fail",
        "minimum_5.0": "unknown",
        "maximum_5.3": "pass",
        "maximum_4.9": "fail",
        "maximum_5.2": "unknown",
        "range_4.9_to_5.3": "pass",
        "range_5.3_to_5.8": "fail",
        "range_5.0_to_5.3": "unknown",
    }
    assert result["limits"]["maximum_5.2"]["bounds"] == pytest.approx(
        [4.954408, 5.205925], abs=5e-7
    )
    assert result["limits"]["range_4.9_to_5.3"]["bounds"] == pytest.approx(
        [4.923208, 5.237126], abs=5e-7
    )


@pytest.mark.parametrize(
    "kind, limits, bounds, expected",
    [
        ("maximum", [2], [1.1, 2.1], "unknown"),
        ("maximum", [2], [1.3, 1.9], "pass"),
        ("maximum", [2], [2.05, 3.05], "fail"),
        ("maximum", [2], [1.2, 2], "unknown"),
        ("maximum", [2], [2, 2.4], "fail"),
        ("minimum", [2], [2, 2.4], "unknown"),
        ("minimum", [2], [1.2, 2], "fail"),
        ("range", [1, 2], [1, 1.8], "unknown"),
        ("range", [1, 2], [1.2, 2], "unknown"),
        ("range", [1, 2], [0.4, 1], "fail"),
        ("range", [1, 2], [2, 2.4], "fail"),
    ],
)
def test_limit_verdict_uses_strict_pass_and_inclusive_failure(kind, limits, bounds, expected):
    field = "prediction" if kind == "range" else "one_sided"
    assert limit_verdict({field: bounds}, kind, limits)["verdict"] == expected


def test_prediction_weights_unequal_blocks_equally():
    inputs, _ = DATASETS["E2"]
    selected = {
        **inputs,
        "units": [*inputs["units"][:-1], inputs["units"][-1] | {"response": None}],
    }
    result = least_squares.compute(selected, inputs["models"]["quadratic"])
    assert result["cells"][0]["estimate"] == pytest.approx(5.075453125, abs=1e-10)


def test_low_order_model_has_equal_variance_at_an_unrun_corner():
    inputs, _ = DATASETS["B4"]
    selected = {**inputs, "probes": [[1, 1, 1, 1], [1, 1, 1, -1]]}
    result = least_squares.compute(selected, inputs["models"]["main"])
    fitted, unrun = result["probes"]
    assert unrun["support"]["status"] == "untested"
    assert fitted["confidence"][1] - fitted["confidence"][0] == pytest.approx(
        unrun["confidence"][1] - unrun["confidence"][0]
    )


def test_missing_factorial_corner_correlates_a_square_with_an_interaction():
    inputs, _ = DATASETS["D4"]
    signs = [
        [
            (level == factor["levels"][-1]) - (level == factor["levels"][0])
            for level, factor in zip(unit["levels"], inputs["factors"], strict=True)
        ]
        for unit in inputs["units"]
        if unit["response"] is not None
    ]
    a, b, _ = np.array(signs).T
    assert np.corrcoef(a**2, a * b)[0, 1] == pytest.approx(-0.09174698042719671)


def test_log_fit_reports_effect_ratios_and_keeps_log_contrasts():
    inputs, _ = DATASETS["Q3"]
    result = least_squares.compute(inputs, inputs["models"]["main"])
    effect = result["effects"]["A"]
    assert effect["estimate"] == pytest.approx(1.1518058636116564)
    assert effect["log_contrast"] == pytest.approx(0.14133102690197438)
    assert effect["threshold"] > 1
    assert effect["detectable"] > effect["threshold"]
    assert effect["scale"] == "ratio"
    assert result["coefficients"]["scale"] == result["pure_error"]["scale"] == "log"


def test_truth_sums_before_rounding_even_after_cancellation():
    inputs, _ = _data(
        np.array([[-1, -1], [1, 1]]),
        {"intercept": 1e13, "A": 0.005, "B": -1e13},
        58409,
        0,
        models={"main": {"terms": "main"}},
    )
    assert inputs["units"][1]["response"] == 0.005


def test_both_power_paths_use_the_t_critical_value():
    for multipliers in (t_multipliers, f_multipliers):
        assert multipliers(10, 0.05, 0.80)[0] == pytest.approx(2.2281388519649385, rel=0, abs=1e-9)


def test_equivalence_verdict_can_differ_from_the_two_sided_effect_test():
    inputs, _ = DATASETS["Q2"]
    result = least_squares.compute(inputs, inputs["models"]["main"])
    low, high = result["effects"]["A"]["interval"]
    assert low < 0 < high
    assert result["equivalence"]["interval"][1] > 0.21
    assert result["equivalence"]["verdict"] == "not shown equivalent"


@pytest.mark.parametrize(
    ("name", "df", "se", "p"),
    [
        ("main", 8, 0.049776861467, 3.46891460028e-5),
        ("quadratic", 7, 0.052145914783, 9.20507379755e-5),
    ],
)
def test_tost_with_centers_uses_the_model_standard_error(name, df, se, p):
    inputs, _ = DATASETS["Q1-center"]
    model = inputs["models"][name]
    fixture = json.loads((FIXTURES / "Q1-center.json").read_text())
    for result in (
        closed_form.compute(inputs, model),
        least_squares.compute(inputs, model),
        fixture["statsmodels"][name],
    ):
        equ = result["equivalence"]
        assert equ["verdict"] == "equivalent"
        assert equ["df"] == df
        assert equ["se"] == pytest.approx(se, abs=1e-12)
        assert equ["p"] == pytest.approx(p, rel=1e-8)


def test_three_block_fixture_predicts_the_average_and_keeps_curvature():
    inputs, _ = DATASETS["J-three-blocks"]
    result = least_squares.compute(inputs, inputs["models"]["two_factor"])
    assert result["cells"][0]["estimate"] == pytest.approx(6.7115)
    assert result["cells"][0]["support"]["leverage"] == pytest.approx(1 / 18)
    assert result["curvature"]["p"] < 0.01


def test_strain_centers_provide_pure_error_for_estimable_curvature():
    inputs, _ = DATASETS["H2-replicated"]
    result = closed_form.compute(inputs, inputs["models"]["two_factor"])
    assert result["pure_error"]["df"] == 2
    assert result["curvature"]["f"] > 0
    assert result["curvature"]["p"] is not None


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


@pytest.mark.parametrize("offset", [0, 2**40])
def test_reference_fits_keep_small_residual_variation_after_translation(offset):
    template, _ = DATASETS["Q2"]
    inputs = dict(template)
    inputs["units"] = [
        {**row, "response": float(offset + value)}
        for row, value in zip(template["units"][:4], (0, 2, 2, 4), strict=True)
    ]
    for compute in (closed_form.compute, least_squares.compute, independent_check.compute):
        result = compute(inputs, inputs["models"]["main"])
        assert result["rss"] == pytest.approx(4, rel=1e-12)
        assert result["pure_error"]["ss"] == pytest.approx(4, rel=1e-12)
        assert result["coefficients"]["A"] == pytest.approx(1, rel=1e-12)
        assert result["type_ii"]["A"]["p"] == pytest.approx(0.2928932188134525)
