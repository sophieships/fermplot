"""Order and compare prepared matrix values without reevaluating evidence."""

import operator
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID

from app.core.digests import decimal_identity
from app.core.response_job_status import ResponseJobState
from app.schemas.experiment_design import ConditionKindInput, TreatmentFactorValue
from app.schemas.prepared_study import (
    FilterCoverage,
    FilterExclusion,
    FilterFactorReason,
    FilterResponseReason,
    MatrixResponseSort,
    MatrixSort,
    MatrixValueFilter,
    PreparedCell,
    PreparedCondition,
    PreparedRun,
    PreparedSelection,
)
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.scientific_eligibility import RESULT_CENSORED
from app.services.scientific_methods import Outcome


class FactorLevel(NamedTuple):
    """The value and measurement identity shared by equivalent factor assignments."""

    factor_id: UUID
    value_numeric: tuple[int | str, ...] | None
    value_categorical: str | None
    unit_id: UUID | None
    dimensionless: bool

    @property
    def value(self) -> tuple[int | str, ...] | str | None:
        """Return the exact value for comparing assignments of one factor."""
        return self.value_numeric if self.value_numeric is not None else self.value_categorical


class TreatmentLevel(NamedTuple):
    """A matrix level with the version of its factor assignment."""

    level: FactorLevel
    factor_version_id: UUID

    def key(self) -> dict[str, object]:
        """Return the fields used for the matrix treatment digest."""
        return {**self.level._asdict(), "factor_version_id": self.factor_version_id}


def treatment_level(item: PreparedCondition | TreatmentFactorValue) -> TreatmentLevel:
    """Identify a planned or recorded treatment level without rounding its value."""
    return TreatmentLevel(
        FactorLevel(
            item.factor_id,
            tuple(decimal_identity(item.value_numeric)) if item.value_numeric is not None else None,
            item.value_categorical,
            item.unit_id,
            item.dimensionless,
        ),
        item.factor_version_id,
    )


def current_value(cell: PreparedCell) -> float | None:
    """Return only a current finite scalar for presentation ordering or eligibility."""
    if (
        cell.freshness == "current"
        and cell.scalar is not None
        and cell.scalar.outcome == Outcome.VALUE
    ):
        return cell.scalar.value
    return None


def current_censoring(cell: PreparedCell) -> bool:
    """Tell whether a selected censored observation could change the current result."""
    if cell.freshness != "current":
        return False
    if isinstance(cell.scalar, RetainedBalanceResult):
        return cell.scalar.bounds is not None
    if cell.evidence is None:
        return False
    if (
        cell.scalar is not None
        and cell.scalar.evaluator_version >= 7
        and cell.scalar.method in {"last:v1", "event_value:v1"}
    ):
        return cell.scalar.censoring is not None or cell.scalar.reason == "assay_not_detected"
    bounds = cell.evidence.censoring_bounds
    if bounds is None:
        return bool(cell.evidence.resolver_exclusions.get(RESULT_CENSORED))
    if not (bounds.left_count or bounds.right_count):
        return False
    value = current_value(cell)
    if value is None or cell.scalar is None or cell.scalar.calculated is not None:
        return True
    if cell.scalar.method == "max:v1":
        limit = bounds.largest_left_limit
        return bool(bounds.right_count) or limit is None or limit > value
    if cell.scalar.method == "min:v1":
        limit = bounds.smallest_right_limit
        return bool(bounds.left_count) or limit is None or limit < value
    return True


def _condition(
    row: PreparedRun,
    version_id: UUID,
    kind: ConditionKindInput | None,
) -> PreparedCondition | None:
    if row.unit is not None:
        return next(
            (
                item
                for item in row.unit.conditions
                if item.factor_version_id == version_id and item.kind == kind
            ),
            None,
        )
    return None


def response_cell(row: PreparedRun, response_id: UUID) -> PreparedCell:
    """Find the prepared cell for a response selected in the matrix."""
    return next(cell for cell in row.cells if cell.response_id == response_id)


def cell_inputs(cell: PreparedCell) -> dict[str, object]:
    """Identify a prepared cell's retained result and freshness for an input digest."""
    return {
        "result": cell.analysis_result_id,
        "freshness": cell.freshness,
        "reasons": sorted(cell.freshness_reasons),
    }


