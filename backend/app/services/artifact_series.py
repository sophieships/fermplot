"""Run metadata for captured time series."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest, decimal_identity
from app.core.experiment_status import ExperimentStatus
from app.models.domain import ArtifactEdgeKind, Experiment, ExperimentDesignUnit, Run, Unit
from app.schemas.artifacts import RunConditionEvidence
from app.schemas.prepared_study import PreparedCondition
from app.schemas.scientific_queries import SeriesQueryResult
from app.services.prepared_study import read_unit_conditions


def _run_condition(
    assignments: list[PreparedCondition], symbols: dict[UUID, str]
) -> RunConditionEvidence:
    by_factor = {}
    for assignment in assignments:
        if assignment.kind == "planned" or assignment.factor_id not in by_factor:
            by_factor[assignment.factor_id] = assignment
    levels = sorted(by_factor.values(), key=lambda level: level.factor_name.encode("utf-16-be"))
    keys = []
    labels = []
    order: list[float | str] = []
    for level in levels:
        if level.value_numeric is not None:
            symbol = symbols.get(level.unit_id) if level.unit_id is not None else None
            unit = "dimensionless" if level.dimensionless else symbol or "Unit label unavailable"
            keys.append(decimal_identity(level.value_numeric))
            labels.append(f"{level.factor_name}: {level.value_numeric} {unit}")
            order.append(float(level.value_numeric))
        else:
            assert level.value_categorical is not None
            keys.append(level.value_categorical)
            labels.append(f"{level.factor_name}: {level.value_categorical}")
            order.append(level.value_categorical)
    identity = [
        [str(level.factor_version_id), str(level.unit_id), level.dimensionless, key]
        for level, key in zip(levels, keys, strict=True)
    ]
    return RunConditionEvidence(
        key=canonical_digest(identity, ARTIFACT_V1), label=" · ".join(labels), order=order
    )


def read_series_runs(
    db: Session, workspace_id: UUID, result: SeriesQueryResult
) -> tuple[dict[UUID, str], dict[UUID, RunConditionEvidence], list[dict]]:
    """Read captured run labels and conditions with the study contexts they consume."""
    run_ids = {item.run_id for item in result.runs}
    labels = {
        run_id: name
        for run_id, name in db.execute(
            select(Run.id, Run.name).where(Run.id.in_(run_ids), Run.workspace_id == workspace_id)
        )
    }
    unit = ExperimentDesignUnit
    bindings = db.execute(
        select(
            unit.current_run_id,
            unit.id,
            Experiment.id,
            Experiment.context_revision,
            Experiment.status,
        )
        .join(Experiment, Experiment.id == unit.experiment_id)
        .where(
            unit.workspace_id == workspace_id,
            unit.current_run_id.in_(run_ids),
            unit.retired_at.is_(None),
        )
    ).all()
    assignments = read_unit_conditions(db, workspace_id, [row[1] for row in bindings])
    unit_ids = {
        level.unit_id
        for levels in assignments.values()
        for level in levels
        if level.unit_id is not None
    }
    symbols = {
        unit_id: symbol
        for unit_id, symbol in (
            db.execute(select(Unit.id, Unit.symbol).where(Unit.id.in_(unit_ids)))
            if unit_ids
            else ()
        )
    }
    conditions = {}
    contexts = {}
    for run_id, unit_id, experiment_id, revision, status in bindings:
        if run_id is not None and unit_id in assignments:
            conditions[run_id] = _run_condition(assignments[unit_id], symbols)
        if status != ExperimentStatus.ARCHIVED:
            contexts[experiment_id] = revision
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.EXPERIMENT.value,
            "experiment_id": experiment_id,
            "context_revision": contexts[experiment_id],
            "catalogue_epoch": int(result.catalogue_epoch),
        }
        for experiment_id in sorted(contexts)
    ]
    return labels, conditions, edges
