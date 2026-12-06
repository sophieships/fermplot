"""Response previews as a job kind: its body and its publication under the lease fence.

The body rereads the subject row, restores and rechecks the initiating authority, and
runs the streaming evaluator core the durable path uses, in a read-only scientific
snapshot whose backend it registers on the job so the reaper can end it. It writes no
domain row. Publication is one transaction that stores the payload on the subject row
and ends the job ``succeeded``; a claim whose lease was lost or ran out, or whose job
was cancelled, stores nothing.

The preparation slot is taken when the route admits the request and is charged to the
job, so it is freed in the transaction that frees the job's slot.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable
from pathlib import Path
from time import monotonic
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import assert_live_workspace_authority
from app.core.capabilities import configured_capabilities, require_capability_enabled
from app.core.clock import database_now
from app.core.digests import ASCII_COMPACT_FINITE, canonical_digest
from app.core.job_status import JobRefusal, JobState
from app.core.response_job_status import PREVIEW_JOB_KIND
from app.db.database import DATABASE_URL
from app.db.transaction_budget import TransactionBudgetExceeded
from app.kernel.database_waits import is_bounded_wait_error
from app.models.domain import Experiment, Job, PreviewJob
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.response_input_discovery import ResponseInputStudy
from app.schemas.response_preview import ResponsePreview, ResponsePreviewRequest
from app.schemas.retained_inputs import ScalarSnapshotContext, ScalarSourceEvidence
from app.services.command_transactions import CommandBusyError
from app.services.initiating_authority import initiating_actor
from app.services.pilot_catalogue_plans import active_plan, registered_plan
from app.services.response_preview import request_digest
from app.services.retained_execution import prepare_scalar_preview
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_admission import release_job
from app.services.scientific_catalog import CatalogueEpochChanged
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers import job_queue
from app.workers.attempt_updates import bound_control_session, control_engine
from app.workers.job_backends import ClaimGuard
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused, transact

logger = logging.getLogger(__name__)
BACKEND_APPLICATION_PREFIX = "fermplot-response-preview"
PREVIEW_STORAGE_REFUSALS = {
    "retained_observation_limit": "preview_input_limit",
    "retained_snapshot_timeout": "preview_deadline_exceeded",
    "retained_context_limit": "preview_payload_too_large",
    "retained_record_limit": "preview_payload_too_large",
    "retained_source_limit": "preview_payload_too_large",
    "retained_catalogue_unapproved": "preview_catalogue_changed",
}


def storage_refusal_code(error: RetainedStorageError) -> str:
    """Map a shared-core storage refusal onto its closed preview code."""
    return PREVIEW_STORAGE_REFUSALS.get(str(error), "preview_internal_error")


def _input_digest(selected_count: int, sources: Iterable[ScalarSourceEvidence]) -> str:
    return canonical_digest(
        {
            "selected_count": selected_count,
            "sources": [item.model_dump(mode="json") for item in sources],
        },
        ASCII_COMPACT_FINITE,
    )


def _context_digest(context: ScalarSnapshotContext) -> str:
    return canonical_digest(context.model_dump(mode="json"), ASCII_COMPACT_FINITE)


def _study(db: Session, preview: PreviewJob) -> ResponseInputStudy:
    row = db.execute(
        select(Experiment.id, Experiment.record_revision, Experiment.context_revision).where(
            Experiment.id == preview.experiment_id, Experiment.workspace_id == preview.workspace_id
        )
    ).one_or_none()
    if row is None:
        raise JobRefused("preview_context_changed")
    return ResponseInputStudy(
        experiment_id=row.id,
        record_revision=str(row.record_revision),
        context_revision=str(row.context_revision),
    )


def _resolve(
    control: Engine, claim: JobClaim
) -> tuple[
    Principal,
    ResponsePreviewRequest,
    PilotCataloguePlan,
    UUID,
    ResponseInputStudy,
    str,
    float,
]:
    """Recheck the lease, the caller's deadline, live authority, capability and plan."""
    with Session(control) as db:
        bound_control_session(db)
        job = db.get(Job, claim.job_id)
        if job is None or job.lease_token != claim.token:
            raise JobRefused(JobRefusal.LEASE_LOST)
        if job.cancel_requested_at is not None:
            raise JobRefused(JobRefusal.CANCELLED)
        preview = db.get(PreviewJob, claim.job_id)
        if preview is None:
            raise JobRefused("preview_context_changed")
        remaining = (preview.deadline_at - database_now(db)).total_seconds()
        if remaining <= 0:
            raise JobRefused("preview_deadline_exceeded")
        deadline = monotonic() + remaining
        actor = initiating_actor(db, job)
        assert_live_workspace_authority(db, actor, "scientist")
        require_capability_enabled("responses")
        request = ResponsePreviewRequest.model_validate(preview.request)
        if request_digest(request) != preview.request_digest:
            raise JobRefused("preview_context_changed")
        plan = active_plan(db)
        if plan is None or plan.registration.id != preview.plan_registration_id:
            raise JobRefused("preview_plan_changed")
        catalogue_plan = registered_plan(plan.registration)
        registration_id = plan.registration.id
        study = _study(db, preview)
        spec_digest = preview.spec_digest
        db.rollback()
    return actor, request, catalogue_plan, registration_id, study, spec_digest, deadline


