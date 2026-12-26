"""Check production Effects against the independent calculations."""

import json
import math
from decimal import Decimal, localcontext
from itertools import product
from pathlib import Path

import numpy as np
import pytest

from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.services.effects.fit import model as study_effects
from app.services.effects.fit.contrasts import EquivalenceContrast
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.model import fit_effects_design, fit_study_effects
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign

pytestmark = pytest.mark.reference

FIXTURES = Path(__file__).with_name("fixtures") / "effects_reference"


def _fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _fit(
    inputs,
    *,
    repetitions=1,
    kind=StudyEffects,
    model=None,
    numeric=False,
    authored=False,
    equivalence=(),
):
    factors = [item["name"] for item in inputs["factors"]]
    declared_numeric = {
        item["name"] for item in inputs["factors"] if numeric and item["kind"] == "numeric"
    }
    with localcontext() as context:
        context.prec = 40
        centers = tuple(
            (Decimal(item["levels"][0]) + Decimal(item["levels"][-1])) / 2
            for item in inputs["factors"]
            if item["name"] in declared_numeric
        )
    units = [
        StudyUnit(
            f"{row['id']}-{index}",
            row["block"],
            dict(zip(factors, row["levels"], strict=True)),
            [row["response"]],
            True,
            center=bool(centers)
            and centers
            == tuple(
                Decimal(level)
                for factor, level in zip(factors, row["levels"], strict=True)
                if factor in declared_numeric
            ),
        )
        for row in inputs["units"]
        for index in range(repetitions)
    ]
    scale = Scale(inputs.get("scale", "raw"))
    settings = dict(test_level=inputs["test_level"], power=inputs["power"])
    if authored:
        design = StudyEffectsDesign(units, factors, model, numeric_factors=declared_numeric)
        result = fit_effects_design(
            design,
            [unit.responses for unit in design.units],
            scale,
            max_cells=None,
            equivalence=equivalence,
            declared_numeric=declared_numeric,
            **settings,
        )
    else:
        result = fit_study_effects(
            units, factors, scale, model=model, declared_numeric=declared_numeric, **settings
        )
    assert isinstance(result, kind), result
    return result


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("A-corners", "categorical"),
        ("B4", "main"),
        ("B5", "main"),
        ("C12", "main"),
        ("C12-level-power", "main"),
        ("C20", "main"),
        ("Exact", "two_factor"),
        ("Q1", "main"),
        ("Q2", "main"),
        ("Saturated", "main"),
        ("Three-level", "two_factor"),
    ],
)
def test_production_matches_reference_contrast_estimates(name, model):
    fixture = _fixture(name)
    inputs = fixture["inputs"]
    expected = fixture["expected"][model]
    result = _fit(inputs)

    assert result.screening == expected["screening"]
    assert result.residual_df == expected["df"]
    assert (result.test_level, result.power) == (inputs["test_level"], inputs["power"])
    keys = (
        ["A", "B[10]", "B[12]"] if name == "Three-level" else [f["name"] for f in inputs["factors"]]
    )
    effects = result.effects[: len(keys)]
    for effect, key in zip(effects, keys, strict=True):
        ref = expected["effects"][key]
        assert effect.estimate == pytest.approx(ref["estimate"], rel=1e-9, abs=1e-12), key
        if name == "Three-level" and key.startswith("B["):
            continue
        assert (
            effect.estimate,
            effect.low,
            effect.high,
            effect.resolution_threshold,
            effect.detectable_effect,
        ) == pytest.approx(
            (ref["estimate"], *ref["interval"], ref["threshold"], ref["detectable"]),
            rel=1e-9,
            abs=1e-12,
        ), key


def test_replicating_a_fraction_does_not_restore_the_rank_of_its_interactions():
    inputs = _fixture("B4")["inputs"]
    result = _fit(inputs, repetitions=2)

    assert result.screening
    assert result.residual_df == 11
    levels = [factor["levels"] for factor in inputs["factors"]]
    observed = {
        (levels[0][a], levels[1][b], levels[2][c], levels[3][(a + b + c) % 2])
        for a, b, c in product((0, 1), repeat=3)
    }
    assert {cell.levels: (cell.units, cell.run) for cell in result.cells} == {
        cell: (2, True) if cell in observed else (0, False) for cell in product(*levels)
    }


