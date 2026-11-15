"""Admission, nested visibility and fenced release of contained response previews."""

import json
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import clock_time, database_now
from app.core.authorization import (
    active_workspace,
    assert_command_credential_current,
    assert_live_workspace_authority,
)
from app.core.capabilities import require_capability_enabled
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.models.domain import (
    Acquisition,
    ExperimentReferenceRun,
    ProcessPhase,
    Run,
    RunEvent,
    ScientificPreviewAttempt,
)
from app.schemas.auth import Principal
from app.schemas.rate_interval import rate_interval
from app.schemas.response_preview import (
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.attempt_state import lapse
from app.services.experiment_responses import canonical_spec_digest
from app.services.experiments import visible_experiment
from app.services.initiating_authority import initiating_authority_fields
from app.services.pilot_catalogue_plans import active_plan, plan_admission_refusal
from app.services.scientific_admission import (
    AdmissionRefused,
    admit_preparation,
    finish_admission,
)

_POLICY = FAMILY_POLICIES["preview"]
_REFUSAL_KINDS = {
    "preview_deadline_exceeded": RefusalKind.DEADLINE_EXCEEDED,
    "preview_runtime_unavailable": RefusalKind.UNAVAILABLE,
    "preview_input_limit": RefusalKind.TOO_LARGE,
    "preview_payload_too_large": RefusalKind.TOO_LARGE,
    "preview_cancelled": RefusalKind.CLIENT_CLOSED,
    "preview_capability_disabled": RefusalKind.CONFLICT,
    "preview_plan_changed": RefusalKind.CONFLICT,
    "preview_context_changed": RefusalKind.CONFLICT,
    "preview_catalogue_changed": RefusalKind.CONFLICT,
    "preview_containment_unproven": RefusalKind.UNAVAILABLE,
}


class PreviewBusy(Refusal):
    """A preview transaction hit its lock, statement or total bound and wrote nothing."""

    def __init__(self) -> None:
        super().__init__(
            RefusalKind.UNAVAILABLE, "preview_busy", headers={**NO_STORE, "Retry-After": "1"}
        )


def _conflict(code: str) -> Refusal:
    return Refusal(RefusalKind.CONFLICT, code, headers=NO_STORE)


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
            Run.status != ARCHIVED_RUN_STATUS,
            or_(Run.experiment_id == experiment_id, reference),
        )
    )
    if found is None:
        raise NotVisible()


def _visible_instance(db: Session, model, identity: UUID, run_id: UUID) -> None:
    if db.scalar(select(model.id).where(model.id == identity, model.run_id == run_id)) is None:
        raise NotVisible()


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
) -> ScientificPreviewAttempt:
    """Take one preparation slot and record the ephemeral control row for this request.

    The trusted plan must already cover the specification's metric and output identity,
    exactly as it must for a durable recompute; refusing here saves a contained run that
    would refuse for the same reason.

    Raises:
        Refusal: 429 when the workspace or principal preparation limits are exhausted, or
            409 when the active plan is absent or does not cover this specification.
    """
    require_capability_enabled("responses")
    workspace_id = active_workspace(actor).id
    assert_live_workspace_authority(db, actor, "scientist")
    try:
        admission = admit_preparation(
            db,
            workspace_id=workspace_id,
            principal_id=actor.id,
            ttl_seconds=_POLICY.wall_deadline_seconds,
        )
    except AdmissionRefused as exc:
        fields = {key: value for key, value in exc.detail.items() if key != "code"}
        raise Refusal(RefusalKind.RATE_LIMITED, exc.code, headers=NO_STORE, **fields) from exc
    plan = active_plan(db)
    if plan is None:
        raise _conflict("preview_plan_changed")
    uncovered = plan_admission_refusal(
        plan.registration.plan,
        spec=request.spec,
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
        created_at=admission.admitted_at,
        **initiating_authority_fields(actor),
    )
    db.add(preview)
    db.flush()
    return preview


def cancel_preview(db: Session, preview_id: UUID, token: UUID):
    """Mark an unreleased preview cancelled so its child stops and publishes nothing.

    A released preview is left alone: its identity is closed and only its ephemeral
    payload may still be cleared. A preview no consumer claimed started nothing, so its
    admission finishes here; a claimed one keeps it until the consumer proves its exit.
    """
    identity = (ScientificPreviewAttempt.id == preview_id, ScientificPreviewAttempt.token == token)
    db.execute(select(ScientificPreviewAttempt.id).where(*identity).with_for_update())
    cancelled = db.execute(
        update(ScientificPreviewAttempt)
        .where(
            *identity,
            ScientificPreviewAttempt.cancel_requested_at.is_(None),
            ScientificPreviewAttempt.released_at.is_(None),
        )
        .values(cancel_requested_at=clock_time())
        .returning(ScientificPreviewAttempt.admission_id, ScientificPreviewAttempt.claimed_at)
        .execution_options(synchronize_session=False)
    ).one_or_none()
    if cancelled is not None and cancelled.claimed_at is None:
        finish_admission(db, cancelled.admission_id)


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
        HTTPException: The responses capability or the caller's live authority is gone, or
            the credential expired before publication.
        Refusal: The stored payload no longer decodes strictly.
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
        preview.payload = None
        preview.payload_bytes = None
        db.flush()
    if preview.cancel_requested_at is not None:
        return None, "preview_cancelled"
    if preview.finished_at is None or payload is None:
        return None, "preview_internal_error"
    if preview.exit_confirmed_at is None or preview.backend_pid is not None:
        return None, "preview_containment_unproven"
    if lapse(preview, database_now(db)) is not None:
        return None, "preview_deadline_exceeded"
    require_capability_enabled("responses")
    assert_live_workspace_authority(db, actor, "scientist")
    if active_workspace(actor).id != preview.workspace_id or actor.id != preview.principal_id:
        raise NotVisible()
    plan = active_plan(db, lock=True)
    if plan is None or plan.registration.id != preview.plan_registration_id:
        return None, "preview_plan_changed"
    try:
        # Strict decoding from JSON, not from the driver's dict: JSONB gives back UUIDs and
        # timestamps as strings, which a strict model rejects.
        released = ResponsePreview.model_validate_json(json.dumps(payload))
    except ValidationError as exc:
        raise preview_refusal("preview_internal_error") from exc
    assert_command_credential_current(db, actor)
    interval = rate_interval(released.snapshot.result)
    return released.model_copy(update={"rate_interval": interval}), None


def preview_refusal(code: str) -> Refusal:
    """Map a closed preview refusal to its status and safe body.

    Authority lost while the child ran is the same generic not-found the route answers
    when it finds the membership gone itself.
    """
    if code == "preview_authority_revoked":
        return NotVisible()
    if code == "preview_busy":
        return PreviewBusy()
    return Refusal(_REFUSAL_KINDS.get(code, RefusalKind.FAILED), code, headers=NO_STORE)
