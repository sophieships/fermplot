"""Compare one bound run with its original prediction without loading a live fit."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    ExperimentUnitBinding,
)
from app.models.effects_captures import ExperimentConfirmation
from app.schemas.experiment_confirmations import ConfirmationPage, ConfirmationRead
from app.schemas.prepared_study import PreparedRun, PreparedSelection
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.services.prepared_matrix_values import (
    current_censoring,
    current_value,
    response_cell,
    treatment_level,
)
from app.services.prepared_study import prepare_cohort
from app.services.response_spec_versions import latest_spec_versions


def meets_original_limit(original: EffectsPredictionRead, observed: float) -> bool | None:
    """Compare an observation in reporting units with the limits at commitment."""
    limit = original.limit
    if limit is None:
        return None
    return (limit.lower is None or observed >= limit.lower) and (
        limit.upper is None or observed <= limit.upper
    )


def _compare(item: ConfirmationRead, run: PreparedRun) -> None:
    point = item.original.prediction
    review = item.original.confirmation
    assert point is not None and point.prediction is not None and review is not None
    unit = run.unit
    if run.archived:
        item.reason = "run_archived"
        return
    if (
        unit is None
        or unit.id != item.unit_id
        or unit.design_role != "validation"
        or unit.sample_role != "treatment"
        or unit.replicate_kind != "independent"
        or unit.block_label != point.block
        or unit.whole_plot_label is not None
        or unit.replicate_group is not None
    ):
        item.reason = "setting_changed"
        return
    expected = {treatment_level(value) for value in review.factor_values}
    planned = {treatment_level(value) for value in unit.conditions if value.kind == "planned"}
    recorded = {
        treatment_level(value).level for value in unit.conditions if value.kind == "recorded"
    }
    if planned != expected or not recorded.issubset(treatment.level for treatment in expected):
        item.reason = "setting_changed"
        return
    cell = response_cell(run, item.original.response_id)
    if cell.freshness == "uncomputed":
        item.status = "awaiting_result"
        return
    if cell.freshness != "current" or cell.spec_version_id != review.spec_version_id:
        item.reason = "result_not_current"
        return
    item.analysis_result_id = cell.analysis_result_id
    if current_censoring(cell):
        item.reason = "censored_result"
        return
    value = current_value(cell)
    if value is None:
        item.reason = "no_numeric_result"
        return
    if (cell.evidence is not None and cell.evidence.output_unit != review.output_unit) or (
        isinstance(cell.scalar, RetainedBalanceResult)
        and (cell.scalar.basis or cell.scalar.unit) != review.balance_unit
    ):
        item.reason = "response_changed"
        return
    if review.scale == "log" and value <= 0:
        item.reason = "non_positive_response"
        return
    item.status = "compared"
    item.observed = value
    item.inside = point.prediction[0] <= value <= point.prediction[1]
    item.meets_original_limit = meets_original_limit(item.original, value)


def confirmation_history(
    db: Session, workspace_id: UUID, experiment_id: UUID, limit: int, offset: int
) -> ConfirmationPage:
    """Read commitments and current cells for their bound runs from one snapshot."""
    row, change, unit = ExperimentConfirmation, ExperimentChange, ExperimentDesignUnit
    scope = (row.workspace_id == workspace_id, row.experiment_id == experiment_id)
    total = db.scalar(select(func.count()).select_from(row).where(*scope))
    closed = (
        select(ExperimentUnitBinding.id)
        .where(
            ExperimentUnitBinding.unit_id == row.unit_id,
            ExperimentUnitBinding.unbound_at.is_not(None),
        )
        .exists()
    )
    results = db.execute(
        select(row, unit, change.created_at, change.record_revision, closed)
        .join(unit, unit.id == row.unit_id)
        .join(change, change.id == row.change_id)
        .where(*scope)
        .order_by(change.record_revision.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    spec = ExperimentResponseSpecVersion
    response = ExperimentResponseDefinition
    active_specs = {
        response_id: spec_id
        for response_id, spec_id in db.execute(
            latest_spec_versions([record.response_id for record, *_ in results])
            .join(response, response.id == spec.response_id)
            .where(
                response.workspace_id == workspace_id,
                response.experiment_id == experiment_id,
                response.retired_at.is_(None),
            )
            .with_only_columns(spec.response_id, spec.id)
        )
    }
    items, pending = [], []
    for record, planned, created_at, revision, was_bound in results:
        item = ConfirmationRead(
            unit_id=record.unit_id,
            plan_revision_id=record.plan_revision_id,
            created_at=created_at,
            record_revision=str(revision),
            original=EffectsPredictionRead.model_validate_json(record.payload),
            run_id=planned.current_run_id,
            status="unavailable",
        )
        items.append(item)
        if planned.retired_at is not None:
            item.reason = "unit_retired"
        elif was_bound:
            item.reason = "binding_closed"
        elif record.response_id not in active_specs:
            item.reason = "response_retired"
        elif record.spec_version_id != active_specs[record.response_id]:
            item.reason = "response_changed"
        elif item.run_id is None:
            item.status = "awaiting_result"
        else:
            pending.append((item.run_id, item))
    if pending:
        selection = PreparedSelection(
            run_ids=[run_id for run_id, _ in pending],
            response_ids=list(dict.fromkeys(item.original.response_id for _, item in pending)),
        )
        cohort = prepare_cohort(db, workspace_id, experiment_id, selection)
        runs = {run.id: run for run in cohort.rows}
        for run_id, item in pending:
            _compare(item, runs[run_id])
    return ConfirmationPage(confirmations=items, total=total or 0, limit=limit, offset=offset)