@pytest.mark.parametrize("name", ["B4", "B5", "C12", "C20"])
def test_main_effects_keep_the_reference_estimates_and_design_aliases(name):
    fixture = _fixture(name)
    expected = fixture["expected"]["main"]
    result = _fit(fixture["inputs"], model="main_effects")

    assert {effect.factor: effect.estimate for effect in result.effects} == pytest.approx(
        {key: effect["estimate"] for key, effect in expected["effects"].items()}, rel=1e-9
    )
    reference = {
        (left, right): r
        for left, aliases in expected["aliases"]["correlations"].items()
        for right, r in aliases.items()
    }
    correlations = {}
    for interaction in result.omitted_interactions:
        term = ":".join(interaction.factors)
        for alias in interaction.aliases:
            other = ":".join(alias.with_factors)
            pair = (other, term) if len(alias.with_factors) == 1 else (term, other)
            correlations[pair] = alias.correlation
            assert alias.kind == ("full" if abs(reference[pair]) == 1.0 else "partial")
    assert correlations == pytest.approx(reference, abs=1e-12)


def test_requested_interactions_refuse_the_first_rank_deficient_interaction():
    result = _fit(
        _fixture("B4")["inputs"], repetitions=2, kind=Refusal, model="two_factor_interactions"
    )

    assert (result.reason, result.factors) == (RefusalReason.INTERACTION_NOT_ESTIMABLE, ("B", "C"))


def test_i_corners_refuse_when_a_missing_response_leaves_no_residual_df():
    inputs = _fixture("I")["inputs"]
    result = _fit({**inputs, "units": inputs["units"][:8]}, kind=Refusal)

    assert result.reason is RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM


@pytest.mark.parametrize(
    ("name", "reference"),
    [
        ("A-corners", "categorical"),
        ("A-corners", "numeric"),
        *(
            (name, reference)
            for name in ("A1", "A2", "A3", "I")
            for reference in ("main", "two_factor")
        ),
    ],
)
def test_centered_fits_match_reference_coefficients_and_intervals(name, reference, monkeypatch):
    fixture = _fixture(name)
    inputs = fixture["inputs"]
    expected = fixture["expected"][reference]
    fits = []
    ols = study_effects.EffectsOLS

    def record_fit(*args, **kwargs):
        fit = ols(*args, **kwargs)
        fits.append(fit)
        return fit

    monkeypatch.setattr(study_effects, "EffectsOLS", record_fit)
    result = _fit(
        inputs,
        model="main_effects" if reference == "main" else "two_factor_interactions",
        numeric=reference != "categorical",
    )
    (fit,) = fits
    columns = ["intercept", *((":".join(term.factors)) for term in result.terms)]
    assert (len(result.units), result.residual_df) == (expected["n"], expected["df"])
    observed = {}
    for label, row in zip(columns, np.eye(len(columns)), strict=True):
        estimate, se = fit.estimate(row)
        observed[f"{label} coefficient"] = (estimate, expected["coefficients"][label])
        observed[f"{label} coefficient SE"] = (se, expected["coefficient_se"][label])
    endpoints = {factor["name"]: factor["levels"][-1] for factor in inputs["factors"]}
    starts = {factor["name"]: factor["levels"][0] for factor in inputs["factors"]}
    effects = {
        effect.factor: effect
        for effect in result.effects
        if effect.level == endpoints[effect.factor] and effect.reference == starts[effect.factor]
    }
    for factor, ref in expected["effects"].items():
        effect = effects[factor]
        if sum(margin.factor == factor for margin in result.margins) > 2:
            assert effect.estimate == pytest.approx(ref["estimate"], rel=1e-9, abs=1e-12)
            assert effect.low <= ref["interval"][0] + 1e-12
            assert effect.high >= ref["interval"][1] - 1e-12
            continue
        for label, actual, value in zip(
            ("estimate", "low", "high", "threshold", "detectable"),
            (
                effect.estimate,
                effect.low,
                effect.high,
                effect.resolution_threshold,
                effect.detectable_effect,
            ),
            (ref["estimate"], *ref["interval"], ref["threshold"], ref["detectable"]),
            strict=True,
        ):
            observed[f"{effect.factor} effect {label}"] = (actual, value)
        assert effect.resolved == (abs(ref["estimate"]) > ref["threshold"])
    for label, (actual, value) in observed.items():
        assert actual == pytest.approx(value, rel=1e-9, abs=1e-12), label


def test_two_level_grid_reports_equivalent_numeric_and_categorical_effects():
    inputs = _fixture("A-corners")["inputs"]
    numeric, categorical = _fit(inputs, numeric=True), _fit(inputs)

    for coded, treatment in zip(numeric.effects, categorical.effects, strict=True):
        assert (coded.estimate, coded.low, coded.high) == pytest.approx(
            (treatment.estimate, treatment.low, treatment.high), rel=1e-9, abs=1e-12
        )
        assert coded.resolved == treatment.resolved


