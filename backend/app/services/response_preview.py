"""Admission, nested visibility and fenced release of contained response previews."""

import json
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, null, or_, select, update
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.models.domain import (
    Acquisition,
    ExperimentReferenceRun,
    ProcessPhase,
    Run,
    RunEvent,
    ScientificPreviewAttempt,
)
from app.schemas.auth import Principal
from app.schemas.response_preview import (
    PREVIEW_TOTAL_SECONDS,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.experiment_responses import canonical_spec_digest
from app.services.experiments import visible_experiment
from app.services.initiating_authority import initiating_authority_fields
from app.services.pilot_catalogue_plans import active_plan, plan_admission_refusal
from app.services.scientific_admission import admit_preparation


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _conflict(code: str) -> HTTPException:
    return HTTPException(
        409, detail={"code": code}, headers={"Cache-Control": "private, no-store"}
    )


def _visible_run(db: Session, workspace_id: UUID, experiment_id: UUID, run_id: UUID) -> None:
    reference = (
        select(ExperimentReferenceRun.id)
        .where(
            ExperimentReferenceRun.workspace_id == workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
            ExperimentReferenceRun.run_id == run_id,
            ExperimentReferenceRun.removed_at.is_(None),
        )
        .exists()
    )
    found = db.scalar(
        select(Run.id).where(
            Run.id == run_id,
            Run.workspace_id == workspace_id,
            Run.status != "archived",
            or_(Run.experiment_id == experiment_id, reference),
        )
    )
    if found is None:
        raise workspace_not_found("Run not found")


def _visible_instance(db: Session, model, identity: UUID, run_id: UUID) -> None:
    if db.scalar(select(model.id).where(model.id == identity, model.run_id == run_id)) is None:
        raise workspace_not_found("Binding not found")


def check_preview_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, run_id: UUID, spec: ScientificSpecV1
) -> None:
    """Hide every foreign study, run and bound acquisition, phase or event before role checks.

    Each explicit binding names a run, so every bound run is resolved in this study and
    workspace before its instance is looked up. Checking only the requested run would let
    a caller probe another workspace's acquisition, phase and event identities.
    """
    visible_experiment(db, workspace_id, experiment_id)
    _visible_run(db, workspace_id, experiment_id, run_id)
    acquisitions = spec.input.acquisition_selection
    if acquisitions.policy == "explicit_per_run:v1":
        for binding in acquisitions.bindings:
            _visible_run(db, workspace_id, experiment_id, binding.run_id)
            _visible_instance(db, Acquisition, binding.acquisition_id, binding.run_id)
    window = spec.selection.window
    if window.kind == "phase" and window.phase.policy == "explicit_per_run:v1":
        for binding in window.phase.bindings:
            _visible_run(db, workspace_id, experiment_id, binding.run_id)
            _visible_instance(db, ProcessPhase, binding.phase_id, binding.run_id)
    if window.kind == "event" and window.event.policy == "explicit_per_run:v1":
        for binding in window.event.bindings:
            _visible_run(db, workspace_id, experiment_id, binding.run_id)
            _visible_instance(db, RunEvent, binding.event_id, binding.run_id)


def request_digest(request: ResponsePreviewRequest) -> str:
    """Return the canonical digest of the whole accepted preview request."""
    return canonical_spec_digest(request.model_dump(mode="json"))


def admit_preview(
    db: Session,
    actor: Principal,
    experiment_id: UUID,
    request: ResponsePreviewRequest,
    *,
    now: datetime | None = None,
) -> ScientificPreviewAttempt:
    """Take one preparation slot and record the ephemeral control row for this request.

    The trusted plan must already cover the specification's metric and output identity,
    exactly as it must for a durable recompute; refusing here saves a contained run that
    would refuse for the same reason.

    Raises:
        AdmissionRefused: The workspace or principal preparation limits are exhausted.
        HTTPException: The active plan is absent or does not cover this specification.
    """
    require_capability_enabled("responses")
    workspace_id = active_workspace(actor).id
    assert_live_workspace_authority(db, actor, "scientist")
    moment = _now(now)
    admission = admit_preparation(
        db,
        workspace_id=workspace_id,
        principal_id=actor.id,
        ttl_seconds=PREVIEW_TOTAL_SECONDS,
        now=moment,
    )
    plan = active_plan(db)
    if plan is None:
        raise _conflict("preview_plan_changed")
    uncovered = plan_admission_refusal(
        plan.registration.plan,
        metric_id=request.spec.input.metric_id,
        output_unit_id=request.spec.output.unit_id,
        output_dimensionless=request.spec.output.dimensionless,
    )
    if uncovered is not None:
        raise _conflict(uncovered)
    preview = ScientificPreviewAttempt(
        id=uuid4(),
        admission_id=admission.id,
        workspace_id=workspace_id,
        experiment_id=experiment_id,
        run_id=request.run_id,
        token=uuid4(),
        request=request.model_dump(mode="json"),
        request_digest=request_digest(request),
        spec_digest=canonical_spec_digest(request.spec.model_dump(mode="json")),
        plan_registration_id=plan.registration.id,
        deadline_at=admission.expires_at,
        created_at=moment,
        **initiating_authority_fields(actor),
    )
    db.add(preview)
    db.flush()
    return preview


