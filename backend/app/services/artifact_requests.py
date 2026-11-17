"""Durable control for materialization that cannot be prepared inside a command.

The request stores the exact intended definition, the version it may publish to and the
head the caller observed, and is the subject row of a job of kind
``MATERIALIZATION_KIND``. Preparation happens in a claim of that job outside every write
transaction; publication reauthorizes, re-fences the input vector and installs the head
only when the request, the version and the observed head are all still the current ones.
A completion that arrives after a newer head exists installs nothing.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import active_workspace, workspace_not_found
from app.core.job_status import JOB_TERMINAL
from app.core.listing import keyset_page
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Artifact,
    ArtifactMaterializationRequest,
    ArtifactVersion,
    AuditAction,
    Job,
    TargetType,
)
from app.schemas.artifacts import (
    ArtifactRequestPage,
    ArtifactRequestRead,
    ArtifactSpec,
)
from app.schemas.auth import Principal
from app.services import artifacts as artifact_service
from app.core.digests import ARTIFACT_V1, canonical_digest, definition_digest
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.initiating_authority import initiating_authority_fields
from app.services.jobs import JobAlreadyLive, NewJob, enqueue, request_cancel, visible_job

MATERIALIZATION_KIND = "artifact_materialization"


def public_revision(job: Job) -> int:
    """Return the revision clients see, which counts the request's creation as one."""
    return job.control_revision + 1


def _request_read(row: ArtifactMaterializationRequest, job: Job) -> ArtifactRequestRead:
    return ArtifactRequestRead(
        id=row.id,
        artifact_id=row.artifact_id,
        target_version_id=row.target_version_id,
        kind=row.kind,
        state=job.state,
        failure_code=job.error_code,
        attempt_count=job.attempt_count,
        materialization_id=row.materialization_id,
        control_revision=public_revision(job),
        cancel_requested_at=job.cancel_requested_at,
        created_at=row.created_at,
        finished_at=job.finished_at,
    )


def _next_version_number(db: Session, artifact_id: UUID) -> int:
    highest = db.scalar(
        select(func.max(ArtifactVersion.version_number)).where(
            ArtifactVersion.artifact_id == artifact_id
        )
    )
    return (highest or 0) + 1


def enqueue_request(
    db: Session,
    context: CommandContext,
    *,
    spec: ArtifactSpec,
    artifact: Artifact | None,
    version: ArtifactVersion | None = None,
) -> CommandResult:
    """Record the intended definition and queue its preparation without preparing it.

    A create also inserts the artifact and its first definition, so the request's target
    version exists before any attempt can claim it. A refresh reuses the head definition;
    a new version inserts one but leaves the head where it is until publication.
    """
    authority = initiating_authority_fields(context.actor)
    version_id = uuid4()
    if artifact is None:
        artifact = Artifact(
            id=uuid4(),
            workspace_id=context.workspace_id,
            kind=spec.kind,
            title=spec.title,
            state="active",
            record_revision=1,
            version_count=1,
            head_version_id=version_id,
            **authority,
        )
        db.add(artifact)
        db.flush()
    if version is None:
        version = ArtifactVersion(
            id=version_id,
            artifact_id=artifact.id,
            workspace_id=context.workspace_id,
            kind=spec.kind,
            version_number=_next_version_number(db, artifact.id),
            title=spec.title,
            spec_schema_version=1,
            spec=spec.model_dump(mode="json"),
            definition_hash=definition_digest(
                kind=spec.kind, title=spec.title, spec=spec.model_dump(mode="json")
            ),
            **authority,
        )
        db.add(version)
        if artifact.head_version_id != version.id:
            artifact.version_count += 1
            artifact.record_revision += 1
        db.flush()
    job = NewJob(
        kind=MATERIALIZATION_KIND,
        max_attempts=FAMILY_POLICIES["artifact"].max_attempts,
        dedupe_key=str(version.id),
    )
    try:
        enqueue(db, context, job)
    except JobAlreadyLive as live:
        raise HTTPException(
            409, detail={"code": "artifact_materialization_in_flight"}, headers=NO_STORE
        ) from live
    request = ArtifactMaterializationRequest(
        id=job.id,
        workspace_id=context.workspace_id,
        artifact_id=artifact.id,
        target_version_id=version.id,
        expected_head_materialization_id=artifact.head_materialization_id,
        kind=spec.kind,
        request_digest=canonical_digest(
            {
                "artifact_id": str(artifact.id),
                "version_id": str(version.id),
                "spec": spec.model_dump(mode="json"),
            },
            ARTIFACT_V1,
        ),
        intent={"schema_version": 1, "spec": spec.model_dump(mode="json")},
    )
    db.add(request)
    db.flush()
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.ARTIFACT_REQUEST,
        target_id=str(request.id),
        after={
            "artifact_id": str(artifact.id),
            "target_version_id": str(version.id),
            "kind": spec.kind,
        },
        workspace_id=context.workspace_id,
        idempotency_key=context.request.idempotency_key,
        strict=True,
    )
    return CommandResult(
        status_code=202,
        result_kind="artifact_request",
        result_id=request.id,
        record_revision=1,
        context_revision=None,
    )


