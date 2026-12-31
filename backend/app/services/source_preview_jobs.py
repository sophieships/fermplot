"""Stage layout review work and release only the active workspace's unexpired results."""

import json
from time import monotonic, sleep
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.attempt_policies import FAMILY_POLICIES
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.job_status import JobState
from app.core.layout_profile import LayoutProfile
from app.core.profiled_samples import PARSER_VERSION as SAMPLE_VERSION
from app.core.profiled_table import PARSER_VERSION
from app.db.database import ScientificReadUnavailable
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import Job, SourcePreviewJob, StagedSourceFile
from app.schemas.auth import Principal
from app.schemas.source_files import SourcePreviewPending
from app.services.channel_rules import Rules, rules_document
from app.services.command_transactions import execute_bounded_command
from app.services.jobs import NewJob, enqueue_unreceipted, request_cancel, wake_on_commit
from app.services.scientific_catalog import read_catalog_epoch
from app.services.staged_source_files import visible_staged_file

SOURCE_PREVIEW = "source_preview"
VERSIONS = [PARSER_VERSION, SAMPLE_VERSION]


def preview_request(layout: LayoutProfile, timezone: str | None, rules: Rules) -> dict[str, Any]:
    return dict(
        layout_profile=layout.model_dump(mode="json"),
        timezone=timezone,
        channels=rules_document(rules),
    )


def _enqueue(db: Session, actor: Principal, file_id: UUID, body: str, reuse: bool) -> UUID:
    workspace = active_workspace(actor).id
    visible_staged_file(db, workspace, file_id, for_update=True)
    epoch = read_catalog_epoch(db)
    previous = (
        select(Job)
        .join(SourcePreviewJob, SourcePreviewJob.id == Job.id)
        .where(SourcePreviewJob.source_file_id == file_id, Job.workspace_id == workspace)
    )
    active = db.scalars(previous.where(Job.finished_at.is_(None)).with_for_update(of=Job)).all()
    # While resuming a preview, rebuilding its inspection must not cancel that preview.
    if reuse or active:
        cached = db.scalar(
            previous.where(
                SourcePreviewJob.request == body,
                SourcePreviewJob.catalog_epoch == epoch,
                Job.cancel_requested_at.is_(None),
                Job.state.in_([JobState.SUCCEEDED, JobState.QUEUED, JobState.RUNNING]),
            )
            .order_by(Job.enqueue_order.desc())
            .limit(1)
        )
        if cached is not None:
            return cached.id
    for job in active:
        request_cancel(db, job)
    old = (
        previous.with_only_columns(Job.id)
        .where(Job.finished_at.is_not(None), Job.backend_pid.is_(None))
        .order_by(Job.enqueue_order.desc())
        .offset(3)
    )
    db.execute(delete(Job).where(Job.id.in_(old)))
    job_id = enqueue_unreceipted(
        db,
        actor,
        NewJob(kind=SOURCE_PREVIEW, max_attempts=FAMILY_POLICIES[SOURCE_PREVIEW].max_attempts),
    )
    db.add(
        SourcePreviewJob(
            id=job_id,
            workspace_id=workspace,
            source_file_id=file_id,
            request=body,
            catalog_epoch=epoch,
        )
    )
    wake_on_commit(db, SOURCE_PREVIEW)
    return job_id


def _visible(
    db: Session, workspace: UUID, file_id: UUID, job_id: UUID, *, lock: bool = False
) -> tuple[Job, SourcePreviewJob]:
    visible_staged_file(db, workspace, file_id)
    statement = (
        select(Job, SourcePreviewJob)
        .join(SourcePreviewJob, SourcePreviewJob.id == Job.id)
        .where(
            Job.id == job_id,
            Job.workspace_id == workspace,
            Job.kind == SOURCE_PREVIEW,
            SourcePreviewJob.source_file_id == file_id,
        )
    )
    row = db.execute(statement.with_for_update(of=Job) if lock else statement).one_or_none()
    if row is None:
        raise NotVisible()
    return row[0], row[1]


def cancel(db: Session, actor: Principal, file_id: UUID, job_id: UUID) -> None:
    job, _ = _visible(db, active_workspace(actor).id, file_id, job_id, lock=True)
    request_cancel(db, job)


def _completed(subject: SourcePreviewJob) -> SourcePreviewJob:
    if subject.result is None:
        raise NotVisible()
    result = json.loads(subject.result)
    if "error" in result:
        detail = result["error"]
        raise Refusal(RefusalKind(result["kind"]), detail["code"], detail_fields=detail)
    return subject


def outcome(
    db: Session, workspace: UUID, file_id: UUID, job_id: UUID
) -> SourcePreviewPending | SourcePreviewJob:
    job, subject = _visible(db, workspace, file_id, job_id)
    if job.state == JobState.SUCCEEDED:
        return _completed(subject)
    if job.state == JobState.CANCELLED or job.cancel_requested_at is not None:
        raise Refusal(RefusalKind.CONFLICT, "source_preview_cancelled")
    if job.state == JobState.FAILED:
        if job.error_code == "scientific_read_unavailable":
            raise ScientificReadUnavailable()
        if job.error_code == "source_file_missing":
            raise NotVisible()
        raise Refusal(RefusalKind.UNAVAILABLE, "source_preview_failed")
    return SourcePreviewPending.model_validate({"job_id": job_id, "state": job.state})


def submit(
    db: Session,
    actor: Principal,
    row: StagedSourceFile,
    body: dict[str, Any],
    *,
    wait: float,
    reuse: bool = False,
) -> SourcePreviewPending | SourcePreviewJob:
    """Return a quick result inline, or a handle the client can poll after reloading.

    A proposal or promotion may reuse a completed preview of these immutable bytes with
    the same pinned rules, layout, zone and catalog epoch.
    """
    workspace, file_id = active_workspace(actor).id, row.id
    document = canonical_bytes(dict(body, versions=VERSIONS), ASCII_COMPACT_FINITE).decode()
    db.rollback()
    with Session(db.get_bind()) as control:
        job_id = execute_bounded_command(
            control, lambda _: _enqueue(control, actor, file_id, document, reuse)
        )
        deadline = monotonic() + wait
        delay = 0.015
        while True:
            read = outcome(control, workspace, file_id, job_id)
            if isinstance(read, SourcePreviewJob) or monotonic() >= deadline:
                return read
            control.rollback()
            sleep(delay)
            delay = min(delay * 1.6, 0.25)


def verified_result(
    db: Session, actor: Principal, row: StagedSourceFile, body: dict[str, Any]
) -> SourcePreviewJob:
    result = submit(db, actor, row, body, wait=20, reuse=True)
    if isinstance(result, SourcePreviewPending):
        raise Refusal(
            RefusalKind.UNAVAILABLE, "source_preview_pending", headers={"Retry-After": "2"}
        )
    return result
