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
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.formula_units import compatible_result_unit
from app.services.retained_records import resolved_window_instance
from app.services.scientific_methods import (
    ObservationAccounting,
    ScalarResult,
    selection_bounds,
)
from app.services.scientific_outcomes import REASON_OUTCOME, Outcome, ReasonCode

_PREVIEW_LIMIT = 512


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
                reason = reason or "outside_window"
            if len(self.rows) < _PREVIEW_LIMIT:
                self.rows.append(
                    FormulaReading(hours=time, value=value, sample=record.sample_id, reason=reason)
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


def calculate(
    spec: ScientificSpecV1,
    units: dict[UUID, Unit],
    kind: str | None,
    left: ScalarResult,
    right: ScalarResult | None,
    a: Readings,
    b: Readings,
) -> RetainedScalarResult:
    """Combine two frozen summary values and retain the operands of the calculation."""
    formula = spec.formula
    assert formula
    basis = units.get(formula.input_unit_id)
    unit = basis.symbol if basis is not None else "?"
    symbol = {"ratio:v1": "÷", "sum:v1": "+", "difference:v1": "−", "scale:v1": "×"}[
        formula.operation
    ]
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
    evidence = CalculationEvidence(
        formula=description, left=a.rows, right=b.rows, omitted=a.omitted + b.omitted
    )
    outcome: float | ReasonCode
    if not compatible_result_unit(formula, spec.output.unit_id, units, kind):
        outcome = ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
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
