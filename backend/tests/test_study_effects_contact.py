"""Contact with a limit, a prediction or another level after rounding the fit once.

Each expected value comes from arithmetic on the readings or a planted surface.
"""

import math
from dataclasses import replace
from decimal import Decimal
from itertools import permutations, product
from uuid import UUID, uuid4

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.core.study_levels import FactorStratum
from app.kernel.refusals import Refusal
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.services.effects.fit import recorded, term_precision
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.design import (
    CellBudgetExceeded,
    EffectsDesign,
    StudyUnit,
    coded_value,
)
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.measurements import ReadingMeans, UnitMeans
from app.services.effects.fit.model import fit_effects_design
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.prediction_read import named_prediction
from app.services.effects.fit.predictions import (
    block_spread,
    fitted_grid,
    limit_verdict,
    predict_setting,
)
from app.services.effects.fit.recorded import RepresentedFit, reported_mean
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign
from app.services.effects.fit.split_plot import SplitPlot, SplitPlotOLS
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests.prepared_study_fixtures import EFFECTS_PLAN, _response, _run, _scale, _study
from tests.test_study_effects import WIDE_LIMIT

pytestmark = pytest.mark.reference

UNITS = ["0.000001", "0.001", "0.01", "0.1", "1", "10", "100", "1000", "1000000"]


