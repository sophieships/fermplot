"""Compare held-out Effects runs with the fitted response's prediction."""

import math
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import mean
from typing import Literal
from uuid import UUID

import numpy as np

from app.core.choice_records import choice_record
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects import EffectsFit, EffectsNumericCoding, ResponseEffects
from app.schemas.study_effects_candidates import EffectsPredictionSupport
from app.schemas.study_effects_confirmations import (
    ConfirmationReason,
    EffectsConfirmation,
    EffectsConfirmationLimit,
    EffectsConfirmationPrediction,
    EffectsConfirmationRun,
)
from app.services.effects.fit import TOLERANCE, EffectsPredictor, coded_value, unit_size_range
from app.services.effects.retained.prepared_design import (
    EffectsRunSetting,
    PreparedEffectsDesign,
    UnitShape,
)
from app.services.prepared_matrix_values import (
    cell_inputs,
    current_censoring,
    current_value,
    response_cell,
)

type Point = tuple[str | float, ...]


@dataclass(frozen=True, slots=True)
class _ValidationPoint:
    member: EffectsRunSetting
    natural: dict[str, str | Decimal]
    coded: dict[str, str | float]
    coordinates: Point
    unit_ids: tuple[UUID | None, ...]


def confirmation_inputs(validation: Sequence[EffectsRunSetting]) -> list[dict[str, object]]:
    """Identify every validation run's setting and unit, which group and check the comparisons."""
    return [
        {
            "run": item.run.id,
            "unit": item.unit.id,
            "block": item.unit.block_label,
            "whole_plot_label": item.unit.whole_plot_label,
            "replicate_kind": item.unit.replicate_kind,
            "replicate_group": item.replicate_group,
            "conditions": (
                tuple((label, identity.unit_id) for label, identity in item.conditions)
                if item.conditions is not None
                else None
            ),
        }
        for item in sorted(validation, key=lambda item: item.run.id)
    ]


def confirmed_runs(response: ResponseEffects) -> set[UUID]:
    """Return the validation runs whose results the response reports."""
    if not isinstance(response.fit, EffectsFit):
        return set()
    return {run.run_id for group in response.fit.confirmations for run in group.runs}


def confirmation_results(
    response: ResponseEffects, validation: Sequence[EffectsRunSetting]
) -> dict[str, object]:
    """Identify the results the response's comparisons report, by run."""
    reported = confirmed_runs(response)
    return {
        str(item.run.id): cell_inputs(response_cell(item.run, response.response_id))
        for item in validation
        if item.run.id in reported
    }


def _same_setting(left: Point, right: Point) -> bool:
    return all(
        abs(a - b) <= TOLERANCE if isinstance(a, float) and isinstance(b, float) else a == b
        for a, b in zip(left, right, strict=True)
    )


def _groups(
    prepared: PreparedEffectsDesign, predictor: EffectsPredictor
) -> list[list[_ValidationPoint]]:
    design = predictor.design
    points = []
    for member in prepared.validation:
        if member.conditions is None:
            continue
        natural: dict[str, str | Decimal] = {}
        coded: dict[str, str | float] = {}
        coordinates = []
        for factor, (level, identity) in zip(design.factors, member.conditions, strict=True):
            coding = design.coding[factor]
            numeric = isinstance(coding, EffectsNumericCoding)
            natural[factor] = Decimal(level) if numeric else level
            coordinate: str | float = level
            if identity.unit_id == prepared.factor_unit_ids[factor]:
                coordinate = coded_value(coding, Decimal(level)) if numeric else level
                coded[factor] = coordinate
            coordinates.append(coordinate)
        units = tuple(identity.unit_id for _, identity in member.conditions)
        points.append(_ValidationPoint(member, natural, coded, tuple(coordinates), units))

    # Tolerance is not transitive. Use the lowest planned point as the representative
    # and keep every pair within tolerance, even on a chain of nearby settings.
    points.sort(key=lambda p: (tuple(p.natural.values()), p.member.run.id))
    buckets: dict[tuple[str | None, tuple[UUID | None, ...]], list[list[_ValidationPoint]]] = (
        defaultdict(list)
    )
    for point in points:
        groups = buckets[point.member.unit.block_label, point.unit_ids]
        for group in groups:
            if all(_same_setting(point.coordinates, other.coordinates) for other in group):
                group.append(point)
                break
        else:
            groups.append([point])
    return [group for groups in buckets.values() for group in groups]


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


def _replicate_reason(
    members: Sequence[EffectsRunSetting], conflicts: Collection[str]
) -> ConfirmationReason | None:
    if any(member.replicate_group in conflicts for member in members):
        return "replicate_group_inconsistent"
    if any(not member.replicates_declared for member in members):
        return "undeclared_replicates"
    return None