def test_crossed_multilevel_factor_reports_the_extra_pair():
    fixture = _fixture("Three-level")
    inputs = fixture["inputs"]
    inputs["factors"][1]["kind"] = "numeric"
    result = _fit(inputs, numeric=True)

    ref = fixture["expected"]["two_factor"]["effects"]
    assert result.residual_df == 6
    a, b10, b12, extra = result.effects
    assert (a.estimate, a.low, a.high) == pytest.approx(
        (ref["A"]["estimate"], *ref["A"]["interval"]), rel=1e-9, abs=1e-12
    )
    assert (b10.estimate, b12.estimate) == pytest.approx(
        (ref["B[10]"]["estimate"], ref["B[12]"]["estimate"])
    )
    assert (extra.factor, extra.level, extra.reference) == ("B", "12", "10")
    assert extra.estimate == pytest.approx(ref["B[12]"]["estimate"] - ref["B[10]"]["estimate"])


@pytest.mark.parametrize(
    ("shift", "scale"), [("10000000000000000000000000000000", "1"), ("0", "0.01")]
)
def test_effects_and_calls_survive_affine_changes_to_natural_units(shift, scale):
    fixture = _fixture("I")
    inputs = fixture["inputs"]
    with localcontext() as context:
        context.prec = 40

        def changed(level):
            return str(Decimal(shift) + Decimal(scale) * Decimal(level))

        inputs["factors"][0]["levels"] = [
            changed(level) for level in inputs["factors"][0]["levels"]
        ]
        for row in inputs["units"]:
            row["levels"][0] = changed(row["levels"][0])
    result = _fit(inputs, numeric=True)
    endpoint = inputs["factors"][0]["levels"][-1]
    effect = next(
        effect for effect in result.effects if effect.factor == "A" and effect.level == endpoint
    )
    assert (effect.estimate, effect.low, effect.high) == pytest.approx(
        (1.142375, -0.2477541148, 2.5325041148), rel=1e-9, abs=1e-12
    )
    assert not effect.resolved


@pytest.mark.parametrize(
    ("name", "categorical_refusal", "model", "residual_df"),
    [
        ("G", RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM, "main_effects", 6),
    ],
)
def test_numeric_designs_fit_without_crossing_every_pair_of_levels(
    name, categorical_refusal, model, residual_df
):
    inputs = _fixture(name)["inputs"]

    categorical = _fit(inputs, kind=Refusal)
    result = _fit(inputs, numeric=True)

    assert categorical.reason is categorical_refusal
    assert (result.model, result.residual_df) == (model, residual_df)
    assert all(coding.kind == "numeric" for coding in result.factor_coding.values())


def test_eight_factor_definitive_screening_starts_with_numeric_main_effects():
    names = tuple("ABCDEFGH")
    conference = [[0, *([1] * 7)]]
    conference += [
        [-1, *(0 if i == j else 1 if (j - i) % 7 in {1, 2, 4} else -1 for j in range(7))]
        for i in range(7)
    ]
    points = [*conference, *[[-value for value in row] for row in conference], [0] * 8]
    units = [
        StudyUnit(
            str(i),
            None,
            dict(zip(names, map(str, row), strict=True)),
            [4 + row[0] + row[2] * row[3]],
            True,
            center=i == 16,
        )
        for i, row in enumerate(points)
    ]
    result = fit_study_effects(
        units, names, Scale.RAW, test_level=0.05, power=0.8, declared_numeric=names
    )

    assert isinstance(result, StudyEffects)
    assert result.model == "main_effects"
    assert result.residual_df == 8
    assert all(coding.kind == "numeric" for coding in result.factor_coding.values())
    effect = next(
        effect for effect in result.effects if (effect.factor, effect.level) == ("A", "1")
    )
    assert effect.estimate == pytest.approx(2)


@pytest.mark.parametrize("names", [("Dose",), ("Dose", "Feed")])
def test_dose_series_and_three_by_three_grid_keep_level_means(names):
    units = [
        StudyUnit(
            str(i),
            None,
            dict(zip(names, map(str, point), strict=True)),
            [5 + 2 * (point[0] == 0) + replicate],
            True,
            center=len(names) == 2 and not any(point),
        )
        for i, (point, replicate) in enumerate(
            product(product((-1, 0, 1), repeat=len(names)), (0, 1))
        )
    ]
    result = fit_study_effects(
        units, names, Scale.RAW, test_level=0.05, power=0.8, declared_numeric=names
    )

    assert isinstance(result, StudyEffects)
    assert result.factor_coding["Dose"].kind == "categorical"
    middle = next(
        effect for effect in result.effects if (effect.factor, effect.level) == ("Dose", "0")
    )
    assert middle.estimate == pytest.approx(2)


