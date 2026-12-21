"""Evidence for an adoption, independent of later changes to the experiment."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest, sha256_hex
from app.models.domain import (
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseResult,
    Unit,
)
from app.models.effects_captures import ExperimentConfirmation
from app.schemas.design_planner import PlannerHistory, PlannerRecord
from app.schemas.experiment_design import PlannedUnitRead
from app.schemas.prepared_study import PreparedCell, PreparedCondition
from app.services.analysis_plan_responses import response_options
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.pilot_plan_selection import active_plan
from app.services.response_spec_versions import latest_spec_versions


@dataclass(frozen=True, slots=True)
class DecisionEvidence:
    actor_id: UUID
    workspace_id: UUID
    prior_revision_id: UUID
    catalogue_epoch: int
    registration_id: UUID | None
    prior_runs: dict[str, tuple[str, int]]
    prior_units: list[dict[str, JsonValue]]
    confirmations: dict[str, str]
    factor_labels: dict[str, str]
    factor_versions: dict[str, UUID | None]
    response_labels: dict[str, str]
    response_unit_symbol: str | None
    response_specs: dict[str, str]
    results_digest: str
    selected_cells_digest: str


def decision_evidence(
    db: Session,
    experiment: Experiment,
    actor_id: UUID,
    revision_id: UUID,
    epoch: int,
    factors: Mapping[UUID, ActiveFactor],
    units: Sequence[ExperimentDesignUnit],
    runs: dict[UUID, tuple[str, int]],
    conditions: Mapping[UUID, list[PreparedCondition]],
    response_id: UUID | None,
    cells: Mapping[UUID, PreparedCell],
) -> DecisionEvidence:
    """Pin all prior commitments, including excluded units and results outside the comparison."""
    workspace_id = experiment.workspace_id
    symbols = {
        key: symbol
        for key, symbol in db.execute(
            select(Unit.id, Unit.symbol).where(
                Unit.id.in_([axis.unit_id for axis in factors.values()])
            )
        )
    }
    responses = response_options(db, workspace_id, experiment.id)
    active = [item.id for item in responses.values() if not item.retired]
    result = ExperimentResponseResult
    pointers = db.execute(
        select(result.response_id, result.run_id, result.analysis_result_id, result.published_at)
        .where(result.workspace_id == workspace_id, result.experiment_id == experiment.id)
        .order_by(result.response_id, result.run_id)
    )
    check = ExperimentConfirmation
    pilot = active_plan(db)
    return DecisionEvidence(
        actor_id=actor_id,
        workspace_id=workspace_id,
        prior_revision_id=revision_id,
        catalogue_epoch=epoch,
        registration_id=pilot.registration.id if pilot else None,
        prior_runs={str(key): value for key, value in runs.items()},
        prior_units=[
            {
                **PlannedUnitRead.model_validate(unit).model_dump(mode="json"),
                "conditions": [
                    item.model_dump(mode="json")
                    for item in conditions.get(unit.id, [])
                    if item.kind == "planned"
                ],
            }
            for unit in units
        ],
        confirmations={
            str(key): sha256_hex(payload.encode())
            for key, payload in db.execute(
                select(check.unit_id, check.payload).where(
                    check.workspace_id == workspace_id,
                    check.experiment_id == experiment.id,
                    check.unit_id.in_([unit.id for unit in units]),
                )
            )
        },
        factor_labels={
            str(axis.id): f"{axis.name} ({symbols[axis.unit_id]})" if axis.unit_id else axis.name
            for axis in factors.values()
        },
        factor_versions={str(axis.id): axis.version_id for axis in factors.values()},
        response_labels={str(key): responses[key].label for key in active},
        response_unit_symbol=responses[response_id].unit_symbol if response_id else None,
        response_specs={
            str(spec.response_id): spec.spec_digest
            for spec in db.scalars(latest_spec_versions(active))
        },
        results_digest=canonical_digest([tuple(row) for row in pointers], ARTIFACT_V1),
        selected_cells_digest=canonical_digest(
            {str(key): cell.model_dump(mode="json") for key, cell in cells.items()}, ARTIFACT_V1
        ),
    )


def design_history(
    db: Session, workspace_id: UUID, experiment_id: UUID, limit: int, offset: int
) -> PlannerHistory:
    """Read only the original decisions, even when their units have since retired."""
    change = ExperimentChange
    scope = (
        change.workspace_id == workspace_id,
        change.experiment_id == experiment_id,
        change.operation == "experiment.design.apply",
    )
    total = db.scalar(select(func.count(change.id)).where(*scope))
    query = (
        select(
            change.record_revision,
            change.created_at,
            change.actor_name.label("actor"),
            change.actor_principal_id,
            change.reason,
            change.before_snapshot["prior_revision_id"].label("prior_revision_id"),
            change.before_snapshot["factor_labels"].label("factor_labels"),
            change.before_snapshot["response_labels"].label("response_labels"),
            change.before_snapshot["response_unit_symbol"].label("response_unit_symbol"),
            change.after_snapshot["decision"].label("decision"),
        )
        .where(*scope)
        .order_by(change.record_revision.desc())
        .offset(offset)
        .limit(limit)
    )
    records = [
        PlannerRecord.model_validate(
            {
                **row,
                **row["decision"],
                "record_revision": str(row["record_revision"]),
            }
        )
        for row in db.execute(query).mappings()
    ]
    return PlannerHistory(designs=records, total=total or 0, limit=limit, offset=offset)
