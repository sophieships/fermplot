"""Admission, nested visibility, outcome and fenced release of response preview jobs."""

import json
from collections.abc import Callable
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth import (
    active_workspace,
    assert_live_workspace_authority,
)
from app.core.attempt_policies import PREVIEW_POLICY
from app.core.clock import database_now
from app.core.job_status import JobRefusal, JobState
from app.core.response_job_status import PREVIEW_JOB_KIND
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Acquisition,
    Job,
    PreviewJob,
    ProcessPhase,
    Run,
    RunEvent,
)
from app.schemas.auth import Principal
from app.schemas.balance_specs import spec_inputs
from app.schemas.experiment_responses import ResponseSpec
from app.schemas.rate_interval import rate_interval
from app.schemas.response_preview import (
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.schemas.scientific_specs import dimensionless_pointer, event_selectors
from app.services.balance.retained import ResponsePlanAdmission
from app.services.cohort import active_cohort_runs
from app.services.experiment_responses import canonical_spec_digest, event_window_authoring_issue
from app.services.experiments import visible_experiment
from app.services.jobs import NewJob, enqueue_unreceipted, request_cancel, visible_job
from app.services.pilot_catalogue_plans import approval_refusal
from app.services.pilot_plan_selection import ActivePlan, active_plan
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_admission import AdmissionRefused, admit_preparation, release_job
from app.services.scientific_catalog import locked_catalog_epoch, read_catalog_epoch

_POLICY = PREVIEW_POLICY
_STORAGE_REFUSALS = {
    "retained_observation_limit": "preview_input_limit",
    "retained_snapshot_timeout": "preview_deadline_exceeded",
    "retained_context_limit": "preview_payload_too_large",
    "retained_record_limit": "preview_payload_too_large",
    "retained_source_limit": "preview_payload_too_large",
    "retained_catalogue_unapproved": "preview_catalogue_changed",
    "retained_balance_basis_missing": "preview_catalogue_changed",
    "retained_balance_metric_pins": "preview_context_changed",
    "retained_balance_convention": "preview_plan_changed",
    "retained_metric_unapproved": "preview_plan_changed",
}
_REFUSAL_KINDS = {
    "preview_deadline_exceeded": RefusalKind.DEADLINE_EXCEEDED,
    "preview_runtime_unavailable": RefusalKind.UNAVAILABLE,
    "preview_input_limit": RefusalKind.TOO_LARGE,
    "preview_payload_too_large": RefusalKind.TOO_LARGE,
    "preview_cancelled": RefusalKind.CLIENT_CLOSED,
    "pilot_plan_inactive": RefusalKind.CONFLICT,
    "preview_plan_changed": RefusalKind.CONFLICT,
    "preview_context_changed": RefusalKind.CONFLICT,
    "preview_catalogue_changed": RefusalKind.CONFLICT,
}
_JOB_OUTCOMES = {
    JobState.SUCCEEDED: "prepared",
    JobState.CANCELLED: "preview_cancelled",
    JobRefusal.DEADLINE_EXCEEDED: "preview_deadline_exceeded",
    JobRefusal.LEASE_EXPIRED: "preview_runtime_unavailable",
    JobRefusal.LEASE_LOST: "preview_runtime_unavailable",
    "internal_error": "preview_internal_error",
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
    found = db.scalar(active_cohort_runs(workspace_id, experiment_id).where(Run.id == run_id))
    if found is None:
        raise NotVisible()


def _visible_instance(
    db: Session,
    model: type[Acquisition | ProcessPhase | RunEvent],
    identity: UUID,
    run_id: UUID,
) -> None:
    if db.scalar(select(model.id).where(model.id == identity, model.run_id == run_id)) is None:
        raise NotVisible()


def check_preview_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, run_id: UUID, spec: ResponseSpec
) -> None:
    """Hide every foreign study, run and bound acquisition, phase or event before role checks.

    Each explicit binding names a run, so every bound run is resolved in this study and
    workspace before its instance is looked up. Checking only the requested run would let
    a caller probe another workspace's acquisition, phase and event identities.
    """
    visible_experiment(db, workspace_id, experiment_id)
    _visible_run(db, workspace_id, experiment_id, run_id)
    check_bound_instances(
        db, spec, lambda bound: _visible_run(db, workspace_id, experiment_id, bound)
    )


def check_bound_instances(
    db: Session, spec: ResponseSpec, check_run: Callable[[UUID], None]
) -> None:
    inputs = (spec.input,) if spec.schema_version == 1 else spec_inputs(spec).values()
    if spec.schema_version == 1 and spec.formula and spec.formula.right:
        check_bound_instances(db, spec.formula.right.specification(), check_run)
    for given in inputs:
        acquisitions = given.acquisition_selection
        if acquisitions.policy == "explicit_per_run:v1":
            for binding in acquisitions.bindings:
                check_run(binding.run_id)
                _visible_instance(db, Acquisition, binding.acquisition_id, binding.run_id)
    window = spec.selection.window
    if window.kind == "phase" and window.phase.policy == "explicit_per_run:v1":
        for binding in window.phase.bindings:
            check_run(binding.run_id)
            _visible_instance(db, ProcessPhase, binding.phase_id, binding.run_id)
    for _, selector in event_selectors(window):
        if selector.policy == "explicit_per_run:v1":
            for binding in selector.bindings:
                check_run(binding.run_id)
                _visible_instance(db, RunEvent, binding.event_id, binding.run_id)


def request_digest(request: ResponsePreviewRequest) -> str:
    """Return the canonical digest of the whole accepted preview request."""
    return canonical_spec_digest(request.model_dump(mode="json"))


def check_preview_plan(
    db: Session, plan: ActivePlan, epoch: int, spec: ResponseSpec
) -> ResponsePlanAdmission:
    """Apply the same input, partner and output checks as a saved response."""
    admission = ResponsePlanAdmission(db, plan.registration, epoch, strict=True)
    if issue := admission.spec_refusal(spec):
        fields = (
            {"metric_code": admission.missing_code} if admission.missing_code is not None else {}
        )
        raise Refusal(RefusalKind.CONFLICT, issue[0], headers=NO_STORE, detail_fields=fields)
    return admission


def admit_preview(
    db: Session,
    actor: Principal,
    experiment_id: UUID,
    request: ResponsePreviewRequest,
) -> PreviewJob:
    """Take one preparation slot and enqueue the preview job, with no receipt, for this request.

    The trusted plan must be current and cover the specification's metric and output
    identity. The admission is charged to the job, so the job's release frees it.

    Raises:
        Refusal: 422 when the specification declares a dimensionless identity, 429 when
            the workspace or principal preparation limits are exhausted, or 409 when the
            active plan is absent, is stale or does not cover this specification.
    """
    workspace_id = active_workspace(actor).id
    pointer = dimensionless_pointer(request.spec)
    if pointer is not None:
        raise Refusal(
            RefusalKind.INVALID,
            "dimensionless_unsupported",
            headers=NO_STORE,
            pointer=f"/spec{pointer}",
        )
    issue = event_window_authoring_issue(db, workspace_id, request.spec, "/spec")
    if issue is not None:
        code = issue.pop("code")
        raise Refusal(RefusalKind.INVALID, code, headers=NO_STORE, detail_fields=issue)
    try:
        admission = admit_preparation(
            db,
            workspace_id=workspace_id,
            principal_id=actor.id,
            ttl_seconds=_POLICY.wall_deadline_seconds,
        )
    except AdmissionRefused as exc:
        raise Refusal(
            RefusalKind.RATE_LIMITED,
            exc.code,
            headers=NO_STORE,
            scope=exc.detail["scope"],
            limit=exc.detail["limit"],
        ) from exc
    plan = active_plan(db)
    if plan is None:
        raise approval_refusal(db, request.spec.input.metric_id, "pilot_plan_inactive")
    epoch = read_catalog_epoch(db)
    check_preview_plan(db, plan, epoch, request.spec)
    job_id = enqueue_unreceipted(
        db, actor, NewJob(kind=PREVIEW_JOB_KIND, max_attempts=_POLICY.max_attempts)
    )
    admission.job_id = job_id
    preview = PreviewJob(
        id=job_id,
        workspace_id=workspace_id,
        experiment_id=experiment_id,
        run_id=request.run_id,
        request=request.model_dump(mode="json"),
        request_digest=request_digest(request),
        spec_digest=canonical_spec_digest(request.spec.model_dump(mode="json")),
        plan_registration_id=plan.registration.id,
        deadline_at=admission.expires_at,
    )
    db.add(preview)
    db.flush()
    if locked_catalog_epoch(db) != epoch:
        raise _conflict("preview_catalogue_changed")
    return preview


def cancel_preview(db: Session, workspace_id: UUID, job_id: UUID) -> bool:
    """Request the preview job's cancellation, so its body stops and publishes nothing.

    A job no loop claimed started nothing, so its admission finishes here; a claimed one
    keeps it until its loop frees the job's slot. A payload already published is cleared:
    the caller that cancels never receives it. A job the sweep already removed needs
    nothing. Returns whether a loop had claimed the job.
    """
    try:
        job = visible_job(db, workspace_id, job_id, lock=True)
    except NotVisible:
        return False
    request_cancel(db, job)
    claimed = job.attempt_count > 0
    if job.state == JobState.CANCELLED and not claimed:
        release_job(db, job)
    db.execute(
        update(PreviewJob)
        .where(PreviewJob.id == job.id, PreviewJob.payload.is_not(None))
        .values(payload=None, payload_bytes=None)
        .execution_options(synchronize_session=False)
    )
    return claimed


def preview_outcome(db: Session, workspace_id: UUID, job_id: UUID) -> str | None:
    """Return ``prepared`` or the closed reason the preview job ended with, or None while live.

    A failure code the queue or the loop gave the job maps onto its preview code; a
    preview code the body gave it passes through. A job already swept also gives None:
    the sweep waits a minute past the caller's deadline, so the route's own deadline
    answers.
    """
    job = db.execute(
        select(Job.state, Job.error_code).where(
            Job.id == job_id, Job.workspace_id == workspace_id, Job.kind == PREVIEW_JOB_KIND
        )
    ).one_or_none()
    if job is None or job.state in (JobState.QUEUED, JobState.RUNNING):
        return None
    reason = job.error_code if job.state == JobState.FAILED else job.state
    if reason.startswith("preview_"):
        return reason
    return _JOB_OUTCOMES.get(reason, "preview_internal_error")


def release_preview_payload(
    db: Session, actor: Principal, job_id: UUID
) -> tuple[ResponsePreview, None] | tuple[None, str]:
    """Hand a succeeded preview's payload to its caller once, or name why it is withheld.

    The payload is cleared whether or not it is handed over, so a revoked, expired or
    replanned request can never receive private scientific output on a later read. A row
    with nothing left to clear is not written at all.
    Output of a job that still has a backend registered is withheld: that backend may
    still be reading, and its result is not evidence.

    Raises:
        HTTPException: The caller's live authority is gone or the credential expired.
        NotVisible: The caller is not the principal that asked, in its workspace.
        Refusal: The active plan's catalogue approval is stale or the payload cannot be decoded.
    """
    preview = db.execute(
        select(PreviewJob).where(PreviewJob.id == job_id).with_for_update()
    ).scalar_one_or_none()
    job = db.execute(
        select(Job).where(Job.id == job_id).execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if preview is None or job is None:
        return None, "preview_internal_error"
    payload = preview.payload
    if payload is not None:
        preview.payload = None
        preview.payload_bytes = None
        db.flush()
    if job.cancel_requested_at is not None:
        return None, "preview_cancelled"
    if job.state != JobState.SUCCEEDED or job.backend_pid is not None or payload is None:
        return None, "preview_internal_error"
    if preview.deadline_at <= database_now(db):
        return None, "preview_deadline_exceeded"
    assert_live_workspace_authority(db, actor, "scientist")
    if active_workspace(actor).id != preview.workspace_id or actor.id != job.principal_id:
        raise NotVisible()
    plan = active_plan(db, lock=True)
    if plan is None or plan.registration.id != preview.plan_registration_id:
        return None, "preview_plan_changed"
    epoch = read_catalog_epoch(db)
    check_preview_plan(db, plan, epoch, ResponsePreviewRequest.model_validate(preview.request).spec)
    try:
        # Strict decoding from JSON, not from the driver's dict: JSONB gives back UUIDs and
        # timestamps as strings, which a strict model rejects.
        released = ResponsePreview.model_validate_json(json.dumps(payload))
    except ValidationError as exc:
        raise preview_refusal("preview_internal_error") from exc
    if locked_catalog_epoch(db) != epoch:
        return None, "preview_catalogue_changed"
    interval = rate_interval(released.snapshot.result)
    return released.model_copy(update={"rate_interval": interval}), None


def storage_refusal_code(error: RetainedStorageError) -> str:
    """Return the public preview code for a retained storage refusal."""
    return _STORAGE_REFUSALS.get(error.code, "preview_internal_error")


def preview_refusal(code: str) -> Refusal:
    """Map a closed preview refusal to its status and safe body.

    Authority lost while the preview ran is the same generic not-found the route answers
    when it finds the membership gone itself.
    """
    if code == "preview_authority_revoked":
        return NotVisible()
    if code == "preview_busy":
        return PreviewBusy()
    return Refusal(_REFUSAL_KINDS.get(code, RefusalKind.FAILED), code, headers=NO_STORE)