def test_box_behnken_with_categorical_coding_adjusts_its_comparisons():
    result = _fit(_fixture("F")["inputs"], model="main_effects", authored=True)

    assert result.residual_df == 8
    assert (result.residual_sd, result.residual_sum_of_squares) == pytest.approx(
        (0.10125370363596607, 0.0820185000000004), rel=1e-9, abs=1e-12
    )
    expected = {
        ("A", "1.95"): (1.1919999999999993, 1.0450981783596838, 1.3389018216403148),
        ("A", "3.25"): (1.61925, 1.454146605787411, 1.784353394212589),
        ("B", "0.35"): (1.1986249999999987, 1.0517231783596832, 1.3455268216403142),
        ("B", "2.15"): (1.483999999999999, 1.31889660578741, 1.6491033942125881),
        ("C", "3.75"): (0.9059999999999999, 0.7590981783596844, 1.0529018216403154),
        ("C", "6.15"): (1.28725, 1.122146605787411, 1.452353394212589),
    }
    first = {
        name: next(m.level for m in result.margins if m.factor == name) for name in result.factors
    }
    actual = {(e.factor, e.level): e for e in result.effects if e.reference == first[e.factor]}
    assert actual.keys() == expected.keys()
    for key, (estimate, low, high) in expected.items():
        assert actual[key].estimate == pytest.approx(estimate, rel=1e-9, abs=1e-12)
        assert actual[key].low < low < high < actual[key].high


FIT_CHECK_CASES = [
    *(
        (name, model)
        for name in ("A1", "A2", "A3", "H1", "J", "J-confounded", "J-unequal", "Exact", "I")
        for model in ("main", "two_factor")
    ),
    ("A-corners", "categorical"),
    ("A-corners", "numeric"),
    *((name, "main") for name in ("B4-center", "B5-center", "G", "Q1-center", "Saturated")),
    ("J-three-blocks", "two_factor"),
]


def _assert_check(actual, reference, reason):
    assert actual.reason == reason
    assert actual.df == (reference.get("df") if reference else None)
    for field, key, tolerance in (
        ("sum_of_squares", "ss", 1e-9),
        ("f_statistic", "f", 1e-9),
        ("p_value", "p", 1e-8),
    ):
        value = reference.get(key) if reference else None
        if value is None:
            assert getattr(actual, field) is None
        else:
            assert getattr(actual, field) == pytest.approx(value, rel=tolerance, abs=1e-12)


@pytest.mark.parametrize(("name", "reference"), FIT_CHECK_CASES)
def test_fit_checks_match_the_reference(name, reference):
    fixture = _fixture(name)
    inputs, expected = fixture["inputs"], fixture["expected"][reference]
    result = _fit(
        inputs,
        model="main_effects" if reference == "main" else "two_factor_interactions",
        numeric=reference != "categorical",
    )
    checks = result.fit_checks
    pure_error = expected["pure_error"]
    pure_error_reason = {
        "G": "no_repeated_design_points",
        "Saturated": "no_repeated_design_points",
        "Exact": "zero_pure_error",
    }.get(name)
    _assert_check(checks.pure_error, pure_error, pure_error_reason)
    lack_of_fit = expected["lack_of_fit"]
    _assert_check(
        checks.lack_of_fit,
        lack_of_fit,
        "no_lack_of_fit_df" if (name, reference) == ("Exact", "two_factor") else pure_error_reason,
    )
    curvature = expected["curvature"]
    curvature_reason = "curvature_not_applicable" if curvature is None else curvature.get("refusal")
    _assert_check(checks.curvature, curvature, curvature_reason)
    warnings = ["lack_of_fit_resolved"] if lack_of_fit["warn"] else []
    if curvature and curvature.get("p", 1.0) < inputs["test_level"]:
        warnings.append("curvature_resolved")
    assert result.warnings == warnings