def _prediction(
    predictor: EffectsPredictor,
    points: Sequence[_ValidationPoint],
    block: str | None,
    count: int | None,
    reason: ConfirmationReason | None,
) -> tuple[EffectsConfirmationPrediction | None, ConfirmationReason | None]:
    coded = points[0].coded
    if coded.keys() != set(predictor.design.factors):
        return None, reason or "factor_units_differ"
    if any(
        isinstance(level, str) and level not in levels
        for level, levels in zip(coded.values(), predictor.design.levels, strict=True)
    ):
        return None, reason or "level_not_designed"
    try:
        with np.errstate(over="raise", invalid="raise"):
            evaluated = predictor.evaluate(coded, block=block)
            estimate = predictor.fit.back(evaluated.estimate)
    except (FloatingPointError, OverflowError):
        return None, reason or "prediction_out_of_bounds"
    if not math.isfinite(estimate):
        return None, reason or "prediction_out_of_bounds"
    predictor.check_physical_range(evaluated.support, [point.natural for point in points])
    interval = None
    if count is not None and count > 0 and reason is None:
        try:
            bounds = evaluated.prediction_bounds(count)
        except OverflowError:
            reason = "prediction_out_of_bounds"
        else:
            if all(map(math.isfinite, bounds)):
                interval = bounds
            else:
                reason = "prediction_out_of_bounds"
    return (
        EffectsConfirmationPrediction(
            estimate=estimate,
            support=EffectsPredictionSupport.model_validate(evaluated.support),
            interval=interval,
        ),
        reason,
    )


def _comparison(
    predictor: EffectsPredictor,
    response_id: UUID,
    limit: AnalysisPlanResponseLimit | None,
    points: Sequence[_ValidationPoint],
    fitted_groups: bool,
    conflicts: Collection[str],
) -> EffectsConfirmation:
    members = [point.member for point in points]
    reason = _replicate_reason(members, conflicts)
    values: dict[str | UUID, list[float | None]] = defaultdict(list)
    censored: set[str | UUID] = set()
    runs = []
    block = members[0].unit.block_label
    for member in members:
        run = member.run
        group = member.replicate_group
        unit = group if group is not None else member.unit.id
        cell = response_cell(run, response_id)
        if current_censoring(cell):
            censored.add(unit)
            value = None
        else:
            value = current_value(cell)
        values[unit].append(value)
        runs.append(
            EffectsConfirmationRun(
                run_id=run.id,
                run_name=run.name,
                value=value,
                limits=[_observed_limit(limit, value)] if limit is not None else [],
            )
        )
    units = [
        present
        for unit, row in values.items()
        if unit not in censored and (present := [value for value in row if value is not None])
    ]
    count = len(units) if reason is None else None
    if reason is None and censored:
        reason = "censored_result"
    elif reason is None and count == 0:
        reason = "no_current_values"
    observed = None
    if reason is None:
        if not predictor.fit.log_scale:
            observed = mean(map(mean, units))
        elif all(value > 0 for row in units for value in row):
            # A log round trip can move a repeated observation across an inclusive endpoint.
            observed = (
                units[0][0]
                if all(value == units[0][0] for row in units for value in row)
                else math.exp(mean(mean(map(math.log, row)) for row in units))
            )
    prediction = None
    if not predictor.has_execution_block(block):
        reason = reason or "execution_block_not_fitted"
    else:
        prediction, reason = _prediction(predictor, points, block, count, reason)
    # A nonpositive log observation prevents a comparison but leaves the forecast intact.
    if reason is None and observed is None:
        reason = "non_positive_response"
    interval = prediction.interval if prediction is not None else None
    return EffectsConfirmation(
        natural=points[0].natural,
        coded=points[0].coded,
        block=block,
        prediction=prediction,
        m=sum(run.value is not None for run in runs),
        units=count,
        observed_runs_per_unit=unit_size_range([len(row) for row in units])
        if interval is not None and observed is not None
        else None,
        grouped_units=fitted_groups or any(len(row) > 1 for row in values.values()),
        mean=observed,
        inside=interval[0] <= observed <= interval[1]
        if interval is not None and observed is not None
        else None,
        runs=runs,
        reason=reason,
    )


def report_confirmations(
    response: ResponseEffects,
    predictor: EffectsPredictor,
    prepared: PreparedEffectsDesign,
    limit: AnalysisPlanResponseLimit | None,
) -> None:
    """Compare held-out runs at each setting within their declared block."""
    fit = response.fit
    assert isinstance(fit, EffectsFit)
    shapes: dict[str, set[UnitShape]] = defaultdict(set)
    for member in prepared.validation:
        if member.replicate_group is not None:
            shapes[member.replicate_group].add(member.shape)
    conflicts = {group for group, points in shapes.items() if len(points) > 1}
    fitted_ids = {unit.unit_id for unit in fit.units}
    conflicts.update(
        unit.replicate_group
        for unit in prepared.units or ()
        if unit.replicate_group is not None and unit.unit_id in fitted_ids
    )
    fitted_groups = any(len(unit.run_ids) > 1 for unit in fit.units)
    fit.confirmations.extend(
        _comparison(
            predictor,
            response.response_id,
            limit,
            points,
            fitted_groups,
            conflicts,
        )
        for points in _groups(prepared, predictor)
    )
    if not fit.candidates and any(
        group.prediction is not None and group.prediction.interval is not None
        for group in fit.confirmations
    ):
        response.choices.append(choice_record("effects_prediction_interval", 1 - fit.test_level))
