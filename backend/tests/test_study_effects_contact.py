"""Fitted grids and named predictions at planned decimal settings."""

from dataclasses import replace
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.core.study_levels import FactorStratum
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.services.effects.fit import term_precision
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.design import (
    CellBudgetExceeded,
    StudyUnit,
    coded_value,
)
from app.services.effects.fit.model import fit_effects_design
from app.services.effects.fit.prediction_read import named_prediction
from app.services.effects.fit.predictions import (
    fitted_grid,
)
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN, _response, _run, _scale, _study

pytestmark = pytest.mark.reference


def _fit(
    readings,
    *,
    scale=Scale.RAW,
    numeric=(),
    model="main_effects",
    blocks=None,
    plots=None,
    max_cells=None,
    **plan,
):
    """Fit ``(levels, values)`` rows. One row is one unit. Whole plots hold factor A."""
    names = tuple("ABCD"[: len(readings[0][0])])
    units = [
        StudyUnit(
            f"{i:03}",
            blocks[i] if blocks else None,
            dict(zip(names, levels, strict=True)),
            [float(value) for value in values],
            True,
            whole_plot_label=plots[i] if plots else None,
        )
        for i, (levels, values) in enumerate(readings)
    ]
    strata: dict[str, FactorStratum] | None = (
        {"A": "whole_plot", "B": "sub_plot"} if plots else None
    )
    design = StudyEffectsDesign(units, names, model, numeric_factors=numeric, factor_strata=strata)
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        scale,
        test_level=0.05,
        power=0.8,
        max_cells=max_cells,
        declared_numeric=numeric,
        comparisons=ComparisonPlan(**plan),
    )
    assert isinstance(result, StudyEffects), result
    return result


def test_the_best_two_levels_remain_distinct_far_from_the_first_level():
    rows = [
        ((name,), [mean])
        for name, mean in (("a", 10), ("b", 1.0000000000000002), ("c", 1))
        for _ in range(2)
    ]
    result = _fit(rows, objective=ResponseObjective.MINIMIZE)
    assert result.best_levels == {"A": "c"}
    assert [(e.level, e.best_call) for e in result.effects if e.priority == "primary"] == [
        ("c", "best")
    ]


def test_overlapping_numerical_ties_cannot_promote_a_rejected_level():
    step = 2.0**-52
    pairs = ((9, 9), (1 + 2 * step, 1 + step), (1, 1 + 2 * step), (1, 1 + step))
    rows = [
        ((a, b), [value])
        for a, pair in zip("abcd", pairs, strict=True)
        for b, value in zip("xy", pair, strict=True)
        for _ in range(2)
    ]
    result = _fit(rows, model="two_factor_interactions", objective=ResponseObjective.MINIMIZE)
    assert result.best_levels["A"] == "d"
    assert [
        (e.level, e.best_call)
        for e in result.effects
        if e.factor == "A" and e.priority == "primary"
    ] == [("d", "could_be_best")]


def _read(
    readings,
    confirmations=(),
    scale=Scale.RAW,
    *,
    setting="b",
    limit=None,
    lower=None,
    confirm=None,
    **plan,
):
    """Read in-memory fitted and validation runs as the experiment page does."""
    response = _response()
    factor = ActiveFactor(uuid4(), "A", 1, "numeric" if setting != "b" else "categorical")
    codings = {factor.id: ("number", _scale(Scale.LOG).origin)} if setting != "b" else {}
    limits = {}
    if limit is not None or lower is not None:
        limits[response.id] = AnalysisPlanResponseLimit(
            response_id=response.id, lower=lower, upper=limit
        )
    runs = [
        _run(
            {response.id: float(value)},
            {factor.id: level},
            id=UUID(int=i + 1),
            block_label="1",
            replicate_kind="independent",
            design_role=role,
        )
        for i, (level, value, role) in enumerate(
            [(*item, "factorial") for item in readings]
            + [(confirm or setting, value, "validation") for value in confirmations]
        )
    ]
    result, predictors, _ = study_effects(
        _study([response], runs),
        [factor],
        {response.id: _scale(scale)},
        replace(
            EFFECTS_PLAN,
            response_limits=limits,
            factor_codings=codings,
            **{"model": "main_effects"} | plan,
        ),
    )
    (entry,) = result.responses
    read = named_prediction(
        entry,
        predictors[response.id],
        limits.get(response.id),
        {"A": factor.id},
        [f"{factor.id}:{setting}"],
        None,
    )
    return entry.fit, read