def test_one_factor_quadratic_has_pure_error_but_no_curvature_test():
    fixture = _fixture("Q1-center")
    expected = fixture["expected"]["quadratic"]
    result = _fit(fixture["inputs"], model="full_quadratic", numeric=True)
    checks = result.fit_checks

    _assert_check(checks.pure_error, expected["pure_error"], None)
    _assert_check(checks.lack_of_fit, expected["lack_of_fit"], "no_lack_of_fit_df")
    _assert_check(checks.curvature, expected["curvature"], "curvature_not_estimable")
    assert not result.warnings
    assert result.canonical_analysis is None


@pytest.mark.parametrize("name", ["Q1", "Q2", "Q3"])
def test_equivalence_matches_the_reference(name):
    fixture = _fixture(name)
    inputs, expected = fixture["inputs"], fixture["expected"]["main"]["equivalence"]
    lower, upper = inputs["equivalence_margins"]
    factor = inputs["factors"][0]
    reference, level = factor["levels"]
    margin = (
        {"ratio_low": lower, "ratio_high": upper}
        if inputs.get("scale") == "log"
        else {"low": lower, "high": upper}
    )
    target = AnalysisPlanEquivalenceTarget(
        response_id="00000000-0000-4000-8000-000000000001",
        factor_id="00000000-0000-4000-8000-000000000002",
        level=level,
        reference_level=reference,
        **margin,
    )
    fitted = _fit(
        inputs,
        model="main_effects",
        numeric=name != "Q1",
        authored=True,
        equivalence=[EquivalenceContrast(target, factor["name"], False)],
    )
    (equivalence,) = fitted.equivalence
    result = equivalence.result
    assert result is not None
    assert (result.estimate, result.low, result.high) == pytest.approx(
        (expected["estimate"], *expected["interval"]), rel=1e-9, abs=1e-12
    )
    assert result.p_value == pytest.approx(expected["p"], rel=1e-8, abs=1e-12)
    assert result.verdict == expected["verdict"].replace(" ", "_")


def _equivalence(
    units,
    margins,
    scale=Scale.RAW,
    *,
    factor="A",
    strata=None,
    reverse=False,
    model="main_effects",
    numeric=(),
):
    names = ("ratio_low", "ratio_high") if scale is Scale.LOG else ("low", "high")
    reference, level = ("hi", "lo") if reverse else ("lo", "hi")
    target = AnalysisPlanEquivalenceTarget(
        response_id="00000000-0000-4000-8000-000000000001",
        factor_id="00000000-0000-4000-8000-000000000002",
        level=level,
        reference_level=reference,
        **dict(zip(names, margins, strict=True)),
    )
    design = StudyEffectsDesign(
        units, tuple(units[0].levels), model, numeric_factors=numeric, factor_strata=strata
    )
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        scale,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=(),
        equivalence=[EquivalenceContrast(target, factor, False)],
    )
    assert isinstance(result, StudyEffects), result
    return result.equivalence[0].result


def _pairs(*pairs, blocked):
    return [
        StudyUnit(f"{index}-{level}", str(index) if blocked else None, {"A": level}, [value], True)
        for index, pair in enumerate(pairs)
        for level, value in zip(("lo", "hi"), pair, strict=True)
    ]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("pairs", "blocked", "scale", "margins"),
    [
        (((7.0, 7.1),) * 2, False, Scale.RAW, (-0.1, 0.1)),
        (((3.0, 3.1),) * 2, False, Scale.RAW, (-0.1, 0.1)),
        (((0.0, 0.1),) * 2, False, Scale.RAW, (-0.1, 0.1)),
        (((1.1, 1.2), (1.2, 1.3)), True, Scale.RAW, (-0.1, 0.1)),
        (((900.1, 900.2), (900.2, 900.3)), True, Scale.RAW, (-0.1, 0.1)),
        (((10, 11),) * 2, False, Scale.LOG, (1 / 1.1, 1.1)),
        (((10, 12),) * 2, False, Scale.LOG, (1 / 1.2, 1.2)),
    ],
)
def test_recorded_change_equal_to_a_margin_is_not_equivalent(
    pairs, blocked, scale, margins, reverse
):
    result = _equivalence(_pairs(*pairs, blocked=blocked), margins, scale, reverse=reverse)
    assert (result.verdict, result.p_value) == ("not_shown_equivalent", 0.5)


@pytest.mark.parametrize(
    ("high", "verdict", "p"),
    [(7.09, "equivalent", 0), (7.0999, "equivalent", 0), (7.1001, "not_shown_equivalent", 1)],
)
def test_recorded_change_beside_a_margin_keeps_its_side(high, verdict, p):
    result = _equivalence(_pairs((7.0, high), (7.0, high), blocked=False), (-0.1, 0.1))
    assert (result.verdict, result.p_value) == (verdict, p)


