"""Bounded contained preview of an unsaved response specification against one run."""

from datetime import datetime, timezone
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_scientist,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.response_preview import (
    PREVIEW_REQUEST_BYTES,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.services.response_preview import (
    admit_preview,
    cancel_preview,
    check_preview_visibility,
    preview_refusal,
    preview_terminal_reason,
    release_preview_payload,
)
from app.services.scientific_admission import AdmissionRefused

NO_STORE = "private, no-store"
POLL_SECONDS = 0.05


class PreviewRoute(APIRoute):
    """Bound the request to 64 KiB before parsing and keep every outcome out of caches."""

    def get_route_handler(self):
        """Refuse an oversized body, then mark the response and its refusals no-store."""
        handler = super().get_route_handler()

        async def bounded_handler(request: Request):
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > PREVIEW_REQUEST_BYTES:
                    raise HTTPException(
                        413,
                        detail={"code": "preview_request_too_large"},
                        headers={"Cache-Control": NO_STORE},
                    )
                chunks.append(chunk)
            request._body = b"".join(chunks)
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(
                    422,
                    detail={"code": "preview_validation_failed"},
                    headers={"Cache-Control": NO_STORE},
                ) from exc
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": NO_STORE}
                raise
            response.headers["Cache-Control"] = NO_STORE
            return response

        return bounded_handler


router = APIRouter(route_class=PreviewRoute)


def _preview_visibility(
    experiment_id: UUID,
    body: ResponsePreviewRequest,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_preview_visibility(
        db, active_workspace(actor).id, experiment_id, body.run_id, body.spec
    )


@router.post(
    "/experiments/{experiment_id}/responses/preview",
    response_model=ResponsePreview,
    operation_id="preview_experiment_response",
    dependencies=[Depends(_preview_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
async def post_preview(
    request: Request,
    experiment_id: UUID,
    body: ResponsePreviewRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Evaluate an unsaved specification for one run without saving or publishing anything."""
    try:
        preview = await anyio.to_thread.run_sync(
            lambda: _admit(db, actor, experiment_id, body)
        )
    except AdmissionRefused as exc:
        raise HTTPException(
            429, detail=exc.detail, headers={"Cache-Control": NO_STORE}
        ) from exc
    preview_id, token, deadline = preview
    reason = await _await_outcome(request, db, preview_id, token, deadline)
    if reason != "prepared":
        raise preview_refusal(reason)
    released, withheld = await anyio.to_thread.run_sync(
        lambda: _release(db, actor, preview_id, token)
    )
    if released is None:
        raise preview_refusal(withheld)
    return released


def _admit(db: Session, actor: Principal, experiment_id: UUID, body: ResponsePreviewRequest):
    try:
        preview = admit_preview(db, actor, experiment_id, body)
        identity = (preview.id, preview.token, preview.deadline_at)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return identity


def _release(db: Session, actor: Principal, preview_id: UUID, token: UUID):
    try:
        released = release_preview_payload(db, actor, preview_id, token)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return released


def _cancel(db: Session, preview_id: UUID, token: UUID) -> None:
    cancel_preview(db, preview_id, token)
    db.commit()


def _poll(db: Session, preview_id: UUID, token: UUID) -> str | None:
    # Rolling back ends the read transaction between polls; a connection left idle in
    # transaction for the whole wait would pin an xmin horizon for ten seconds per caller.
    try:
        return preview_terminal_reason(db, preview_id, token)
    finally:
        db.rollback()


async def _await_outcome(
    request: Request,
    db: Session,
    preview_id: UUID,
    token: UUID,
    deadline: datetime,
) -> str:
    """Wait for the contained consumer inside the original deadline, cancelling on disconnect.

    The admission transaction is committed before this runs, so no authority, control or
    scientific lock is held while the caller waits.
    """
    while True:
        if await request.is_disconnected():
            await anyio.to_thread.run_sync(lambda: _cancel(db, preview_id, token))
            return "preview_cancelled"
        reason = await anyio.to_thread.run_sync(lambda: _poll(db, preview_id, token))
        if reason is not None:
            return reason
        if datetime.now(timezone.utc) >= deadline:
            await anyio.to_thread.run_sync(lambda: _cancel(db, preview_id, token))
            return "preview_runtime_unavailable"
        await anyio.sleep(POLL_SECONDS)
