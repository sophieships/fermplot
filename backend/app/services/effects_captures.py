"""Retain Effects responses through the same read used by the live endpoint."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.artifact_vocabulary import EffectsCaptureCause
from app.core.digests import sha256_hex
from app.core.response_objective import ResponseObjective
from app.models.domain import Experiment, ExperimentResponseDefinition, Run
from app.models.effects_captures import ExperimentEffectsCapture
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import (
    EffectsCaptureRead,
    EffectsFit,
    ResponseEffects,
    StudyEffectsRead,
)
from app.services.analysis_plans import current_analysis_plan
from app.services.pilot_catalogue_plans import active_plan
from app.services.scientific_catalog import fence_catalog_epoch
from app.services.study_effects_inputs import fit_effects, load_effects_inputs


def capture_effects(
    db: Session, experiment: Experiment, effects: StudyEffectsRead, cause: EffectsCaptureCause
) -> dict[UUID, UUID]:
    """Retain one copy of each captured payload and return its ID by response."""
    capture = ExperimentEffectsCapture
    revision = current_analysis_plan(db, experiment)
    captures = {}
    for response in effects.responses:
        if cause == "completion" and response.fit is None:
            continue
        assert revision is not None and revision.revision == response.analysis_plan_revision
        payload = response.model_dump_json()
        digest = sha256_hex(payload.encode())
        capture_id = db.scalar(
            insert(capture)
            .values(
                id=uuid4(),
                workspace_id=experiment.workspace_id,
                experiment_id=experiment.id,
                response_id=response.response_id,
                plan_revision_id=revision.id,
                payload=payload,
                payload_digest=digest,
                inputs_digest=response.inputs_digest,
                model_version=effects.model_version,
                cause=cause,
            )
            .on_conflict_do_nothing(constraint="uq_effects_capture_payload")
            .returning(capture.id)
        )
        if capture_id is None:
            capture_id = db.scalars(
                select(capture.id).where(
                    capture.workspace_id == experiment.workspace_id,
                    capture.experiment_id == experiment.id,
                    capture.response_id == response.response_id,
                    capture.payload_digest == digest,
                )
            ).one()
        captures[response.response_id] = capture_id
    return captures


def capture_revision_effects(
    db: Session, experiment: Experiment, affected: set[UUID], candidate_dependents: set[UUID]
) -> dict[UUID, UUID]:
    """Retain affected reads and candidates that depend on the plan's limits."""
    definition = ExperimentResponseDefinition
    ids = list(
        db.scalars(
            select(definition.id)
            .where(
                definition.workspace_id == experiment.workspace_id,
                definition.experiment_id == experiment.id,
                definition.id.in_(affected)
                | (
                    definition.id.in_(candidate_dependents)
                    & definition.objective.in_(
                        [ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE]
                    )
                ),
                definition.retired_at.is_(None),
            )
            .order_by(definition.position, definition.id)
        )
    )
    if not ids:
        return {}
    db.execute(
        select(Run.id)
        .where(Run.workspace_id == experiment.workspace_id, Run.experiment_id == experiment.id)
        .order_by(Run.id)
        .with_for_update(read=True)
    ).all()
    active_plan(db, lock=True)
    selection = PreparedSelection(response_ids=ids)
    inputs = load_effects_inputs(db, experiment.workspace_id, experiment.id, selection)
    effects = fit_effects(inputs).effects
    assert inputs.study.catalogue_epoch is not None
    fence_catalog_epoch(db, int(inputs.study.catalogue_epoch))
    retained = [
        response
        for response in effects.responses
        if response.response_id in affected
        or (isinstance(response.fit, EffectsFit) and response.fit.candidates)
    ]
    return capture_effects(
        db, experiment, effects.model_copy(update={"responses": retained}), "plan_revision"
    )


def effects_capture_read(row: ExperimentEffectsCapture) -> EffectsCaptureRead:
    """Decode a retained payload with its original field and mapping order."""
    return EffectsCaptureRead(
        id=row.id,
        cause=row.cause,
        created_at=row.created_at,
        plan_revision_id=row.plan_revision_id,
        model_version=row.model_version,
        response=ResponseEffects.model_validate_json(row.payload),
    )