def _column_value(
    row: PreparedRun,
    selector: MatrixSort | MatrixValueFilter,
    selection: PreparedSelection,
) -> Decimal | str | None:
    if selector.kind == "factor":
        condition = _condition(row, selector.factor_version_id, selection.condition_kind)
        if condition is None:
            return None
        return (
            Decimal(condition.value_numeric)
            if condition.value_numeric is not None
            else condition.value_categorical
        )
    if selector.kind == "response":
        value = current_value(response_cell(row, selector.response_id))
        return Decimal(str(value)) if value is not None else None
    if selector.kind == "run_name":
        return row.name
    if row.unit is None:
        return None
    return row.unit.sample_role if selector.kind == "sample_role" else row.unit.block_label


def _filter_reason(
    row: PreparedRun, predicate: MatrixValueFilter
) -> FilterFactorReason | FilterResponseReason:
    if predicate.kind == "factor":
        return FilterFactorReason(kind="factor", factor_version_id=predicate.factor_version_id)
    cell = response_cell(row, predicate.response_id)
    latest_job = cell.latest_job
    return FilterResponseReason(
        kind="response",
        freshness=cell.freshness,
        freshness_reasons=cell.freshness_reasons,
        unavailable_reason=cell.unavailable_reason,
        outcome_reason=cell.scalar.reason if cell.scalar else None,
        failure_code=latest_job.failure_code
        if latest_job is not None and latest_job.state == ResponseJobState.FAILED
        else None,
    )


def filter_rows(
    rows: list[PreparedRun], predicate: MatrixValueFilter, selection: PreparedSelection
) -> tuple[list[PreparedRun], FilterCoverage]:
    """Return matching rows and evaluation coverage for the full candidate set."""
    compare = {
        "lt": operator.lt,
        "lte": operator.le,
        "eq": operator.eq,
        "gte": operator.ge,
        "gt": operator.gt,
    }[predicate.operator]
    threshold = Decimal(predicate.value)
    matched = []
    exclusions = []
    for row in rows:
        value = _column_value(row, predicate, selection)
        if value is None:
            exclusions.append(
                FilterExclusion(
                    run_id=row.id,
                    run_name=row.name,
                    reason=_filter_reason(row, predicate),
                )
            )
        elif compare(value, threshold):
            matched.append(row)
    return matched, FilterCoverage(
        evaluated_runs=len(rows) - len(exclusions),
        not_evaluable_runs=len(exclusions),
        exclusions=exclusions,
    )


def selected_conditions(
    row: PreparedRun, selection: PreparedSelection
) -> dict[UUID, PreparedCondition]:
    """Return a run's conditions for the selected source, keyed by factor version."""
    return {
        condition.factor_version_id: condition
        for condition in (row.unit.conditions if row.unit else ())
        if condition.kind == selection.condition_kind
    }


def _level_order(condition: PreparedCondition | None) -> tuple[bool, Decimal | str]:
    if condition is None:
        return True, ""
    if condition.value_numeric is not None:
        return False, Decimal(condition.value_numeric)
    return False, condition.value_categorical or ""


def order_runs(
    rows: list[PreparedRun], selection: PreparedSelection, *, by_treatment: bool = False
) -> list[PreparedRun]:
    """Apply the declared sort, or the treatment defaults for a saved matrix."""
    selector = selection.sort
    if selector is None and selection.sort_response_id is not None:
        selector = MatrixResponseSort(
            kind="response", response_id=selection.sort_response_id, direction=selection.direction
        )
    if selector is not None:
        ordered = sorted(rows, key=lambda row: row.id)
        valued = [(row, _column_value(row, selector, selection)) for row in ordered]
        present = [(row, value) for row, value in valued if value is not None]
        present.sort(key=lambda item: item[1], reverse=selector.direction == "desc")
        return [row for row, _ in present] + [row for row, value in valued if value is None]
    versions = selection.factor_version_ids
    if by_treatment and versions is not None and versions:

        def treatment_order(
            row: PreparedRun,
        ) -> tuple[tuple[tuple[bool, Decimal | str], ...], bool, str, str, UUID]:
            conditions = selected_conditions(row, selection)
            levels = tuple(_level_order(conditions.get(version)) for version in versions)
            block = row.unit.block_label if row.unit else None
            return levels, block is None, block or "", row.name, row.id

        return sorted(rows, key=treatment_order)
    if selection.run_ids is not None and selection.group_by is None:
        positions = {identity: index for index, identity in enumerate(selection.run_ids)}
        return sorted(rows, key=lambda row: positions[row.id])
    return sorted(rows, key=lambda row: row.id)