@pytest.mark.parametrize("factor", ["A", "B"])
def test_split_plot_change_equal_to_a_margin_is_not_equivalent(factor):
    changes = {"A": (0.1, 0.4), "B": (0.4, 0.1)}[factor]
    units = [
        StudyUnit(
            f"{plot}-{a}-{b}",
            None,
            {"A": a, "B": b},
            [round(7 + changes[0] * (a == "hi") + changes[1] * (b == "hi"), 1)],
            True,
            whole_plot_label=f"{plot}-{a}",
        )
        for plot, a, b in product("12", ("lo", "hi"), ("lo", "hi"))
    ]
    strata = {"A": "whole_plot", "B": "sub_plot"}
    result = _equivalence(units, (-0.1, 0.1), factor=factor, strata=strata)
    assert (result.verdict, result.p_value) == ("not_shown_equivalent", 0.5)


def _levels(low, high):
    """Make one unit from each list of readings."""
    return [
        StudyUnit(f"{index}-{level}", None, {"A": level}, readings, True)
        for level, units in (("lo", low), ("hi", high))
        for index, readings in enumerate(units)
    ]


def _verdict(result):
    return result.verdict, result.p_value


INSIDE, CONTACT, OUTSIDE = (
    ("equivalent", 0),
    ("not_shown_equivalent", 0.5),
    ("not_shown_equivalent", 1),
)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("low", "high", "margin", "expected"),
    [
        (0.0, 1.0, 2.5, INSIDE),
        (2.0**52, 2.0**52 + 1, 2.5, INSIDE),
        (2.0**52, 2.0**52 + 1, 1.0, CONTACT),
        (2.0**52, 2.0**52 + 1, 0.5, OUTSIDE),
        (7.0, 7.099999999999999, 0.1, INSIDE),
        (7.0, 7.100000000000001, 0.1, OUTSIDE),
        # The bound lies between the stored difference and the recorded one.
        (7.0, 7.1, 0.0999999999999999, CONTACT),
        (3.0, 3.1, 0.10000000000000005, CONTACT),
        # The recorded difference is below 1 but rounds to it, as the reported endpoint does.
        (1e-17, 1.0, 1.0, CONTACT),
    ],
)
def test_exact_change_is_inside_only_when_stored_and_recorded_changes_are(
    low, high, margin, expected, reverse
):
    result = _equivalence(_levels([[low]] * 2, [[high]] * 2), (-margin, margin), reverse=reverse)
    assert _verdict(result) == expected


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("low", "high", "change", "decimal_change"),
    [
        (1.0000000000000002e17, 1.0000000000000003e17, 16, 10),
        (1.0000000000000003e17, 1.0000000000000005e17, 16, 20),
    ],
)
def test_unresolved_decimals_do_not_override_the_represented_change(
    low, high, change, decimal_change, reverse
):
    units = _levels([[low]] * 2, [[high]] * 2)

    def judge(margin):
        return _equivalence(units, (-margin, margin), reverse=reverse)

    assert judge(100).estimate == (-change if reverse else change)
    assert _verdict(judge(change)) == CONTACT
    expected = INSIDE if decimal_change > change else OUTSIDE
    assert _verdict(judge(decimal_change)) == _verdict(judge((change + decimal_change) / 2))
    assert _verdict(judge(decimal_change)) == expected


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("low", "high", "scale", "margins"),
    [
        ([0.0, 0.0], [7.1, -6.9], Scale.RAW, (-0.1, 0.1)),
        ([0.0, 0.0], [7.2, -7.0], Scale.RAW, (-0.1, 0.1)),
        ([0.0, 0.0], [0.1, 0.1], Scale.RAW, (-0.1, 0.1)),
        ([2, 8], [4.4], Scale.LOG, (1 / 1.1, 1.1)),
        ([1], [1000], Scale.LOG, (0.001, 1000)),
    ],
)
def test_grouped_contact_and_reciprocal_ratios(low, high, scale, margins, reverse):
    result = _equivalence(_levels([low] * 2, [high] * 2), margins, scale, reverse=reverse)
    assert _verdict(result) == CONTACT


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("numeric", [(), ("B",)])
def test_contact_averages_other_factors_exactly(numeric, reverse):
    # Rounding 1/3 in the level average, or in the numeric code, moves these changes off 0.1.
    changes = dict(zip("124", (0.1,) * 3 if numeric else (-1000.0, 0.0, 1000.3), strict=True))
    units = [
        StudyUnit(
            f"{index}-{a}-{b}",
            None,
            {"A": a, "B": b},
            [round(1000.7 * int(b) + changes[b] * (a == "hi"), 1)],
            True,
        )
        for a, b in product(("lo", "hi"), "124")
        for index in range(1 if numeric and (a, b) == ("lo", "2") else 2)
    ]
    model = "main_effects" if numeric else "two_factor_interactions"
    result = _equivalence(units, (-0.1, 0.1), model=model, numeric=numeric, reverse=reverse)
    assert _verdict(result) == CONTACT


