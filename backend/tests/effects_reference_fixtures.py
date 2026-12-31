"""Fit the Effects reference designs and check a fit against their expected values."""

import json
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import fit_effects_design, fit_study_effects
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign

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
            assert getattr(actual, field) is None, field
        else:
            assert getattr(actual, field) == pytest.approx(value, rel=tolerance, abs=1e-12), field