@pytest.mark.parametrize(
    "levels",
    [
        ("1", "2", "4"),
        ("0.1", "0.2", "0.4"),
        ("0.3333333333333333333", "0.6666666666666666667", "1.3333333333333333333"),
    ],
)
def test_the_grid_evaluates_the_settings_it_displays(levels):
    readings = (-1e16, 0, 2e16)
    rows = [((x,), [y]) for x, y in zip(levels, readings, strict=True) for _ in range(2)]
    fit = _fit(rows, numeric=("A",), model="full_quadratic")
    grid = fitted_grid(fit.predictor)
    assert grid is not None
    (axis,) = grid.axes
    shown = dict(zip(axis, grid.estimates, strict=True))
    assert [shown[float(level)] for level in levels] == list(readings)
    coding = fit.factor_coding["A"]
    for x, estimate in shown.items():
        if estimate is not None and x not in map(float, levels):
            code = coded_value(coding, Decimal(str(x)))
            assert estimate == fit.predictor.predict({"A": code})["estimate"]


@pytest.mark.parametrize(
    "levels, readings, expected",
    [
        (("1", "1.0000000000000001", "1.00000000000001"), (10, 20, 30), 10),
        (("0.99999999999999995", "1.00000000000000005", "1.00000000000000155"), (10, 20, 170), 15),
    ],
)
def test_grid_and_named_prediction_agree_when_two_levels_display_as_one(levels, readings, expected):
    rows = [(x, y) for x, y in zip(levels, readings, strict=True) for _ in range(2)]
    fit, read = _read(rows, setting="1.0", model="full_quadratic")
    grid = fit.fitted_grid
    assert read.prediction.estimate == expected
    assert grid.axes[0][0] == 1.0
    assert grid.estimates[0] == expected


def test_ambiguous_grid_endpoint_does_not_extend_the_fitted_range():
    levels = ("1.000000000000000001", "1.000000000000000002", "2", "3")
    rows = [(x, y) for x, y in zip(levels, (10, 10, 20, 30), strict=True) for _ in range(2)]
    fit, read = _read(rows, setting="1.0", model="full_quadratic")
    grid = fit.fitted_grid
    assert read.prediction.support.status == "outside_range"
    assert grid.axes[0][0] == 1.0
    assert grid.estimates[0] is None
    assert grid.estimates[12] == 20


def test_a_stationary_point_at_the_high_level_keeps_the_planned_endpoint():
    levels = ("-0.999999999999999999", "0", "0.999999999999999999")
    rows = [
        ((levels[x + 1], str(y)), [-((x - 1) ** 2) - y**2]) for x in (-1, 0, 1) for y in (-1, 0, 1)
    ]
    fit = _fit(rows, numeric=("A", "B"), model="full_quadratic")
    assert fit.canonical_analysis is not None
    [surface] = fit.canonical_analysis.surfaces
    assert surface.stationary_point is not None
    x, _ = surface.stationary_point
    assert x.in_range and x.natural == Decimal("0.999999999999999999")


def test_an_over_budget_fit_stops_before_recovering_a_small_residual(monkeypatch):
    def unexpected(*_):
        raise AssertionError("solved before the budget refusal")

    delta = 2.0**-480
    rows = [(("a",), [delta]), (("a",), [-delta]), (("b",), [1]), (("b",), [1])]
    monkeypatch.setattr(term_precision, "adjugate", unexpected)
    with pytest.raises(CellBudgetExceeded):
        _fit(rows, max_cells=2)
    with pytest.raises(AssertionError, match="budget refusal"):
        _fit(rows, max_cells=3)
