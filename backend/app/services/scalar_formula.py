"""One arithmetic step over summaries from the same scientific snapshot."""

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from uuid import UUID

from app.models.domain import Unit
from app.schemas.retained_inputs import (
    CalculationEvidence,
    FormulaReading,
    RetainedObservation,
    RetainedScalarResult,
    RetainedWindow,
)
from app.schemas.scientific_specs import (
    OBSERVED_METHODS,
    POINT_METHODS,
    ScientificSpecV1,
    SpecSelection,
)
from app.schemas.series import AcquisitionRead
from app.services.calculated_series import linear_series, paired_series
from app.services.formula_units import compatible_result_unit
from app.services.retained_records import resolved_window_instance
from app.services.scientific_methods import (
    Observation,
    ObservationAccounting,
    ResolvedAcquisition,
    RunEvaluationInput,
    ScalarResult,
    evaluate,
    selection_bounds,
)
from app.services.scientific_outcomes import REASON_OUTCOME, Outcome, ReasonCode
from app.services.timed_calculations import (
    concentration_area,
    observed_threshold,
    point_change,
)

_PREVIEW_LIMIT = 4096
_SERIES = {"series_ratio:v1", "series_difference:v1", "linear:v1"}


@dataclass
class Readings:
    rows: list[FormulaReading] = field(default_factory=list)
    omitted: int = 0

    def capture(
        self,
        records: Iterable[RetainedObservation],
        spec: ScientificSpecV1,
        window: RetainedWindow,
        side: str,
    ) -> Iterator[RetainedObservation]:
        bounds = selection_bounds(spec, resolved_window_instance(window))
        for record in records:
            if record.exclusion == "acquisition_not_selected":
                yield record.model_copy(update={"input_key": side})
                continue
            time = record.evaluation_time_hours.decode()
            if time is not None and not math.isfinite(time):
                time = None
            value = record.output_value.decode() if record.output_value else None
            reason: str | None = record.exclusion
            if not reason and record.quality not in spec.selection.quality:
                reason = "quality_excluded"
            if value is None or not math.isfinite(value):
                reason = reason or "missing_value"
                value = None
            if bounds and (time is None or not bounds[0] <= time <= bounds[1]):
                if time is not None:
                    reason = "outside_window"
                else:
                    reason = reason or "untimed_observation"
            if (
                spec.formula
                and spec.formula.operation in POINT_METHODS
                and bounds
                and time not in bounds
            ):
                self.omitted += 1
            elif len(self.rows) < _PREVIEW_LIMIT:
                self.rows.append(
                    FormulaReading(
                        instant=record.timestamp_utc,
                        hours=time,
                        value=value,
                        sample=record.sample_id,
                        reason=reason,
                    )
                )
            else:
                self.omitted += 1
            yield record.model_copy(update={"input_key": side})


def arithmetic(operation: str, x: float, y: float) -> float | ReasonCode:
    """Apply one binary operation, never substituting for a zero denominator."""
    if operation == "ratio:v1":
        if not y:
            return ReasonCode.ZERO_DIVISOR
        value = x / y
    elif operation == "sum:v1":
        value = x + y
    elif operation == "difference:v1":
        value = x - y
    elif operation == "scale:v1":
        value = x * y
    else:
        raise ValueError("Unknown arithmetic operation")
    return value if math.isfinite(value) else ReasonCode.NON_FINITE_VALUE


def _series_value(
    spec: ScientificSpecV1,
    run_id: UUID,
    acquisition: AcquisitionRead,
    partner: AcquisitionRead | None,
    unit: str,
    output: str,
    evidence: CalculationEvidence,
) -> float | ReasonCode:
    formula = spec.formula
    assert formula
    if formula.operation == "linear:v1":
        series = linear_series(formula, evidence.left, unit, output)
    else:
        assert partner and formula.right
        first, second = acquisition.native_origin, partner.native_origin
        by_sample = spec.input.source_kind == formula.right.input.source_kind == "assay_results"
        same_clock = first == second or (
            first.kind != "source_relative" and second.kind != "source_relative"
        )
        series = paired_series(
            formula,
            evidence.left,
            evidence.right,
            unit,
            by_sample=by_sample,
            same_clock=same_clock,
            use_utc=acquisition.id != partner.id and "absolute_utc" in {first.kind, second.kind},
        )
    evidence.series = series.rows
    evidence.formula = series.description
    if series.reason is not None:
        return series.reason
    summary = spec.model_copy(update={"formula": None, "selection": SpecSelection()})
    points = (
        Observation(str(i), acquisition.id, "good", row.value, row.hours)
        for i, row in enumerate(series.rows)
    )
    result = evaluate(
        summary,
        RunEvaluationInput(
            run_id, ResolvedAcquisition(acquisition.id), spec.output.unit_id, points
        ),
    )
    if result.value is None:
        return result.reason or ReasonCode.NO_ELIGIBLE_OBSERVATIONS
    return result.value