@pytest.mark.parametrize("reverse", [False, True])
def test_whole_plot_contact_ignores_variation_within_plots(reverse):
    within = {("1", "lo"): 0.3, ("2", "lo"): -0.3, ("1", "hi"): 0.2, ("2", "hi"): -0.2}
    units = [
        StudyUnit(
            f"{plot}-{a}-{b}",
            None,
            {"A": a, "B": b},
            [round(7 + 0.1 * (a == "hi") + within[plot, a] * (1 if b == "hi" else -1), 1)],
            True,
            whole_plot_label=f"{plot}-{a}",
        )
        for plot, a, b in product("12", ("lo", "hi"), ("lo", "hi"))
    ]
    strata = {"A": "whole_plot", "B": "sub_plot"}
    result = _equivalence(units, (-0.1, 0.1), strata=strata, reverse=reverse)
    assert _verdict(result) == CONTACT
    result = _equivalence(units, (-0.1, 0.1), factor="B", strata=strata, reverse=reverse)
    assert 0 < result.p_value < 1 and result.low < result.estimate < result.high


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("scale", list(Scale))
@pytest.mark.parametrize(
    ("low", "high"),
    [
        ([[1], [1]], [[1], [1.1]]),
        ([[9.5], [10], [10.25]], [[10.5], [11, 11.5], [9.75]]),
        ([[2.0**40], [2.0**40 + 1]], [[2.0**40 + 1], [2.0**40 + 0.5]]),
    ],
)
def test_noisy_interval_must_lie_strictly_inside_its_reported_margins(low, high, scale, reverse):
    units = _levels(low, high)
    wide = (1e-3, 1e3) if scale is Scale.LOG else (-1e3, 1e3)
    free = _equivalence(units, wide, scale, reverse=reverse)
    assert free.low < free.estimate < free.high
    for end, away in (("low", -math.inf), ("high", math.inf)):
        bound = getattr(free, end)
        for _ in range(4):
            margins = (bound, wide[1]) if end == "low" else (wide[0], bound)
            result = _equivalence(units, margins, scale, reverse=reverse)
            assert (result.estimate, result.low, result.high) == (
                free.estimate,
                free.low,
                free.high,
            )
            strict = margins[0] < result.low and result.high < margins[1]
            assert strict or result.verdict == "not_shown_equivalent"
            assert result.p_value == pytest.approx(0.05, abs=1e-3)
            bound = math.nextafter(bound, away)
        clear = bound * (1 - 1e-6 if away < 0 < bound or bound < 0 < away else 1 + 1e-6)
        margins = (clear, wide[1]) if end == "low" else (wide[0], clear)
        assert _equivalence(units, margins, scale, reverse=reverse).verdict == "equivalent"


def test_tost_at_a_margin_follows_the_represented_readings():
    groups = {
        "a": [4.1, 4.4, 4.0],
        "lo": [5.2, 5.5, 5.1],
        "hi": [5.3, 5.9, 5.6],
        "d": [4.2, 4.5, 4.1],
    }
    units = [
        StudyUnit(f"{name}{i}", None, {"A": name}, [value], True)
        for name, readings in groups.items()
        for i, value in enumerate(readings)
    ]
    # Substituting the printed decimals moves the lower endpoint inside by 2.93e-16.
    result = _equivalence(units, (-0.022743006528103463, 50.0))
    assert (result.low, result.high) == (-0.022743006528103463, 0.6894096731947701)
    assert _verdict(result) == ("not_shown_equivalent", 0.05)
    outside = _equivalence(units, (-0.022743006528103467, 50.0))
    assert _verdict(outside) == ("equivalent", 0.049999999999999996)


def test_noisy_ratio_reported_on_its_bound_is_not_equivalent():
    units, bound = _levels([[1], [1]], [[1], [1.1]]), 1.205394941163945
    result = _equivalence(units, (0.5, bound), Scale.LOG)
    assert result.high == bound
    assert result.verdict == "not_shown_equivalent"
    assert result.p_value == pytest.approx(0.05)


