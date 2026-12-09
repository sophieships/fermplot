"""Prepare and retain Effects evidence for a study."""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.core.artifact_vocabulary import EffectsCaptureCause
from app.core.authorization import active_workspace
from app.core.digests import sha256_hex
from app.core.response_objective import ResponseObjective
from app.db.database import scientific_read_session
from app.kernel.refusals import Refusal
from app.models.domain import Experiment, ExperimentResponseDefinition, Run
from app.models.effects_captures import ExperimentEffectsCapture
from app.schemas.analysis_plans import AnalysisPlanRevise
from app.schemas.auth import Principal
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import (
    EffectsCaptureRead,
    EffectsFit,
    ResponseEffects,
    StudyEffectsRead,
)
from app.services.analysis_plan_capture_scope import RevisionCaptureScope
from app.services.analysis_plans import current_analysis_plan, read_analysis_plan_update
from app.services.command_transactions import InputsChanged
from app.services.effects.retained.inputs import EffectsInputs, fit_effects, load_effects_inputs
from app.services.experiment_refusals import ExperimentRefused
from app.services.experiments import (
    assert_delegated_draft,
    assert_experiment_editable,
    visible_experiment,
)
from app.services.pilot_plan_selection import active_plan
from app.services.scientific_catalog import fence_catalog_epoch


@dataclass(frozen=True, slots=True)
class PreparedEffects:
    """An Effects outcome and the digest of the full load that produced it."""

    outcome: StudyEffectsRead | ExperimentRefused
    inputs_digest: str

    def checked(self, inputs: EffectsInputs) -> StudyEffectsRead:
        """Return the prepared outcome after matching it to the command's inputs."""
        if inputs.digest() != self.inputs_digest:
            raise InputsChanged()
        if isinstance(self.outcome, ExperimentRefused):
            raise self.outcome
        return self.outcome


def prepare_effects(inputs: EffectsInputs) -> PreparedEffects:
    """Fit and digest the snapshot's Effects inputs."""
    return PreparedEffects(fit_effects(inputs).effects, inputs.digest())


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


def _capture_selection(
    db: Session, experiment: Experiment, scope: RevisionCaptureScope
) -> PreparedSelection | None:
    if not (scope.affected or scope.candidate_dependents):
        return None
    definition = ExperimentResponseDefinition
    ids = list(
        db.scalars(
            select(definition.id)
            .where(
                definition.workspace_id == experiment.workspace_id,
                definition.experiment_id == experiment.id,
                definition.id.in_(scope.affected)
                | (
                    definition.id.in_(scope.candidate_dependents)
                    & definition.objective.in_(
                        [ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE]
                    )
                ),
                definition.retired_at.is_(None),
            )
            .order_by(definition.position, definition.id)
        )
    )
    return PreparedSelection(response_ids=ids) if ids else None


def prepare_revision_effects(
    bind: Engine | Connection,
    actor: Principal,
    experiment_id: UUID,
    body: AnalysisPlanRevise,
    precondition: str | None,
    *,
    admit: Callable[[], None],
) -> PreparedEffects | None:
    """Load a snapshot of the prior Effects inputs and fit after closing it."""
    workspace_id = active_workspace(actor).id
    with scientific_read_session(bind) as snapshot:
        experiment = visible_experiment(snapshot, workspace_id, experiment_id)
        try:
            assert_delegated_draft(experiment, actor)
            assert_experiment_editable(experiment, precondition)
            update = read_analysis_plan_update(snapshot, experiment, body)
        except (Refusal, HTTPException):
            # The locked command decides whether to refuse the proposed revision.
            return None
        selection = _capture_selection(snapshot, experiment, update.scope) if update else None
        if selection is None:
            return None
        admit()
        inputs = load_effects_inputs(snapshot, workspace_id, experiment_id, selection)
    return prepare_effects(inputs)


def capture_revision_effects(
    db: Session,
    experiment: Experiment,
    scope: RevisionCaptureScope,
    prepared: PreparedEffects | None,
) -> dict[UUID, UUID]:
    """Retain affected outcomes only when their locked inputs match the prepared load."""
    selection = _capture_selection(db, experiment, scope)
    if (selection is None) != (prepared is None):
        raise InputsChanged()
    if selection is None or prepared is None:
        return {}
    db.execute(
        select(Run.id)
        .where(Run.workspace_id == experiment.workspace_id, Run.experiment_id == experiment.id)
        .order_by(Run.id)
        .with_for_update(read=True)
    ).all()
    active_plan(db, lock=True)
    inputs = load_effects_inputs(db, experiment.workspace_id, experiment.id, selection)
    effects = prepared.checked(inputs)
    assert inputs.study.catalogue_epoch is not None
    fence_catalog_epoch(db, int(inputs.study.catalogue_epoch))
    retained = [
        response
        for response in effects.responses
        if response.response_id in scope.affected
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