def calculate(
    spec: ScientificSpecV1,
    units: dict[UUID, Unit],
    kind: str | None,
    left: ScalarResult,
    right: ScalarResult | None,
    a: Readings,
    b: Readings,
    acquisition: AcquisitionRead | None,
    partner: AcquisitionRead | None,
) -> RetainedScalarResult:
    """Combine two frozen summary values and retain the operands of the calculation."""
    formula = spec.formula
    assert formula
    basis = units.get(formula.input_unit_id)
    unit = basis.symbol if basis is not None else "?"
    symbol = {"ratio:v1": "÷", "sum:v1": "+", "difference:v1": "−", "scale:v1": "×"}.get(
        formula.operation, ""
    )
    x = left.value
    y = right.value if right else formula.factor
    factor_unit = "unitless" if formula.factor_unit == "1" else formula.factor_unit
    rhs = f"{formula.factor} {factor_unit}"
    accounting = left.accounting
    if right and formula.right:
        other = units.get(formula.right.unit_id)
        other_unit = other.symbol if other is not None else "?"
        rhs = f"{formula.right.name} ({y if y is not None else '—'} {other_unit})"
        accounting = ObservationAccounting(
            **{
                key: getattr(left.accounting, key) + getattr(right.accounting, key)
                for key in ObservationAccounting.__dataclass_fields__
            }
        )
    description = f"{formula.left_name} ({x if x is not None else '—'} {unit}) {symbol} {rhs}"
    if not symbol:
        description = f"{formula.left_name} · {formula.operation}"
    evidence = CalculationEvidence(
        formula=description, left=a.rows, right=b.rows, omitted=a.omitted + b.omitted
    )
    outcome: float | ReasonCode
    if not spec.output.unit_id or not compatible_result_unit(
        formula, spec.output.unit_id, units, kind
    ):
        outcome = ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
    elif formula.operation in OBSERVED_METHODS:
        descriptions = {
            "area:v1": f"Trapezoids · linear between observed {unit} readings",
            "first_reach:v1": "First observation",
            "episodes:v1": "Observed episodes",
            "after_peak:v1": "First lower reading after the peak",
            "duration:v1": "Hours between consecutive qualifying readings",
        }
        description = descriptions[formula.operation]
        if formula.comparison is not None:
            description += f" {formula.comparison.replace('_', ' ')} {formula.threshold} {unit}"
        if formula.gap_hours is not None:
            description += f" · maximum gap {formula.gap_hours} h"
        evidence.formula = f"{formula.left_name} · {description}"
        if evidence.omitted:
            outcome = ReasonCode.SERIES_LIMIT
        elif (
            not acquisition
            or left.reason is not None
            and left.reason != ReasonCode.TIED_WINNING_TIME
        ):
            outcome = left.reason or ReasonCode.NO_ELIGIBLE_OBSERVATIONS
        elif formula.operation == "area:v1":
            assert formula.gap_hours is not None
            outcome = concentration_area(a.rows, formula.gap_hours, "cells" in unit)
        else:
            outcome = observed_threshold(
                formula.operation, a.rows, formula.threshold, formula.comparison, formula.gap_hours
            )
    elif formula.operation == "change_difference:v1":
        first = spec.selection.window
        assert (
            formula.right and first.kind == "interval" and formula.right.window.kind == "interval"
        )
        second = formula.right.window
        evidence.formula = (
            f"Change in {formula.left_name} ({first.start_hours} to {first.end_hours} h) "
            f"− change in {formula.right.name} ({second.start_hours} to {second.end_hours} h)"
            f" · {unit}"
        )
        one = point_change("change:v1", first.start_hours, first.end_hours, a.rows)
        two = point_change("change:v1", second.start_hours, second.end_hours, b.rows)
        if evidence.omitted:
            outcome = ReasonCode.SERIES_LIMIT
        elif isinstance(one, ReasonCode):
            outcome = one
        elif isinstance(two, ReasonCode):
            outcome = two
        else:
            outcome = arithmetic("difference:v1", one, two)
    elif formula.operation in POINT_METHODS:
        window = spec.selection.window
        assert window.kind == "interval"
        labels = {
            "change:v1": "end − start",
            "log_change:v1": "ln(end / start)",
            "two_point_rate:v1": "(end − start) / elapsed hours",
            "two_point_log_rate:v1": "ln(end / start) / elapsed hours",
        }
        evidence.formula = (
            f"{formula.left_name} · {labels[formula.operation]} · "
            f"{window.start_hours} to {window.end_hours} h · {unit}"
        )
        outcome = (
            left.reason
            if not acquisition and left.reason is not None
            else point_change(formula.operation, window.start_hours, window.end_hours, a.rows)
        )
    elif formula.operation in _SERIES:
        evidence.formula = f"{formula.left_name} · {formula.operation}"
        if evidence.omitted:
            outcome = ReasonCode.SERIES_LIMIT
        elif not acquisition or (formula.right and not partner):
            outcome = (
                left.reason
                or (right.reason if right else None)
                or ReasonCode.NO_ELIGIBLE_OBSERVATIONS
            )
        else:
            outcome = _series_value(
                spec,
                left.run_id,
                acquisition,
                partner,
                unit,
                units[spec.output.unit_id].symbol,
                evidence,
            )
    elif x is None or y is None:
        outcome = (
            left.reason or (right.reason if right else None) or ReasonCode.NO_ELIGIBLE_OBSERVATIONS
        )
    else:
        outcome = arithmetic(formula.operation, x, y)
    reason = outcome if isinstance(outcome, ReasonCode) else None
    result = ScalarResult(
        left.run_id,
        left.method,
        REASON_OUTCOME[reason] if reason is not None else Outcome.VALUE,
        accounting,
        value=outcome if isinstance(outcome, float) else None,
        reason=reason,
    )
    return RetainedScalarResult.from_result(result).model_copy(update={"calculated": evidence})