def cancel_preview(db: Session, preview_id: UUID, token: UUID, *, now: datetime | None = None):
    """Mark an unreleased preview cancelled so its child stops and publishes nothing.

    A released preview is left alone: its identity is closed and only its ephemeral
    payload may still be cleared.
    """
    db.execute(
        update(ScientificPreviewAttempt)
        .where(
            ScientificPreviewAttempt.id == preview_id,
            ScientificPreviewAttempt.token == token,
            ScientificPreviewAttempt.cancel_requested_at.is_(None),
            ScientificPreviewAttempt.released_at.is_(None),
        )
        .values(cancel_requested_at=_now(now))
        .execution_options(synchronize_session=False)
    )


def preview_terminal_reason(db: Session, preview_id: UUID, token: UUID) -> str | None:
    """Return the closed reason this preview ended with, or None while it is still running."""
    return db.scalar(
        select(ScientificPreviewAttempt.terminal_reason).where(
            ScientificPreviewAttempt.id == preview_id,
            ScientificPreviewAttempt.token == token,
        )
    )


def release_preview_payload(
    db: Session, actor: Principal, preview_id: UUID, token: UUID
) -> tuple[ResponsePreview | None, str | None]:
    """Hand a finished preview's payload to its caller once, or name why it is withheld.

    The payload is cleared whether or not it is handed over, so a revoked, expired or
    replanned request can never receive private scientific output on a later read. A row
    with nothing left to clear is not written at all, so a second caller reads the empty
    state instead of touching a preview whose identity is already closed.
    Output computed by a child whose exit and backend absence are not both proven is
    withheld: an unproven preview may still be reading, and its result is not evidence.

    Raises:
        HTTPException: The responses capability or the caller's live authority is gone.
    """
    preview = db.execute(
        select(ScientificPreviewAttempt)
        .where(
            ScientificPreviewAttempt.id == preview_id,
            ScientificPreviewAttempt.token == token,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if preview is None:
        return None, "preview_internal_error"
    payload = preview.payload
    if payload is not None:
        # null(), not None: psycopg encodes a Python None bound to JSONB as the JSON value
        # null, which is not SQL NULL and breaks the payload/payload_bytes pairing check.
        preview.payload = null()
        preview.payload_bytes = None
        db.flush()
    if preview.cancel_requested_at is not None:
        return None, "preview_cancelled"
    if preview.finished_at is None or payload is None:
        return None, "preview_internal_error"
    if preview.exit_confirmed_at is None or preview.backend_pid is not None:
        return None, "preview_containment_unproven"
    moment = db.execute(select(func.clock_timestamp())).scalar_one()
    if preview.deadline_at <= moment:
        return None, "preview_deadline_exceeded"
    require_capability_enabled("responses")
    assert_live_workspace_authority(db, actor, "scientist")
    if active_workspace(actor).id != preview.workspace_id or actor.id != preview.principal_id:
        raise workspace_not_found("Preview not found")
    plan = active_plan(db)
    if plan is None or plan.registration.id != preview.plan_registration_id:
        return None, "preview_plan_changed"
    # Strict decoding from JSON, not from the driver's dict: JSONB gives back UUIDs and
    # timestamps as strings, which a strict model rejects.
    return ResponsePreview.model_validate_json(json.dumps(payload)), None


def preview_refusal(code: str) -> HTTPException:
    """Map a closed preview refusal to its status and safe body."""
    status = {
        "preview_deadline_exceeded": 504,
        "preview_runtime_unavailable": 503,
        "preview_busy": 503,
        "preview_input_limit": 413,
        "preview_payload_too_large": 413,
        "preview_cancelled": 499,
        "preview_authority_revoked": 403,
        "preview_capability_disabled": 409,
        "preview_plan_changed": 409,
        "preview_context_changed": 409,
        "preview_containment_unproven": 503,
    }.get(code, 500)
    return HTTPException(
        status, detail={"code": code}, headers={"Cache-Control": "private, no-store"}
    )
