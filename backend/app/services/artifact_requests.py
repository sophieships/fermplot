"""Durable control for materialization that cannot be prepared inside a command.

The request stores the exact intended definition, the version it may publish to and the
head the caller observed. Preparation happens in a claimed attempt outside every write
transaction; publication reauthorizes, re-fences the input vector and installs the head
only when the request, the version and the observed head are all still the current ones.
A completion that arrives after a newer head exists installs nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, workspace_not_found
from app.models.domain import (
    Artifact,
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ArtifactVersion,
    AuditAction,
    TargetType,
)
from app.schemas.artifacts import (
    ArtifactRequestPage,
    ArtifactRequestRead,
    ArtifactSpec,
)
from app.schemas.auth import Principal
from app.services import artifacts as artifact_service
from app.services.artifact_canonical import canonical_digest, definition_digest
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.initiating_authority import initiating_authority_fields

NO_STORE = {"Cache-Control": "private, no-store"}
LIVE_STATES = ("queued", "running")


def _request_read(row: ArtifactMaterializationRequest) -> ArtifactRequestRead:
    return ArtifactRequestRead(
        id=row.id,
        artifact_id=row.artifact_id,
        target_version_id=row.target_version_id,
        kind=row.kind,
        state=row.state,
        failure_code=row.failure_code,
        attempt_count=row.attempt_count,
        materialization_id=row.materialization_id,
        control_revision=row.control_revision,
        cancel_requested_at=row.cancel_requested_at,
        created_at=row.created_at,
        finished_at=row.finished_at,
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
    # The live-request index is partial, so two enqueues for one version would both see
    # no live request and the loser's insert would raise. Serializing on the version row
    # makes the second caller read the first caller's committed request and refuse.
    db.execute(select(ArtifactVersion.id).where(ArtifactVersion.id == version.id).with_for_update())
    live = db.scalar(
        select(ArtifactMaterializationRequest.id).where(
            ArtifactMaterializationRequest.target_version_id == version.id,
            ArtifactMaterializationRequest.state.in_(LIVE_STATES),
        )
    )
    if live is not None:
        raise HTTPException(
            409, detail={"code": "artifact_materialization_in_flight"}, headers=NO_STORE
        )
    request = ArtifactMaterializationRequest(
        id=uuid4(),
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
            }
        ),
        intent={"schema_version": 1, "spec": spec.model_dump(mode="json")},
        receipt_id=context.receipt_id,
        state="queued",
        attempt_count=0,
        control_revision=1,
        **authority,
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
        record_revision=request.control_revision,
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
        raise workspace_not_found("Materialization request not found")
    return row


def read_request(db: Session, actor: Principal, request_id: UUID) -> ArtifactRequestRead:
    """Read one durable materialization request after its owning artifact is authorized."""
    workspace_id = active_workspace(actor).id
    row = visible_request(db, workspace_id, request_id)
    artifact_service.visible_artifact(db, workspace_id, row.artifact_id)
    return _request_read(row)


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
        statement = statement.where(ArtifactMaterializationRequest.state == state)
    if cursor is not None:
        moment, identity = artifact_service.decode_cursor(scope, cursor)
        statement = statement.where(
            tuple_(
                ArtifactMaterializationRequest.created_at, ArtifactMaterializationRequest.id
            )
            < tuple_(moment, identity)
        )
    rows = list(
        db.scalars(
            statement.order_by(
                ArtifactMaterializationRequest.created_at.desc(),
                ArtifactMaterializationRequest.id.desc(),
            ).limit(limit + 1)
        ).all()
    )
    page, more = rows[:limit], len(rows) > limit
    return ArtifactRequestPage(
        items=[_request_read(row) for row in page],
        next_cursor=(
            artifact_service.encode_cursor(scope, page[-1].created_at, page[-1].id)
            if more and page
            else None
        ),
    )


def cancel_request(db: Session, context: CommandContext, request_id: UUID) -> CommandResult:
    """Record cancellation; a queued request ends here, a running attempt publishes nothing."""
    row = db.scalar(
        select(ArtifactMaterializationRequest)
        .where(
            ArtifactMaterializationRequest.id == request_id,
            ArtifactMaterializationRequest.workspace_id == context.workspace_id,
        )
        .with_for_update()
    )
    if row is None:
        raise workspace_not_found("Materialization request not found")
    if row.finished_at is not None:
        raise HTTPException(
            409, detail={"code": "artifact_request_terminal"}, headers=NO_STORE
        )
    now = datetime.now(timezone.utc)
    if row.cancel_requested_at is None:
        row.cancel_requested_at = now
    if row.state == "queued":
        row.state = "cancelled"
        row.finished_at = now
    row.control_revision += 1
    # The unreleased attempt carries the cancellation too, so the watchdog selects it at
    # once instead of waiting for its lease to run out.
    attempt = db.execute(
        select(ArtifactMaterializationAttempt)
        .where(
            ArtifactMaterializationAttempt.request_id == row.id,
            ArtifactMaterializationAttempt.released_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if attempt is not None and attempt.cancel_requested_at is None:
        attempt.cancel_requested_at = now
    db.flush()
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.ARTIFACT_REQUEST,
        target_id=str(row.id),
        after={"state": row.state, "cancel_requested_at": row.cancel_requested_at.isoformat()},
        workspace_id=context.workspace_id,
        idempotency_key=context.request.idempotency_key,
        strict=True,
    )
    return CommandResult(
        status_code=200,
        result_kind="artifact_request",
        result_id=row.id,
        record_revision=row.control_revision,
        context_revision=None,
    )
