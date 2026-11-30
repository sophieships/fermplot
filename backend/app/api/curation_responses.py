"""Curation action response bodies, with run revisions for corrections."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from app.models.domain import CurationAction, Run
from app.schemas.curation import (
    CurationActionResponse,
    CurationActionStatus,
    CurationActionType,
    CurationMutationResponse,
    CurationReplayOutcomeRead,
)
from app.schemas.data_revision import RunDataRevision
from app.services.curation_replay_outcomes import SourceOutcome, replay_outcomes
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries

# The columns are plain strings that CHECK constraints limit to these vocabularies.
_ACTION_TYPES = TypeAdapter(CurationActionType)
_STATUSES = TypeAdapter(CurationActionStatus)


def action_response(
    action: CurationAction,
    outcomes: Sequence[SourceOutcome] = (),
) -> CurationActionResponse:
    """Build the public response shape for one curation action."""
    return CurationActionResponse(
        id=action.id,
        action_type=_ACTION_TYPES.validate_python(action.action_type),
        status=_STATUSES.validate_python(action.status),
        replay_outcomes=[
            CurationReplayOutcomeRead(
                data_source_id=outcome.data_source_id,
                outcome=outcome.outcome,
                orphan_reason=outcome.orphan_reason,
            )
            for outcome in outcomes
        ],
        actor=action.actor,
        reason=action.reason,
        note=action.note,
        affected_count=sum(
            identity.get("kind") == "measurement" for identity in action.target_identity or []
        ),
        target_identity=action.target_identity,
        selection_query=action.selection_query,
        before_state=action.before_state,
        after_state=action.after_state,
        audit_target_metadata=action.audit_target_metadata,
        reversed_action_id=action.reversed_action_id,
        reversed_by_action_id=action.reversed_by_action_id,
        created_at=action.created_at,
        updated_at=action.updated_at,
    )


def _changed_run_ids(action: CurationAction) -> list[UUID]:
    metadata = action.audit_target_metadata or {}
    raw_run_ids = metadata.get("changed_run_ids")
    if raw_run_ids is None:
        raw_run_ids = metadata.get("run_ids", [])
    return [UUID(str(run_id)) for run_id in raw_run_ids]


def mutation_response(db: Session, action: CurationAction) -> CurationMutationResponse:
    """Pair a correction with only the runs whose scientific state changed."""
    run_ids = _changed_run_ids(action)
    revisions = bump_run_data_revisions(
        db,
        workspace_id=action.workspace_id,
        run_ids=run_ids,
    )
    for run in db.query(Run).filter(Run.id.in_(run_ids)):
        refresh_run_temporal_boundaries(db, run)
    return CurationMutationResponse(
        **action_response(action).model_dump(),
        run_data_revisions=list(revisions),
    )


def replayed_response(db: Session, action_id: UUID) -> CurationMutationResponse:
    """Answer a replayed correction as it now stands, with its runs' current revisions."""
    action = db.get_one(CurationAction, action_id)
    run_ids = _changed_run_ids(action)
    rows = db.query(Run.id, Run.data_revision).filter(Run.id.in_(run_ids)).all()
    outcomes = replay_outcomes(db, workspace_id=action.workspace_id, action_ids=[action.id])
    return CurationMutationResponse(
        **action_response(action, outcomes.get(action.id, ())).model_dump(),
        run_data_revisions=[
            RunDataRevision(run_id=run_id, data_revision=revision)
            for run_id, revision in sorted(rows, key=lambda row: row[0].int)
        ],
    )