def publish_preview(db: Session, claim: JobClaim, preview: ResponsePreview) -> None:
    """Store the payload and end the job ``succeeded``, in the caller's one transaction.

    Raises:
        JobRefused: The lease is lost or has run out, a deadline has passed, cancellation
            was requested or the subject row is gone. The caller rolls back, so nothing
            is stored.
    """
    payload = preview.model_dump(mode="json")
    payload_bytes = len(preview.model_dump_json().encode())
    job_queue.publishable(db, claim)
    subject = db.execute(
        select(PreviewJob).where(PreviewJob.id == claim.job_id).with_for_update()
    ).scalar_one_or_none()
    if subject is None:
        raise JobRefused("preview_context_changed")
    if subject.deadline_at <= database_now(db):
        raise JobRefused("preview_deadline_exceeded")
    subject.payload = payload
    subject.payload_bytes = payload_bytes
    db.flush()
    if job_queue.finish(db, claim, JobState.SUCCEEDED) is None:
        raise JobRefused(JobRefusal.LEASE_LOST)


def _evaluate(
    claim: JobClaim,
    control: Engine,
    science: Engine,
    *,
    storage_root: Path,
    stop: threading.Event,
    wall_deadline_monotonic: float,
) -> None:
    actor, request, catalogue_plan, registration_id, study, spec_digest, deadline = _resolve(
        control, claim
    )
    deadline = min(deadline, wall_deadline_monotonic)
    guard = ClaimGuard(
        control,
        claim,
        stop=stop,
        wall_deadline_monotonic=deadline,
        application_prefix=BACKEND_APPLICATION_PREFIX,
    )
    guard.check_active()
    context, sources = prepare_scalar_preview(
        science,
        actor,
        request.run_id,
        request.spec,
        guard,
        catalogue_plan=catalogue_plan,
        storage_root=storage_root,
        deadline_monotonic=deadline,
    )
    guard.check_active()
    preview = ResponsePreview(
        study=study,
        spec_digest=spec_digest,
        plan_registration_id=registration_id,
        input_digest=_input_digest(context.selected_count, sources),
        context_digest=_context_digest(context),
        snapshot=context,
        sources=sources,
    )
    transact(control, lambda db: publish_preview(db, claim, preview))


def run_attempt(
    claim: JobClaim,
    *,
    stop: threading.Event,
    wall_deadline_monotonic: float,
    database_url: str = DATABASE_URL,
    storage_root: Path | None = None,
) -> None:
    """Evaluate and publish one claimed preview inside its caller's deadline.

    ``storage_root`` defaults to the configured upload directory.

    Raises:
        JobRefused: Nothing was stored; ``code`` is a preview code or a queue refusal.
    """
    control = control_engine(database_url, f"fermplot-preview-control:{claim.token}")
    science = control_engine(database_url, f"fermplot-preview:{claim.token}")
    try:
        _evaluate(
            claim,
            control,
            science,
            storage_root=storage_root or resolve_upload_storage_dir(),
            stop=stop,
            wall_deadline_monotonic=wall_deadline_monotonic,
        )
    except JobRefused:
        raise
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        raise JobRefused(
            "preview_capability_disabled"
            if detail.get("code") == "capability_unavailable"
            else "preview_authority_revoked"
        ) from exc
    except CatalogueEpochChanged as exc:
        raise JobRefused("preview_plan_changed") from exc
    except RetainedStorageError as exc:
        code = storage_refusal_code(exc)
        if code == "preview_internal_error":
            logger.warning("Preview %s refused by retained storage: %s", claim.job_id, exc)
        raise JobRefused(code) from exc
    except TransactionBudgetExceeded as exc:
        raise JobRefused("preview_deadline_exceeded") from exc
    except CommandBusyError as exc:
        raise JobRefused("preview_busy") from exc
    except DBAPIError as exc:
        if is_bounded_wait_error(exc):
            raise JobRefused("preview_busy") from exc
        logger.exception("Preview %s failed in the database", claim.job_id)
        raise JobRefused("preview_internal_error") from exc
    except Exception as exc:
        logger.exception("Preview %s failed", claim.job_id)
        raise JobRefused("preview_internal_error") from exc
    finally:
        science.dispose()
        control.dispose()


def _enabled() -> bool:
    return configured_capabilities()["responses"]


PREVIEW_KIND = register_kind(
    JobKind(
        name=PREVIEW_JOB_KIND,
        body=run_attempt,
        policy=FAMILY_POLICIES["preview"],
        release=release_job,
        poll_seconds=0.2,
        poll_setting="PREVIEW_JOB_POLL_SECONDS",
        enabled=_enabled,
        finishes_on_stop=True,
    )
)
