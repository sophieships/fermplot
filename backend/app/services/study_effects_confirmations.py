"""Compare held-out Effects runs with the fitted response's prediction."""

import math
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from statistics import mean
from typing import Literal
from uuid import UUID

from app.core.choice_records import choice_record
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.prepared_study import PreparedRun
from app.schemas.study_effects import EffectsFit, EffectsNumericCoding, ResponseEffects
from app.schemas.study_effects_candidates import EffectsPredictionSupport
from app.schemas.study_effects_confirmations import (
    EffectsConfirmation,
    EffectsConfirmationLimit,
    EffectsConfirmationPrediction,
    EffectsConfirmationRun,
)
from app.services.prepared_matrix_values import cell_inputs, current_value, response_cell
from app.services.study_effects_design import coded_value
from app.services.study_effects_predictions import TOLERANCE, EffectsPredictor

type Point = tuple[str | float, ...]


def confirmation_inputs(
    validation: Sequence[tuple[PreparedRun, tuple[str, ...]]], response_id: UUID
) -> list[dict[str, object]]:
    """Identify the validation setting, unit and cell evidence behind the comparisons."""
    return [
        {
            "run": run.id,
            "unit": run.unit.id,
            "block": run.unit.block_label,
            "replicate_kind": run.unit.replicate_kind,
            "replicate_group": run.unit.replicate_group,
            "levels": levels,
            "cell": cell_inputs(response_cell(run, response_id)),
        }
        for run, levels in sorted(validation, key=lambda item: item[0].id)
        if run.unit is not None
    ]


def _same_setting(left: Point, right: Point) -> bool:
    return all(
        abs(a - b) <= TOLERANCE if isinstance(a, float) and isinstance(b, float) else a == b
        for a, b in zip(left, right, strict=True)
    )


def _observed_limit(
    limit: AnalysisPlanResponseLimit, value: float | None
) -> EffectsConfirmationLimit:
    verdict: Literal["pass", "fail", "unknown"]
    if value is None:
        verdict = "unknown"
    elif (limit.lower is not None and value < limit.lower) or (
        limit.upper is not None and value > limit.upper
    ):
        verdict = "fail"
    else:
        verdict = "pass"
    return EffectsConfirmationLimit(lower=limit.lower, upper=limit.upper, verdict=verdict)


def _comparison(
    predictor: EffectsPredictor,
    response_id: UUID,
    limit: AnalysisPlanResponseLimit | None,
    natural: dict[str, str | Decimal],
    coded: dict[str, str | float],
    members: Sequence[PreparedRun],
    fitted_groups: bool,
) -> EffectsConfirmation:
    values: dict[tuple[str | None, str | UUID], list[float | None]] = defaultdict(list)
    runs = []
    blocks = set()
    for run in members:
        unit = run.unit
        assert unit is not None
        blocks.add(unit.block_label)
        group = unit.replicate_group if unit.replicate_kind == "grouped" else None
        value = current_value(response_cell(run, response_id))
        values[unit.block_label, group or unit.id].append(value)
        runs.append(
            EffectsConfirmationRun(
                run_id=run.id,
                run_name=run.name,
                value=value,
                limits=[_observed_limit(limit, value)] if limit is not None else [],
            )
        )
    block = next(iter(blocks)) if len(blocks) == 1 else None
    if block not in {label for label, _ in predictor.settings}:
        block = None
    current = ([value for value in row if value is not None] for row in values.values())
    units = [row for row in current if row]
    count = len(units)
    m = sum(map(len, units))
    observed = None
    if units:
        if not predictor.fit.log_scale:
            observed = mean(map(mean, units))
        elif all(value > 0 for row in units for value in row):
            observed = math.exp(mean(mean(map(math.log, row)) for row in units))
    prediction = interval = None
    if all(
        level in levels if isinstance(level, str) else math.isfinite(level)
        for level, levels in zip(coded.values(), predictor.design.levels, strict=True)
    ):
        try:
            result = predictor.predict(coded, block=block, runs=max(count, 1))
        except OverflowError:
            pass
        else:
            interval = result["prediction"] if count else None
            prediction = EffectsConfirmationPrediction(
                estimate=result["estimate"],
                support=EffectsPredictionSupport.model_validate(result["support"]),
                interval=interval,
            )
    return EffectsConfirmation(
        natural=natural,
        coded=coded,
        block=block,
        prediction=prediction,
        m=m,
        units=count,
        grouped_units=fitted_groups or any(len(row) > 1 for row in values.values()),
        mean=observed,
        inside=interval[0] <= observed <= interval[1]
        if interval is not None and observed is not None
        else None,
        runs=runs,
    )


def report_confirmations(
    response: ResponseEffects,
    predictor: EffectsPredictor,
    validation: Sequence[tuple[PreparedRun, tuple[str, ...]]],
    limit: AnalysisPlanResponseLimit | None,
) -> None:
    """Group held-out runs by setting and attach the comparisons to their fit."""
    fit = response.fit
    assert isinstance(fit, EffectsFit)
    design = predictor.design
    groups: dict[Point, tuple[dict[str, str | Decimal], list[PreparedRun]]] = {}
    for run, levels in sorted(validation, key=lambda item: item[0].id):
        natural: dict[str, str | Decimal] = {}
        coded: dict[str, str | float] = {}
        for factor, level in zip(design.factors, levels, strict=True):
            coding = design.coding[factor]
            if isinstance(coding, EffectsNumericCoding):
                natural[factor] = number = Decimal(level)
                coded[factor] = coded_value(coding, number)
            else:
                natural[factor] = coded[factor] = level
        point = tuple(coded.values())
        key = next((key for key in groups if _same_setting(key, point)), point)
        groups.setdefault(key, (natural, []))[1].append(run)
    fitted_groups = any(len(unit.run_ids) > 1 for unit in fit.units)
    fit.confirmations.extend(
        _comparison(
            predictor,
            response.response_id,
            limit,
            natural,
            dict(zip(design.factors, point, strict=True)),
            members,
            fitted_groups,
        )
        for point, (natural, members) in groups.items()
    )
    if not fit.candidates and any(
        group.prediction is not None and group.prediction.interval is not None
        for group in fit.confirmations
    ):
        response.choices.append(choice_record("effects_prediction_interval", 1 - fit.test_level))
