"""Freeze complete prepared response evidence under ordered publication locks."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.study_limits import RESPONSE_DEFINITIONS
from app.models.domain import (
    Experiment,
    ExperimentCompletionScalarPin,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
)
from app.models.effects_captures import ExperimentCompletionEffectsPin
from app.schemas.experiment_lifecycle import (
    CompletionEffectsOutcome,
    CompletionPreparedManifest,
)
from app.schemas.experiments import CompletionIncompleteReason
from app.schemas.prepared_study import PreparedSelection, PreparedStudy
from app.services.command_transactions import InputsChanged
from app.services.effects.retained import (
    EffectsInputs,
    PreparedEffects,
    capture_effects,
    load_effects_inputs,
)
from app.services.experiment_refusals import ExperimentRefused
from app.services.pilot_plan_selection import active_plan
from app.services.prepared_matrix_values import current_value
from app.services.prepared_study import prepare_study
from app.services.scientific_catalog import CatalogueEpochChanged, fence_catalog_epoch


def completion_incomplete_reasons(matrix: PreparedStudy) -> list[CompletionIncompleteReason]:
    """Classify incomplete frozen evidence independently of live summary eligibility."""
    reasons: set[CompletionIncompleteReason] = set()
    if not matrix.responses:
        reasons.add("no_response_definitions")
    if matrix.totals.unexecuted_units:
        reasons.add("unexecuted_units")
    for run in matrix.rows:
        for cell in run.cells:
            if cell.freshness == "uncomputed":
                reasons.add("uncomputed_response")
            elif cell.freshness == "unavailable":
                reasons.add("unavailable_response")
            elif cell.freshness == "stale":
                reasons.add("stale_response")
            elif current_value(cell) is None:
                reasons.add("non_value_response")
    return sorted(reasons)


def _completion_response_ids(db: Session, experiment: Experiment, *, lock: bool) -> list[UUID]:
    query = (
        select(ExperimentResponseDefinition)
        .where(
            ExperimentResponseDefinition.workspace_id == experiment.workspace_id,
            ExperimentResponseDefinition.experiment_id == experiment.id,
            ExperimentResponseDefinition.retired_at.is_(None),
        )
        .order_by(ExperimentResponseDefinition.id)
    )
    definitions = db.scalars(query.with_for_update(read=True) if lock else query).all()
    if len(definitions) > RESPONSE_DEFINITIONS:
        raise HTTPException(409, detail={"code": "prepared_responses_over_capacity"})
    return [row.id for row in sorted(definitions, key=lambda row: (row.position, row.id))]


def _completion_matrix(
    db: Session, experiment: Experiment, response_ids: list[UUID], reference_ids: list[UUID]
) -> PreparedStudy:
    return prepare_study(
        db,
        experiment.workspace_id,
        experiment.id,
        PreparedSelection(response_ids=response_ids or None, reference_run_ids=reference_ids),
        editable=False,
    )


def _snapshot_matrix(
    db: Session, experiment: Experiment, response_ids: list[UUID]
) -> PreparedStudy:
    reference = ExperimentReferenceRun
    reference_ids = list(
        db.scalars(
            select(reference.run_id)
            .where(
                reference.workspace_id == experiment.workspace_id,
                reference.experiment_id == experiment.id,
                reference.removed_at.is_(None),
            )
            .order_by(reference.id)
        )
    )
    return _completion_matrix(db, experiment, response_ids, reference_ids)


def completion_warnings(db: Session, experiment: Experiment) -> list[CompletionIncompleteReason]:
    """List what completing would ask the user to acknowledge, read from the caller's snapshot."""
    response_ids = _completion_response_ids(db, experiment, lock=False)
    return completion_incomplete_reasons(_snapshot_matrix(db, experiment, response_ids))


def completion_preparation_matrix(
    db: Session, experiment: Experiment, body: Mapping[str, object]
) -> PreparedStudy | None:
    """Read the matrix in its completed refresh mode when there is Effects evidence to load."""
    response_ids = _completion_response_ids(db, experiment, lock=False)
    if not response_ids:
        return None
    matrix = _snapshot_matrix(db, experiment, response_ids)
    if not any(run.membership == "home" and not run.archived for run in matrix.rows):
        return None
    _require_acknowledgment(body, completion_incomplete_reasons(matrix))
    return matrix