def _fit(
    readings,
    *,
    scale=Scale.RAW,
    numeric=(),
    model="main_effects",
    blocks=None,
    plots=None,
    max_cells=None,
    model_factors=(),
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
    design = StudyEffectsDesign(
        units,
        names,
        model,
        numeric_factors=numeric,
        factor_strata=strata,
        model_factors=model_factors,
    )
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


def _verdicts(prediction, value):
    """Judge an upper and a lower limit one step below, on and one step above a value."""
    steps = [math.nextafter(value, -math.inf), value, math.nextafter(value, math.inf)]
    return (
        [limit_verdict(prediction, upper=limit)["verdict"] for limit in steps],
        [limit_verdict(prediction, lower=limit)["verdict"] for limit in steps],
    )


def _steps(a, b):
    """Count binary64 steps between two values of one sign."""
    return abs(int(np.int64(np.float64(a).view(np.int64)) - np.float64(b).view(np.int64)))


STRICT = (["fail", "fail", "pass"], ["pass", "fail", "fail"])


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("scale", list(Scale))
@pytest.mark.parametrize("high", ["10", "1.1", "7.3", "9.7"])
def test_a_limit_equal_to_repeated_readings_fails_in_every_unit(scale, unit, high):
    value = Decimal(high) * Decimal(unit)
    rows = [(("a",), [Decimal(5) * Decimal(unit)])] * 2 + [(("b",), [value])] * 2
    prediction = _fit(rows, scale=scale).predictor.predict({"A": "b"})

    reported = float(value)
    assert prediction["estimate"] == reported
    assert prediction["one_sided"] == prediction["prediction"] == (reported, reported)
    assert _verdicts(prediction, reported) == STRICT


@pytest.mark.parametrize("scale", list(Scale))
@pytest.mark.parametrize("levels", [("1", "2", "4"), ("0.1", "0.3", "0.8"), ("20", "30", "47")])
def test_an_exact_surface_reports_its_decimal_value(scale, levels):
    """The codes round thirds and other repeating fractions of the coded range."""
    step = Decimal(1) if levels[0] == "0.1" else Decimal(10)

    def surface(x: Decimal) -> Decimal:
        position = (x - Decimal(levels[0])) * 10
        if scale is Scale.RAW:
            return Decimal("99.1") - Decimal("0.3") * position
        return Decimal("2.3") * Decimal("1.1") ** int(position / step)

    fit = _fit(
        [((x,), [surface(Decimal(x))]) for x in levels for _ in range(2)],
        scale=scale,
        numeric=("A",),
    )
    assert fit.residual_sum_of_squares == 0
    coding = fit.factor_coding["A"]
    low, high = Decimal(levels[0]), Decimal(levels[-1])
    for i in range(int((high - low) / step * 10) + 1):
        x = low + i * step / 10
        reported = fit.predictor.predict({"A": coded_value(coding, x)})["estimate"]
        truth = float(surface(x))
        # Between tested levels a rounded code can move the mean by one step.
        assert reported == truth if x in map(Decimal, levels) else _steps(reported, truth) <= 1


def test_a_rounded_code_still_reports_its_levels_reading():
    fit = _fit([((x,), [str(3 * int(x))]) for x in "124" for _ in range(2)], numeric=("A",))
    code = fit.predictor.design.codes[0]["2"]
    assert code == -1 / 3
    prediction = fit.predictor.predict({"A": code})
    assert _verdicts(prediction, 6.0) == STRICT


def test_blocks_and_averaged_units_keep_their_exact_mean():
    rows = [
        (("a",), ["6.5", "7.5"]),
        (("a",), ["6", "8"]),
        (("b",), ["7.5", "8.5"]),
        (("b",), ["7", "9"]),
    ]
    shifted = [(level, [Decimal(value) + Decimal("0.25") for value in row]) for level, row in rows]
    fit = _fit(rows + shifted, blocks=["1"] * 4 + ["2"] * 4)
    assert fit.residual_sum_of_squares == 0
    assert fit.predictor.predict({"A": "b"}, block="2")["prediction"] == (8.25, 8.25)
    assert fit.predictor.evaluate({"A": "a"}).mean()["estimate"] == 7.125


def test_ordinary_scatter_keeps_the_represented_interval():
    rows = [((level,), [value]) for level, value in (("a", 0), ("a", 2), ("b", 2), ("b", 4))]
    predictor = _fit(rows).predictor
    assert predictor.exact is None
    low, high = predictor.predict({"A": "b"})["prediction"]
    assert (low, high) == pytest.approx((3 - 7.4524, 3 + 7.4524), abs=1e-4)
    assert limit_verdict(predictor.predict({"A": "b"}), upper=3)["verdict"] == "unknown"


def test_equal_blocks_report_no_spread():
    rows = [((level,), [value]) for _ in "12" for level, value in (("a", "0.1"), ("b", "0.7"))]
    fit = _fit(rows, blocks=["1", "1", "2", "2"])
    assert block_spread(fit.predictor.design, fit.predictor.fit) is None


TIED = {
    Scale.RAW: [("1.2", "1.4"), ("1.3", "1.3"), ("1", "1.1")],
    Scale.LOG: [("12.1", "14.4"), ("24.2", "7.2"), ("8", "9")],
}


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("scale", list(Scale))
@pytest.mark.parametrize("maximize", [True, False])
def test_the_first_of_two_levels_with_equal_means_is_best_in_every_unit(scale, unit, maximize):
    rows = TIED[scale]
    if not maximize:
        rows = [*rows[:2], ("40", "50")]
    fit = _fit(
        [
            ((level,), [Decimal(v) * Decimal(unit)])
            for level, row in zip("abc", rows, strict=True)
            for v in row
        ],
        scale=scale,
        objective=ResponseObjective.MAXIMIZE if maximize else ResponseObjective.MINIMIZE,
    )
    assert fit.residual_sum_of_squares > 0
    assert fit.best_levels == {"A": "a"}
    # The third level competes with both leaders equally and names the first.
    assert {effect.level: effect.reference for effect in fit.effects} == {
        "a": "b",
        "b": "a",
        "c": "a",
    }


@pytest.mark.parametrize("scale", list(Scale))
@pytest.mark.parametrize("leader", [0, 1])
def test_one_step_between_level_means_still_picks_the_better_level(scale, leader):
    means = [[1.25, 1.5], [1.25, 1.5], [1.0, 1.125]]
    means[leader][0] = math.nextafter(1.25, 2)
    fit = _fit(
        [((level,), [v]) for level, row in zip("abc", means, strict=True) for v in row],
        scale=scale,
        objective=ResponseObjective.MAXIMIZE,
    )
    assert fit.best_levels == {"A": "ab"[leader]}


def test_a_tied_runner_up_is_the_first_in_design_order():
    rows = [("a", "1.0", "1.1"), ("b", "1.2", "1.4"), ("c", "1.3", "1.3"), ("d", "2.0", "2.1")]
    for unit in UNITS:
        fit = _fit(
            [((level,), [Decimal(v) * Decimal(unit)]) for level, *row in rows for v in row],
            objective=ResponseObjective.MAXIMIZE,
            response_limit=WIDE_LIMIT,
        )
        lead = next(effect for effect in fit.effects if effect.best_vs_runner_up)
        assert (lead.level, lead.reference) == ("d", "b")


def test_a_half_step_lead_between_exact_margins_has_a_unique_best_level():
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
    (lead,) = (e for e in result.effects if e.factor == "A" and e.priority == "primary")
    assert (lead.level, lead.reference, lead.estimate, lead.best_call) == (
        "d",
        "c",
        -(2.0**-53),
        "best",
    )


def _read(
    readings,
    confirmations=(),
    scale=Scale.RAW,
    *,
    setting="b",
    limit=None,
    lower=None,
    confirm=None,
    blocks=("1",),
    **plan,
):
    """Read in-memory fitted and validation runs as the experiment page does.

    A tuple of values is one grouped unit. Every block repeats the fitted readings.
    """
    response = _response()
    factor = ActiveFactor(uuid4(), "A", 1, "numeric" if setting != "b" else "categorical")
    codings = {factor.id: ("number", _scale(Scale.LOG).origin)} if setting != "b" else {}
    limits = {}
    if limit is not None or lower is not None:
        limits[response.id] = AnalysisPlanResponseLimit(
            response_id=response.id, lower=lower, upper=limit
        )
    runs = []
    for unit, (level, values, role, block) in enumerate(
        [(*item, "factorial", block) for block in blocks for item in readings]
        + [(confirm or setting, value, "validation", "1") for value in confirmations]
    ):
        grouped = isinstance(values, tuple)
        for value in values if grouped else (values,):
            run = _run(
                {response.id: float(value)},
                {factor.id: level},
                id=UUID(int=len(runs) + 1),
                block_label=block,
                replicate_kind="grouped" if grouped else "independent",
                replicate_group=str(unit) if grouped else None,
                design_role=role,
            )
            runs.append(run)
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


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("scale", list(Scale))
def test_a_new_run_equal_to_an_exact_prediction_is_inside(scale, unit):
    low, high = Decimal(5) * Decimal(unit), Decimal("9.7") * Decimal(unit)
    readings = [("a", low)] * 2 + [("b", high)] * 2
    reported = float(high)
    fit, read = _read(readings, [reported], scale, limit=reported)
    (equal,) = fit.confirmations
    assert equal.mean == reported
    assert equal.prediction.interval == read.prediction.prediction == (reported, reported)
    assert equal.inside
    assert read.limit.verdict == "fail"
    for neighbor in (math.nextafter(reported, 0), math.nextafter(reported, math.inf)):
        (apart,) = _read(readings, [neighbor], scale)[0].confirmations
        assert apart.mean == neighbor
        assert not apart.inside


def test_new_runs_average_on_the_analysis_scale_before_contact():
    raw = [("a", "0.2")] * 2 + [("b", "0.3")] * 2
    (group,) = _read(raw, [0.1, 0.5])[0].confirmations
    assert (group.units, group.mean, group.inside) == (2, 0.3, True)
    log = [("a", "5")] * 2 + [("b", "10")] * 2
    (group,) = _read(log, [4, 25], Scale.LOG)[0].confirmations
    assert (group.units, group.mean, group.inside) == (2, 10, True)


@pytest.mark.parametrize(
    ("scale", "values", "expected", "estimate", "verdict"),
    [
        (Scale.RAW, {"1": "4.1", "2": "3.4", "4": "2"}, 2.7, 2.6999999999999997, "pass"),
        (Scale.LOG, {"1": "0.3", "2": "0.6", "4": "2.4"}, 1.2, 1.2, "fail"),
    ],
)
def test_a_new_run_at_an_untested_setting_uses_the_reported_interval(
    scale, values, expected, estimate, verdict
):
    """Setting 3 has coordinate 1/3 among levels 1, 2 and 4."""
    readings = [(level, value) for level, value in values.items() for _ in range(2)]
    fit, read = _read(readings, [expected], scale, setting="3", limit=expected)
    assert fit.residual_sum_of_squares == 0
    (group,) = fit.confirmations
    assert group.inside is (scale is Scale.LOG)
    assert read.prediction.estimate == estimate
    assert group.prediction.interval == read.prediction.prediction == (estimate, estimate)
    assert read.limit.verdict == verdict


@pytest.mark.parametrize("peak", ["5", "5.1", "4.35"])
@pytest.mark.parametrize("scale", list(Scale))
def test_a_candidate_touching_its_limit_fails_or_is_not_offered(scale, peak):
    edge = Decimal(peak) * Decimal("0.9")
    readings = [(x, y) for x, y in (("-1", edge), ("0", peak), ("1", edge)) for _ in range(2)]
    plan = {"setting": "0", "model": "full_quadratic", "limit": float(peak)}

    fit, read = _read(readings, scale=scale, **plan)
    (candidate,) = fit.candidates
    assert candidate.coded == pytest.approx({"A": 0}, abs=1e-9)
    assert candidate.prediction.prediction == read.prediction.prediction == (float(peak),) * 2
    assert candidate.limits[0].verdict == read.limit.verdict == "fail"

    constrained, _ = _read(readings, scale=scale, constrain_candidates=True, **plan)
    for candidate in constrained.candidates:
        assert candidate.limits[0].verdict == "pass"
        assert candidate.prediction.estimate < float(peak)


@pytest.mark.parametrize("constrain", [True, False])
def test_a_candidate_keeps_its_verdict_at_its_own_planned_setting(constrain):
    """The peak is the fitted level 1, whose code rounds -1/3."""
    readings = [(x, y) for x, y in (("0", -1), ("1", 0), ("3", -4)) for _ in range(2)]
    plan = {"model": "full_quadratic", "lower": -1e-34, "constrain_candidates": constrain}
    (candidate,) = _read(readings, setting="1", **plan)[0].candidates
    assert candidate.natural == {"A": 1}
    assert candidate.limits[0].verdict == "pass"

    _, read = _read(readings, setting=str(candidate.natural["A"]), **plan)
    assert read.prediction.coded == candidate.coded
    assert read.prediction.estimate == candidate.prediction.estimate == 0
    assert read.prediction.one_sided == candidate.prediction.one_sided
    assert read.limit.verdict == "pass"


def test_readings_that_cancel_keep_the_represented_mean():
    """The first reading is stored as 10^17 + 16, so the unit mean is 8 and not 10."""
    canceling = [1.0000000000000002e17, -1e17]
    rows = [(("a",), canceling), (("b",), [9])]
    fit = _fit([row for row in rows for _ in range(2)], objective=ResponseObjective.MAXIMIZE)
    assert fit.residual_sum_of_squares == 0
    assert fit.best_levels == {"A": "b"}
    assert [margin.estimate for margin in fit.margins] == [8, 9]
    assert [fit.predictor.predict({"A": level})["estimate"] for level in "ab"] == [8, 9]
    assert reported_mean([canceling], log_scale=False) == 8

    # Recorded decimals would tie these levels at 10.
    tied = [(("a",), [canceling[0]]), (("a",), [canceling[1]]), (("b",), [10]), (("b",), [10])]
    assert _fit(tied, objective=ResponseObjective.MAXIMIZE).best_levels == {"A": "b"}


@pytest.mark.parametrize("scale", list(Scale))
def test_every_reader_reports_the_same_mean(scale):
    values = {"-1": "4.1", "0": "3.4", "1": "2.7"} if scale is Scale.RAW else {"-1": "5", "1": "10"}
    rows = [((x,), [y]) for x, y in values.items() for _ in range(2)]
    fit = _fit(rows, scale=scale, numeric=("A",))
    means = list(map(float, values.values()))
    assert [margin.estimate for margin in fit.margins] == means
    assert [(margin.low, margin.high) for margin in fit.margins] == [(y, y) for y in means]
    assert [fit.predictor.predict({"A": float(x)})["estimate"] for x in values] == means
    grid = fitted_grid(fit.predictor)
    assert grid is not None
    assert (grid.estimates[0], grid.estimates[-1]) == (means[0], means[-1])

    categorical = _fit(rows, scale=scale)
    assert [cell.estimate for cell in categorical.cells] == means


def test_a_tested_setting_reports_the_mean_of_its_units():
    """The code of setting 6 rounds 0.6, where the solution is near 1e-16 instead of 0."""
    readings = [(x, y) for x, y in (("2", 8), ("4", 4), ("6", 0), ("7", -2)) for _ in range(2)]
    entry, read = _read(readings, [0], setting="6", limit=0, confirm="6")
    assert read.prediction.prediction == (0, 0)
    assert read.limit.verdict == "fail"
    assert entry.confirmations[0].inside
    assert _read(readings, setting="6", limit=None, lower=0)[1].limit.verdict == "fail"
    assert next(m.estimate for m in entry.margins if m.level == "6") == 0

    canceling = [((x,), [y]) for x, y in (("0", -1e16), ("1", 0), ("10", 9e16)) for _ in range(2)]
    fit = _fit(canceling, numeric=("A",))
    assert fit.margins[1].estimate == fit.predictor.predict({"A": "1"})["estimate"] == 0


@pytest.mark.parametrize("values", list(permutations((2.0**54, -(2.0**54), -3.0))))
def test_equal_block_weights_agree_in_the_grid_margins_and_prediction(values):
    rows, blocks = [], []
    for i, mean in enumerate(values):
        for level, change in product("012", (-1 / 64, 1 / 64)):
            rows.append(((level,), [mean + change]))
            blocks.append(str(i))
    fit = _fit(rows, blocks=blocks, numeric=("A",), model="full_quadratic")
    predictor = fit.predictor
    assert fit.residual_sd > 0
    assert [m.estimate for m in fit.margins if m.factor == "A"] == [-1, -1, -1]
    grid = fitted_grid(predictor)
    assert grid is not None and grid.estimates[12] == -1
    assert predictor.predict({"A": "1"})["estimate"] == -1
    assert predictor.predict({"A": "1"}, block=str(values.index(-3)))["estimate"] == -3


@pytest.mark.parametrize("step", [1, -1])
def test_canceling_quadratic_keeps_each_block_and_their_average_above_budget(monkeypatch, step):
    """At 1 the blocks average 3. Half of each block's readings are there, giving offsets ±1."""
    _budget(monkeypatch, solved=False)
    rows, blocks = [], []
    for block, last in (("a", 1), ("b", 3), ("c", 5)):
        for x, y in (("-1", 2**200), ("0.2", 2**200), ("1", last - 1 / 16), ("1", last + 1 / 16)):
            rows.append(((x,), [y]))
            blocks.append(block)
    predictor = _fit(
        rows[::step], blocks=blocks[::step], numeric=("A",), model="full_quadratic"
    ).predictor
    grid = fitted_grid(predictor)
    assert grid is not None and grid.estimates[-1] == pytest.approx(3)
    mean = predictor.evaluate({"A": "1"}).mean()
    assert mean["estimate"] == pytest.approx(3)
    assert mean["confidence"] == pytest.approx((1.96648274637413, 4.03351725362587))
    for block, expected in (("a", 2), ("b", 3), ("c", 4)):
        prediction = predictor.predict({"A": "1"}, block=block)
        assert prediction["estimate"] == pytest.approx(expected)
        point = check_equipment_setting(
            predictor, [], {"A": "1"}, half_widths={"A": "0"}, execution_block=block
        )["center"]
        assert point["status"] == "pass"
        assert point["estimate"] == prediction["estimate"]


def test_a_tiny_untested_prediction_survives_restoring_a_large_origin(monkeypatch):
    """At 0.5 the weights −1/8, 3/4 and 3/8 cancel the origin and leave 3 steps."""
    _budget(monkeypatch, solved=False)
    origin, step = 2**110, 2.0**-60
    rows = [
        (("-1",), [9 * origin]),
        (("0",), [2 * origin, (8 + 1 / 8) * step]),
        (("0",), [2 * origin, (8 - 1 / 8) * step]),
        (("1",), [origin]),
    ]
    predictor = _fit(rows, numeric=("A",), model="full_quadratic").predictor
    prediction = predictor.predict({"A": 0.5}, runs=4)
    assert prediction["estimate"] == 3 * step
    assert prediction["prediction"] == pytest.approx(
        (2.06879089152974 * step, 3.93120910847026 * step), abs=0, rel=1e-12
    )
    grid = fitted_grid(predictor)
    assert grid is not None and grid.estimates[18] == 3 * step
    limit = AnalysisPlanResponseLimit(response_id=uuid4(), lower=step)
    checked = check_equipment_setting(
        predictor, [ResponseConstraint(predictor, limit)], {"A": "0.5"}, half_widths={"A": "0"}
    )
    assert checked["center"]["status"] == "pass"
    assert checked["center"]["estimate"] == 3 * step


def test_an_incomplete_crossing_reports_its_fitted_margin():
    """The averaged row of ``lo`` is its tested midpoint, but setting 1 was not tested there."""
    rows = [
        (("lo", "-1"), [-1e16]),
        (("lo", "0"), [1]),
        (("hi", "-1"), [-1e16 + 100]),
        (("hi", "0"), [100]),
        (("hi", "1"), [1e16 + 100]),
    ]
    fit = _fit(rows, numeric=("B",), objective=ResponseObjective.MINIMIZE)
    assert fit.residual_sum_of_squares == 0
    means = {margin.level: margin.estimate for margin in fit.margins if margin.factor == "A"}
    assert means == {"hi": 100, "lo": 0.6}
    assert {cell.levels: cell.estimate for cell in fit.cells} == {("hi",): 100, ("lo",): 0.6}
    assert fit.best_levels["A"] == "lo"
    (effect,) = [effect for effect in fit.effects if effect.factor == "A"]
    assert (effect.level, effect.reference, effect.estimate) == ("lo", "hi", -99.4)
    # The tested setting itself still reports its reading.
    assert fit.predictor.predict({"A": "lo", "B": "0"})["estimate"] == 1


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


ADJACENT = ("0", "0.9999999999999999", "1")


@pytest.mark.parametrize("sign", [1, -1])
def test_levels_that_read_the_same_share_the_best_call(sign):
    """The fitted slope separates the last two codes, but both levels were read as 2."""
    rows = [((x,), [sign * y]) for x, y in zip(ADJACENT, (1, 2, 2), strict=True) for _ in "12"]
    objective = ResponseObjective.MAXIMIZE if sign > 0 else ResponseObjective.MINIMIZE
    fit = _fit(rows, numeric=("A",), objective=objective)
    assert fit.residual_sum_of_squares == 0
    assert fit.best_levels == {"A": ADJACENT[1]}
    calls = {effect.level: (effect.best_call, effect.estimate) for effect in fit.effects}
    assert calls == {
        ADJACENT[0]: ("not_best", -sign),
        ADJACENT[1]: ("could_be_best", 0),
        ADJACENT[2]: ("could_be_best", 0),
    }
    for plan in ({"response_limit": WIDE_LIMIT}, {"controls": {"A": ADJACENT[1]}}):
        effects = _fit(rows, numeric=("A",), objective=objective, **plan).effects
        tied = [e.resolved for e in effects if {e.level, e.reference} == set(ADJACENT[1:])]
        assert tied == [False]


@pytest.mark.parametrize("numeric", [(), ("A",)])
@pytest.mark.parametrize("leader", [1, 2])
def test_one_step_between_exact_means_is_not_a_tie(leader, numeric):
    values = [1.0, 2.0, 2.0]
    values[leader] = math.nextafter(2.0, 3)
    levels = ("0", "0.5", "1")
    fit = _fit(
        [((x,), [y]) for x, y in zip(levels, values, strict=True) for _ in "12"],
        numeric=numeric,
        model="full_quadratic" if numeric else "main_effects",
        objective=ResponseObjective.MAXIMIZE,
    )
    assert fit.residual_sum_of_squares == 0
    assert fit.best_levels == {"A": levels[leader]}
    calls = {effect.level: effect.best_call for effect in fit.effects}
    assert calls == {x: "best" if x == levels[leader] else "not_best" for x in levels}
    lead = next(effect for effect in fit.effects if effect.level == levels[leader])
    assert (lead.reference, lead.estimate) == (levels[3 - leader], values[leader] - 2)


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("xs", ["0137", "0259", "1348"])
def test_equal_levels_of_an_incomplete_crossing_tie_in_every_unit(xs, unit):
    """No level of A meets every setting of B, so rounded codes enter each margin."""
    shift = {"a": Decimal("0.7"), "b": Decimal("0.7"), "c": Decimal("-0.4")}
    skipped = {("a", xs[3]), ("b", xs[0]), ("c", xs[1])}
    rows = [
        ((a, x), [Decimal(unit) * (Decimal("4.1") - Decimal("1.7") * int(x) + shift[a])])
        for a, x in product("abc", xs)
        if (a, x) not in skipped
        for _ in "12"
    ]
    fit = _fit(rows, numeric=("B",), objective=ResponseObjective.MAXIMIZE)
    assert fit.residual_sum_of_squares == 0
    assert fit.best_levels["A"] == "a"
    calls = {effect.level: effect.best_call for effect in fit.effects if effect.factor == "A"}
    assert calls == {"a": "could_be_best", "b": "could_be_best", "c": "not_best"}


def _split_rows(whole=0.0, sub=0.0):
    """Two whole plots per level of A deviate by ``whole`` and their halves by ``sub``."""
    cells = list(product((("a", 5), ("b", 10)), (1, -1), (("x", 1), ("y", -1))))
    return (
        [((a, b), [y + whole * plot + sub * plot * half]) for (a, y), plot, (b, half) in cells],
        [f"{a}{plot}" for (a, _), plot, _ in cells],
    )


@pytest.mark.parametrize("scale", list(Scale))
def test_a_split_plot_without_error_reports_its_readings(scale):
    rows, plots = _split_rows()
    fit = _fit(rows, scale=scale, plots=plots, model="two_factor_interactions")
    assert fit.residual_sum_of_squares == fit.whole_plot_error.sum_of_squares == 0
    reading = {"a": 5, "b": 10}
    for cell in fit.cells:
        assert cell.low == cell.estimate == cell.high == reading[cell.levels[0]]
    for margin in fit.margins:
        assert margin.low == margin.estimate == margin.high
        assert margin.estimate == reading.get(margin.level, margin.estimate)


@pytest.mark.parametrize(("whole", "sub"), [(0.5, 0), (0, 0.5)])
def test_a_split_plot_keeps_the_error_of_its_noisy_stratum(whole, sub):
    rows, plots = _split_rows(whole, sub)
    fit = _fit(rows, plots=plots, model="two_factor_interactions")
    assert (fit.residual_sum_of_squares > 0, fit.whole_plot_error.sum_of_squares > 0) == (
        sub > 0,
        whole > 0,
    )
    assert all(cell.low < cell.estimate < cell.high for cell in fit.cells)
    noisy = {"A": whole > 0, "B": sub > 0}
    for effect in fit.effects:
        assert (effect.low < effect.estimate < effect.high) == noisy[effect.factor]


def test_the_prediction_helper_uses_the_exact_fit():
    rows = [((level,), [y]) for level, y in (("a", 5), ("b", 10)) for _ in "12"]
    predictor = _fit(rows, scale=Scale.LOG).predictor
    helper = predict_setting(predictor.design, predictor.fit, predictor.settings, {"A": "b"})
    assert helper == predictor.predict({"A": "b"})
    assert helper["estimate"] == 10

    rows, plots = _split_rows()
    units = [
        StudyUnit(str(i), None, dict(zip("AB", levels, strict=True)), values, True, False, plot)
        for i, ((levels, values), plot) in enumerate(zip(rows, plots, strict=True))
    ]
    strata: dict[str, FactorStratum] = {"A": "whole_plot", "B": "sub_plot"}
    selection = StudyEffectsDesign(units, "AB", "two_factor_interactions", factor_strata=strata)
    assert isinstance(selection.matrix, np.ndarray)
    assert isinstance(selection.split_plot, SplitPlot)
    means = UnitMeans([values for _, values in rows], log_scale=True)
    fit = SplitPlotOLS(
        selection.matrix,
        means.centered,
        selection.split_plot,
        origin=means.origin,
        log_scale=True,
        test_level=0.05,
        means=means,
    )
    helper = predict_setting(selection.design, fit, selection.planned, {"A": "b", "B": "x"})
    assert helper["estimate"] == 10
    assert helper["confidence"] == (10, 10)


@pytest.mark.parametrize("offset", ["0", "4.1"])
@pytest.mark.parametrize("unit", UNITS)
def test_equal_readings_tie_at_rounded_codes(unit, offset):
    """The planted surface x(6 - x) has equal ends, and its codes include -2/3."""
    rows = [
        ((str(x),), [Decimal(unit) * (Decimal(x * (6 - x)) + Decimal(offset))])
        for x in (0, 1, 3, 6)
        for _ in range(2)
    ]
    plan = {"numeric": ("A",), "model": "full_quadratic"}
    fit = _fit(rows, objective=ResponseObjective.MINIMIZE, **plan)
    assert fit.best_levels == {"A": "0"}
    assert fit.margins[0].estimate == fit.margins[-1].estimate == float(rows[0][1][0])


@pytest.mark.parametrize("setting", ["10000", "10000000"])
def test_a_log_prediction_beyond_binary64_is_refused(setting):
    readings = [(x, y) for x, y in (("0", 1), ("1", 2)) for _ in range(2)]
    with pytest.raises(Refusal, match="exceeds the numeric range"):
        _read(readings, scale=Scale.LOG, setting=setting)
    entry, _ = _read(readings, [3], Scale.LOG, setting="1", confirm=setting)
    (group,) = entry.confirmations
    assert (group.reason, group.prediction) == ("prediction_out_of_bounds", None)


@pytest.mark.parametrize(
    ("low", "multiplier", "estimate"),
    [(1e-300, 1, None), (1e-300, 1.1, None), (2e-299, 1.1, 5e-324)],
)
def test_log_underflow_keeps_available_grid_and_confirmation_estimates(low, multiplier, estimate):
    readings = [
        (x, value * factor)
        for factor in (1, multiplier)
        for x, value in (("-1", low), ("0", low), ("1", 1e-100))
    ]
    with pytest.raises(Refusal) as refused:
        _read(readings, scale=Scale.LOG, setting="-0.5", lower=0, model="full_quadratic")
    assert isinstance(refused.value.detail, dict)
    assert refused.value.detail["code"] == "prediction_out_of_bounds"

    fit, safe = _read(
        readings, [low], Scale.LOG, setting="0", confirm="-0.5", lower=0, model="full_quadratic"
    )
    assert safe.limit.verdict == "pass"
    assert fit.fitted_grid.estimates[6] == estimate
    [group] = fit.confirmations
    assert (group.reason, group.mean, group.inside) == ("prediction_out_of_bounds", low, None)
    if estimate is None:
        assert group.prediction is None
    else:
        assert (group.prediction.estimate, group.prediction.interval) == (5e-324, None)


@pytest.mark.parametrize(
    ("scale", "value", "verdict"), [(Scale.RAW, 0, "fail"), (Scale.LOG, 5e-324, "pass")]
)
def test_zero_and_the_smallest_positive_prediction_keep_their_limit_verdict(scale, value, verdict):
    readings = [("-1", value), ("0", value), ("1", value)] * 2
    fit, read = _read(readings, scale=scale, setting="-0.5", lower=0, model="full_quadratic")
    assert fit.fitted_grid.estimates[6] == read.prediction.estimate == value
    assert read.limit.bounds == (value, value)
    assert read.limit.verdict == verdict


def test_the_solution_satisfies_the_normal_equations_of_the_fitted_rows():
    levels = [level for level in ("0", "1", "1.8", "3") for _ in range(2)]
    design = EffectsDesign([(None, (x,)) for x in levels], ("A",), ("A",), quadratic=True)
    assert list(design.codes[0].values()) == [-1, -1 / 3, 0.2, 1]
    means = ReadingMeans([[0.1 * i, 0.7] for i in range(8)], log_scale=False)
    exact = RepresentedFit(np.array([design.row({0: x}) for x in levels]), means)
    rows = [design.exact_row({0: x}) for x in levels]
    for kind, y in enumerate((means.represented, means.resolved)):
        fitted = [exact.marginal(design, {0: x}) for x in levels]
        residuals = [v - pair[kind] for v, pair in zip(y, fitted, strict=True) if pair is not None]
        assert any(residuals)
        for column in zip(*rows, strict=True):
            assert sum(r * v for r, v in zip(residuals, column, strict=True)) == 0


def test_an_enclosure_contains_the_mean_of_a_tested_setting():
    readings = {"2": 8, "4": 4, "6": 0, "7": -2}
    fit = _fit([((x,), [y]) for x, y in readings.items() for _ in range(2)], numeric=("A",))
    design, exact = fit.predictor.design, fit.predictor.exact
    assert exact is not None
    for level, y in readings.items():
        assert exact.reported_marginal(design, {0: level}) == y
        row = design.row({0: level})
        low, high = exact.enclosure(np.column_stack([row, row]))
        assert low <= y <= high
        assert high - low < 1e-14


@pytest.mark.parametrize("values", [("1.2", "1.4"), ("1.2", "1.2")])
@pytest.mark.parametrize(("factors", "budget"), [(1, 4 + 6), (2, 16 + 6 + 6)])
def test_tied_levels_are_not_solved_beyond_the_comparison_budget(
    monkeypatch, values, factors, budget
):
    def unexpected(*_, **__):
        raise AssertionError("evaluated before the budget refusal")

    # Identical replicates need no solution, but every tied level needs its exact mean.
    monkeypatch.setattr(RepresentedFit, "marginal", unexpected)
    rows = [(levels, [v]) for levels in product("abcd", repeat=factors) for v in values]
    plan = {"objective": ResponseObjective.MAXIMIZE, "response_limit": WIDE_LIMIT}
    with pytest.raises(CellBudgetExceeded):
        _fit(rows, max_cells=budget - 1, **plan)
    with pytest.raises(AssertionError, match="budget refusal"):
        _fit(rows, max_cells=budget, **plan)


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


def test_long_numeric_levels_keep_their_means():
    first = "0.2" + "0" * 4300 + "1"
    rows = [((x,), [value]) for x, value in [(first, 1), ("0.9", 2)] for _ in range(2)]
    fit = _fit(rows, numeric=("A",))
    assert [mean.estimate for mean in fit.margins] == [1, 2]


def test_cells_share_their_averages_over_the_other_factors(monkeypatch):
    levels = [[(k * i + k) % 23 for i in range(23)] for k in (1, 2, 5, 7)]
    rows = [(tuple(map(str, point)), [sum(point)]) for point in zip(*levels, strict=True)]
    evaluated = []
    term_values = EffectsDesign._term_values

    def record(design, term, fixed):
        evaluated.append(term)
        return term_values(design, term, fixed)

    monkeypatch.setattr(EffectsDesign, "_term_values", record)
    fit = _fit(rows, numeric=tuple("ABCD"), model="two_factor_interactions")
    assert fit.residual_sum_of_squares == 0
    cells = sum(map(len, fit.interaction_means.values()))
    assert cells == 6 * 23**2
    # Averaging each cell separately evaluates one term at all 529 pairs of the other levels.
    assert len(evaluated) < 10 * cells


def test_a_model_too_large_to_solve_keeps_the_binary64_fit(monkeypatch):
    monkeypatch.setattr(recorded, "_GRAM_BITS", 0)
    rows = [((level,), [v]) for level, v in (("a", "5"), ("b", "10")) for _ in range(2)]
    fit = _fit(rows, objective=ResponseObjective.MAXIMIZE)
    assert fit.predictor.exact is None
    assert fit.best_levels == {"A": "b"}
    assert fit.predictor.predict({"A": "b"})["prediction"] == (10, 10)


def test_a_tested_zero_fails_its_limit_in_a_model_too_large_to_solve():
    """Coordinate 0.2 and 38 columns exceed the Gram limit, but every cell was read once."""
    readings = {
        (str(a), b): {1: 1.0, 2: 0.0}.get(a, 2.0)
        for a, b in product(range(19), ("-1", "0.2", "1"))
        if (a, b) != (18, "0.2")
    }
    response = _response()
    a, b = ActiveFactor(uuid4(), "A", 1, "categorical"), ActiveFactor(uuid4(), "B", 2, "numeric")
    result, predictors, _ = study_effects(
        _study(
            [response],
            [
                _run({response.id: y}, {a.id: levels[0], b.id: levels[1]}, id=UUID(int=i + 1))
                for i, (levels, y) in enumerate(readings.items())
            ],
        ),
        [a, b],
        {response.id: _scale(Scale.RAW)},
        replace(
            EFFECTS_PLAN,
            model="two_factor_interactions",
            factor_codings={b.id: ("number", _scale(Scale.LOG).origin)},
        ),
    )
    (entry,), predictor = result.responses, predictors[response.id]
    assert predictor.fit.zero_variance
    assert predictor.exact is None

    def read(level, setting, lower):
        limit = AnalysisPlanResponseLimit(response_id=response.id, lower=lower)
        named = [f"{a.id}:{level}", f"{b.id}:{setting}"]
        return named_prediction(entry, predictor, limit, {"A": a.id, "B": b.id}, named, None)

    zero = read("2", "1", 0)
    assert zero.prediction.estimate == 0
    assert zero.prediction.prediction == zero.prediction.one_sided == (0, 0)
    assert zero.limit.verdict == "fail"
    assert read("2", "1", math.nextafter(0, -1)).limit.verdict == "pass"

    codes = predictor.design.codes[1]
    for (level, setting), y in readings.items():
        assert _verdicts(predictor.predict({"A": level, "B": codes[setting]}), y) == STRICT
    absent = read("18", "0.2", 0).prediction
    assert absent.support.status == "untested"
    assert absent.estimate == pytest.approx(2, rel=1e-12)


def _budget(monkeypatch, solved):
    if not solved:
        monkeypatch.setattr(recorded, "_GRAM_BITS", 0)


@pytest.mark.parametrize("solved", [True, False])
@pytest.mark.parametrize("blocks", [None, ["1"] * 3 + ["2"] * 3])
@pytest.mark.parametrize("last", ["3", "10"])
def test_every_reader_keeps_a_tested_mean_without_a_solution(monkeypatch, solved, blocks, last):
    """The codes of level 1 round -1/3 and -4/5, where the large readings cancel."""
    _budget(monkeypatch, solved)
    values = {"0": -1e16, "1": 0.0, last: (int(last) - 1) * 1e16}
    fit = _fit([((x,), [y]) for x, y in values.items()] * 2, blocks=blocks, numeric=("A",))
    predictor = fit.predictor
    assert (predictor.exact is None) != solved
    block = blocks and "1"
    codes = predictor.design.codes[predictor.design.offset]
    for level, y in values.items():
        assert predictor.predict({"A": codes[level]}, block=block)["prediction"] == (y, y)
        assert predictor.evaluate({"A": codes[level]}).mean()["confidence"] == (y, y)
    grid = fitted_grid(predictor)
    assert grid is not None
    shown = dict(zip(grid.axes[0], grid.estimates, strict=True))
    assert {x: shown[x] for x in map(float, values) if x in shown} == {
        float(x): y for x, y in values.items() if float(x) in shown
    }
    for lower, status in ((0, "violation"), (math.nextafter(0, -1), "pass")):
        limit = AnalysisPlanResponseLimit(response_id=uuid4(), lower=lower)
        center = check_equipment_setting(
            predictor,
            [ResponseConstraint(predictor, limit)],
            {"A": "1"},
            half_widths={"A": "0"},
            execution_block=block,
        )["center"]
        assert center["status"] == status


def test_a_code_beside_a_tested_one_keeps_the_binary64_fit(monkeypatch):
    _budget(monkeypatch, solved=False)
    rows = [((x,), [y]) for x, y in (("0", -1e16), ("1", 0), ("3", 2e16)) for _ in "12"]
    predictor = _fit(rows, numeric=("A",)).predictor
    code = predictor.design.codes[0]["1"]
    assert predictor.predict({"A": code})["estimate"] == 0
    for beside in (math.nextafter(code, -1), math.nextafter(code, 1)):
        evaluated = predictor.evaluate({"A": beside})
        assert evaluated.reported == evaluated.estimate != 0


@pytest.mark.parametrize("solved", [True, False])
def test_a_block_average_needs_the_setting_in_every_block(monkeypatch, solved):
    """Block 2 reads 4 more than block 1 but omits level 2, where block 1 reads 0."""
    _budget(monkeypatch, solved)
    first = {"1": 10, "2": 0, "4": -20}
    rows = [((x,), [y]) for x, y in first.items()]
    rows += [((x,), [y + 4]) for x, y in first.items() if x != "2"]
    predictor = _fit(rows, blocks=list("11122"), numeric=("A",)).predictor
    setting = {"A": predictor.design.codes[1]["2"]}
    assert predictor.predict(setting, block="1")["estimate"] == 0
    assert predictor.predict(setting, block="2")["estimate"] == pytest.approx(4, rel=1e-12)
    assert predictor.evaluate(setting).reported == pytest.approx(2, rel=1e-12)


@pytest.mark.parametrize("solved", [True, False])
def test_a_tolerance_box_includes_the_tested_mean_inside_it(monkeypatch, solved):
    """Beside readings of 2⁵¹ the fit ignores a bump of 0.5, but setting 0 still reports it."""
    _budget(monkeypatch, solved)
    surface = (("-1", -4), ("0", 0.5), ("1", 4))
    rows = [((x,), [base + y]) for base in (0, 2.0**51, -(2.0**51)) for x, y in surface]
    fit = _fit(rows, blocks=[block for block in "123" for _ in surface], numeric=("A",))
    assert fit.residual_sum_of_squares == 0
    predictor = fit.predictor

    def check(center):
        limit = AnalysisPlanResponseLimit(response_id=uuid4(), upper=0.45)
        return check_equipment_setting(
            predictor,
            [ResponseConstraint(predictor, limit)],
            {"A": center},
            half_widths={"A": "0.04"},
            execution_block="1",
        )["tolerance"]

    assert check("-0.06")["status"] == "pass"
    around = check("-0.03")
    assert around["status"] == "violation"
    assert around["counterexample"]["natural"] == {"A": "0"}


def test_a_mean_rounds_once():
    values = [i / 100 for i in range(1, 1000)]
    assert all(reported_mean([[y]], log_scale=True) == y for y in values)
    assert reported_mean([[0.1, 0.2]], log_scale=False) == 0.15000000000000002


def test_an_exact_log_prediction_beyond_binary64_overflows_like_the_fit():
    rows = [((x,), [y]) for x, y in (("1", 1e-100), ("2", 1e100)) for _ in range(2)]
    predictor = _fit(rows, scale=Scale.LOG, numeric=("A",)).predictor
    assert predictor.predict({"A": 1.0})["estimate"] == 1e100
    with pytest.raises(OverflowError):
        predictor.predict({"A": 9.0})


def _curve(peak="5"):
    rows = [
        ((str(x),), [Decimal(peak) - Decimal(x) ** 2 * Decimal("0.7")])
        for x in (-1, 0, 1)
        for _ in range(2)
    ]
    return _fit(rows, numeric=("A",), model="full_quadratic")


@pytest.mark.parametrize("peak", ["5", "5.1", "4.35"])
def test_equipment_and_named_predictions_agree_on_contact(peak):
    predictor = _curve(peak).predictor
    value = float(peak)

    def check(upper, setting, width):
        limit = AnalysisPlanResponseLimit(response_id=uuid4(), upper=upper)
        return check_equipment_setting(
            predictor,
            [ResponseConstraint(predictor, limit)],
            {"A": setting},
            half_widths={"A": width},
        )

    touching = check(value, "0", "0")["center"]
    assert (touching["status"], touching["reason"]) == ("violation", "limit_not_passed")
    above = math.nextafter(value, math.inf)
    assert check(above, "0", "0")["center"]["estimate"] == value
    assert check(above, "0", "0.3")["tolerance"]["status"] == "pass"
    wide = check(value, "0.3", "0.3")
    assert wide["center"]["status"] == "pass"
    assert wide["tolerance"]["counterexample"]["natural"] == {"A": "0"}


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