def visible_request(
    db: Session, workspace_id: UUID, request_id: UUID
) -> ArtifactMaterializationRequest:
    """Return one materialization request this workspace owns, or a generic not-found.

    Raises:
        HTTPException: The request is hidden, foreign or absent (404).
    """
    row = db.scalar(
        select(ArtifactMaterializationRequest).where(
            ArtifactMaterializationRequest.id == request_id,
            ArtifactMaterializationRequest.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise workspace_not_found()
    return row


def read_request(db: Session, actor: Principal, request_id: UUID) -> ArtifactRequestRead:
    """Read one durable materialization request after its owning artifact is authorized."""
    workspace_id = active_workspace(actor).id
    row = visible_request(db, workspace_id, request_id)
    artifact_service.visible_artifact(db, workspace_id, row.artifact_id)
    return _request_read(row, visible_job(db, workspace_id, row.id))


def read_requests(
    db: Session,
    actor: Principal,
    *,
    artifact_id: UUID | None,
    state: str | None,
    limit: int,
    cursor: str | None,
) -> ArtifactRequestPage:
    """List this workspace's materialization requests newest first behind a scoped cursor."""
    workspace_id = active_workspace(actor).id
    if artifact_id is not None:
        artifact_service.visible_artifact(db, workspace_id, artifact_id)
    scope = f"artifact-requests:{workspace_id}:{artifact_id or 'all'}:{state or 'all'}"
    statement = select(ArtifactMaterializationRequest).where(
        ArtifactMaterializationRequest.workspace_id == workspace_id
    )
    if artifact_id is not None:
        statement = statement.where(ArtifactMaterializationRequest.artifact_id == artifact_id)
    if state is not None:
        statement = statement.join(Job, Job.id == ArtifactMaterializationRequest.id).where(
            Job.state == state
        )
    page, next_cursor = keyset_page(
        db,
        statement,
        scope=scope,
        cursor=cursor,
        limit=limit,
        moment=ArtifactMaterializationRequest.created_at,
        identity=ArtifactMaterializationRequest.id,
    )
    jobs = {
        job.id: job
        for job in db.scalars(select(Job).where(Job.id.in_([row.id for row in page])))
    }
    return ArtifactRequestPage(
        items=[_request_read(row, jobs[row.id]) for row in page], next_cursor=next_cursor
    )


def cancel_request(db: Session, context: CommandContext, request_id: UUID) -> CommandResult:
    """Record cancellation; a queued request ends here, a running claim publishes nothing."""
    visible_request(db, context.workspace_id, request_id)
    if JOB_TERMINAL.holds(visible_job(db, context.workspace_id, request_id, lock=True).state):
        raise HTTPException(
            409, detail={"code": "artifact_request_terminal"}, headers=NO_STORE
        )
    job = request_cancel(db, context.workspace_id, request_id)
    requested_at = job.cancel_requested_at
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.ARTIFACT_REQUEST,
        target_id=str(job.id),
        after={
            "state": job.state,
            "cancel_requested_at": requested_at.isoformat() if requested_at else None,
        },
        workspace_id=context.workspace_id,
        idempotency_key=context.request.idempotency_key,
        strict=True,
    )
    return CommandResult(
        status_code=200,
        result_kind="artifact_request",
        result_id=job.id,
        record_revision=public_revision(job),
        context_revision=None,
    )