def test_zero_weight_reading_does_not_change_contact():
    units = _levels([[7.0]] * 2, [[7.1]] * 2)
    units.extend(
        StudyUnit(f"other-{i}", None, {"A": "other"}, [1.0000000000000002], True) for i in range(2)
    )
    assert _verdict(_equivalence(units, (-0.1, 0.1))) == CONTACT


@pytest.mark.parametrize("blocks", [33, 34])
def test_many_blocks_keep_contact_in_a_complete_crossing(blocks):
    units = [
        StudyUnit(f"{i}-{a}-{b}", str(i), {"A": a, "B": b}, [7.1 if a == "hi" else 7.0], True)
        for i, a, b in product(range(blocks), ("lo", "hi"), "124")
    ]
    assert _verdict(_equivalence(units, (-0.1, 0.1), numeric=("B",))) == CONTACT


def test_incomplete_crossing_uses_the_fitted_margin_at_a_tested_midpoint():
    rows = [
        ("lo", "-1", -1e16),
        ("lo", "0", 1.0),
        ("hi", "-1", -1e16 + 100),
        ("hi", "0", 100.0),
        ("hi", "1", 1e16 + 100),
    ]
    units = [StudyUnit(f"{a}-{b}", None, {"A": a, "B": b}, [value], True) for a, b, value in rows]
    result = _equivalence(units, (-99.4, 99.4), numeric=("B",))
    assert result.estimate == 99.4
    assert _verdict(result) == CONTACT


def test_three_degree_equivalence_keeps_contact_when_only_the_endpoint_rounds():
    # The change is 1/2 with SE = 5/6. The exact upper endpoint
    # 2.4611361956681865647... rounds up to the declared bound.
    units = _levels([[0.0], [1.0], [2.0]], [[1.0], [2.0]])
    result = _equivalence(units, (-2.0, 2.4611361956681868))
    assert (result.low, result.high) == (-1.4611361956681865, 2.4611361956681868)
    assert result.verdict == "not_shown_equivalent"
    assert _equivalence(units, (-2.0, 2.461136195668187)).verdict == "equivalent"


def test_noisy_equivalence_preserves_the_exact_thirds_in_an_interaction():
    # Across the three columns the changes are -9, 11 and 1. Their average has
    # SE sqrt(1/6) and six error degrees of freedom. The upper end is 1.793300027583462319...
    units = [
        StudyUnit(f"{a}-{j}-{k}", None, {"A": a, "B": str(j)}, [base + k], True)
        for a, starts in [("lo", (100, 100, 100)), ("hi", (91, 111, 101))]
        for j, base in enumerate(starts)
        for k in range(2)
    ]
    result = _equivalence(units, (-1000, 1.793300027583462), model="two_factor_interactions")
    assert result.estimate == 1
    assert result.high == 1.7933000275834623
    assert result.verdict == "not_shown_equivalent"


def test_equivalence_reports_the_same_numerical_zero_as_the_contrast():
    units = _levels([[7.1], [7.3]], [[7.2], [7.2]])
    result = _equivalence(units, (-1, 1))
    assert result.estimate == 0
    assert result.low < 0 < result.high


@pytest.mark.parametrize(("margin", "expected"), [(1000, INSIDE), (0.01, OUTSIDE), (0.1, None)])
def test_large_incomplete_crossing_withholds_only_an_unresolved_boundary(margin, expected):
    units = [
        StudyUnit(f"{i}-{a}-{b}", str(i), {"A": a, "B": b}, [7.1 if a == "hi" else 7.0], True)
        for i, a, b in product(range(40), ("lo", "hi"), "124")
        if (i, a, b) != (0, "hi", "4")
    ]
    result = _equivalence(units, (-margin, margin), numeric=("B",))
    assert (None if result is None else _verdict(result)) == expected


def test_incomplete_crossing_projects_both_sides_of_the_contrast():
    rows = [
        ("lo", "-1", -1e16),
        ("lo", "0", 1.0),
        ("hi", "-1", -1e16 + 100),
        ("hi", "-1", -1e16 + 100),
        ("hi", "0", 98.0),
        ("hi", "1", 1e16 + 100),
    ]
    units = [
        StudyUnit(str(i), None, {"A": a, "B": b}, [value], True)
        for i, (a, b, value) in enumerate(rows)
    ]
    result = _equivalence(units, (-99, 99), numeric=("B",))
    assert result.estimate == 99
    assert _verdict(result) == CONTACT
