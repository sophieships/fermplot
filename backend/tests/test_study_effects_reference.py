"""Check production Effects against the independent calculations."""

import json
from itertools import product
from pathlib import Path

import pytest

from app.services.study_effects import (
    Refusal,
    RefusalReason,
    Scale,
    StudyEffects,
    StudyUnit,
    fit_study_effects,
)

FIXTURES = Path(__file__).with_name("fixtures") / "effects_reference"


def _fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _fit(inputs, *, repetitions=1, kind=StudyEffects, model=None):
    factors = [item["name"] for item in inputs["factors"]]
    units = [
        StudyUnit(
            f"{row['id']}-{index}",
            row["block"],
            dict(zip(factors, row["levels"], strict=True)),
            [row["response"]],
            True,
        )
        for row in inputs["units"]
        for index in range(repetitions)
    ]
    result = fit_study_effects(
        units,
        factors,
        Scale.RAW,
        test_level=inputs["test_level"],
        power=inputs["power"],
        model=model,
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
def test_production_matches_reference_contrasts(name, model):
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
    for effect, key in zip(result.effects, keys, strict=True):
        ref = expected["effects"][key]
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