def freeze_completion_responses(
    db: Session,
    experiment: Experiment,
    frozen_context: Mapping[str, Any],
    body: Mapping[str, object],
    prepared: PreparedEffects | None,
) -> CompletionPreparedManifest:
    """Capture every active response and retained cell before the final catalogue fence."""
    epoch = int(frozen_context["catalogue_epoch"])
    response_ids = _completion_response_ids(db, experiment, lock=True)
    run_ids = [UUID(run["id"]) for run in frozen_context["runs"]]
    db.scalars(
        select(ExperimentResponseResult)
        .where(
            ExperimentResponseResult.workspace_id == experiment.workspace_id,
            ExperimentResponseResult.experiment_id == experiment.id,
            ExperimentResponseResult.response_id.in_(response_ids),
            ExperimentResponseResult.run_id.in_(run_ids),
        )
        .order_by(ExperimentResponseResult.run_id, ExperimentResponseResult.response_id)
        .with_for_update()
    ).all()
    plan = active_plan(db, lock=True)
    matrix = _completion_matrix(
        db,
        experiment,
        response_ids,
        [UUID(row["run_id"]) for row in frozen_context["references"]],
    )
    plan_id = plan.registration.id if plan is not None else None
    plan_digest = plan.registration.plan_digest if plan is not None else None
    if matrix.catalogue_epoch != str(epoch):
        raise CatalogueEpochChanged("Scientific catalog changed; retry the command.")
    if matrix.active_plan_id != plan_id or matrix.active_plan_digest != plan_digest:
        raise HTTPException(409, detail={"code": "completion_plan_changed"})
    reasons = completion_incomplete_reasons(matrix)
    _require_acknowledgment(body, reasons)
    manifest = CompletionPreparedManifest(
        matrix=matrix,
        effects=_completion_effects(db, experiment, matrix, prepared),
        acknowledge_incomplete=body["acknowledge_incomplete"] is True,
        incomplete_reasons=reasons,
    )
    fence_catalog_epoch(db, epoch)
    return manifest


def load_completion_effects(
    db: Session, experiment: Experiment, matrix: PreparedStudy
) -> EffectsInputs:
    """Load the home Effects cohort, reusing the milestone matrix when possible."""
    return load_effects_inputs(
        db,
        experiment.workspace_id,
        experiment.id,
        PreparedSelection(),
        prepared=matrix if not matrix.totals.references else None,
        editable=False,
    )


def _completion_effects(
    db: Session, experiment: Experiment, matrix: PreparedStudy, prepared: PreparedEffects | None
) -> list[CompletionEffectsOutcome]:
    if not matrix.responses:
        if prepared is not None:
            raise InputsChanged()
        return []
    inputs = None
    try:
        inputs = load_completion_effects(db, experiment, matrix)
        if prepared is None:
            raise InputsChanged()
        effects = prepared.checked(inputs)
    except ExperimentRefused as exc:
        if inputs is None and prepared is not None:
            raise InputsChanged() from exc
        return [
            CompletionEffectsOutcome(response_id=item.id, refusal=exc.code)
            for item in matrix.responses
        ]
    captures = capture_effects(db, experiment, effects, "completion")
    return [
        CompletionEffectsOutcome(
            response_id=item.response_id,
            capture_id=captures.get(item.response_id),
            refusal=item.refusal.reason if item.refusal is not None else item.withheld,
        )
        for item in effects.responses
    ]


def completion_effects_pins(
    manifest: CompletionPreparedManifest,
    snapshot_id: UUID,
    experiment: Experiment,
) -> list[ExperimentCompletionEffectsPin]:
    """Pin the fits named by the manifest to its immutable snapshot."""
    return [
        ExperimentCompletionEffectsPin(
            snapshot_id=snapshot_id,
            experiment_id=experiment.id,
            workspace_id=experiment.workspace_id,
            response_id=item.response_id,
            capture_id=item.capture_id,
        )
        for item in manifest.effects
        if item.capture_id is not None
    ]


def _require_acknowledgment(body: Mapping[str, object], reasons: Sequence[str]) -> None:
    if reasons and (body.get("acknowledge_incomplete") is not True or not body.get("reason")):
        raise HTTPException(
            409,
            detail={"code": "completion_acknowledgment_required", "reasons": reasons},
        )


def completion_scalar_pins(
    matrix: PreparedStudy,
    snapshot_id: UUID,
    experiment_id: UUID,
    workspace_id: UUID,
) -> list[ExperimentCompletionScalarPin]:
    """Retain every selected execution identity without depending on a mutable pointer."""
    return [
        ExperimentCompletionScalarPin(
            snapshot_id=snapshot_id,
            experiment_id=experiment_id,
            workspace_id=workspace_id,
            run_id=run.id,
            response_id=cell.response_id,
            spec_version_id=cell.spec_version_id,
            analysis_run_id=cell.analysis_run_id,
            analysis_result_id=cell.analysis_result_id,
            input_manifest_id=cell.input_manifest_id,
        )
        for run in matrix.rows
        for cell in run.cells
        if cell.analysis_run_id is not None
    ]
