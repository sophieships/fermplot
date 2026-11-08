"""Bounded contained preview of an unsaved response specification against one run."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from time import monotonic
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.command_routes import BodyLimit, no_store_route
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_scientist,
)
from app.core.clock import database_now
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.refusals import Refusal
from app.schemas.auth import Principal
from app.schemas.response_preview import (
    PREVIEW_REQUEST_BYTES,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.kernel.database_waits import is_bounded_wait_error
from app.services.response_preview import (
    PreviewBusy,
    admit_preview,
    cancel_preview,
    check_preview_visibility,
    preview_refusal,
    preview_terminal_reason,
    release_preview_payload,
)

POLL_SECONDS = 0.05
ADMIT_LOCK_TIMEOUT_MS = 2_000
LOCK_TIMEOUT_MS = 250
TRANSACTION_MS = 5_000


router = APIRouter(route_class=no_store_route(
    "preview_validation_failed",
    max_body=BodyLimit(PREVIEW_REQUEST_BYTES, "preview_request_too_large"),
))


@contextmanager
def _bounded(
    db: Session, *, lock_timeout_ms: int = LOCK_TIMEOUT_MS, timeout_ms: int = TRANSACTION_MS
) -> Iterator[None]:
    """Run one preview control transaction under its budget, rolling back on any failure.

    Raises:
        PreviewBusy: A lock or statement timeout or the exhausted budget ended it.
    """
    try:
        with transaction_budget(
            db.connection(), timeout_ms=timeout_ms, lock_timeout_ms=lock_timeout_ms
        ):
            yield
    except BaseException as exc:
        db.rollback()
        if isinstance(exc, TransactionBudgetExceeded) or (
            isinstance(exc, DBAPIError) and is_bounded_wait_error(exc)
        ):
            raise PreviewBusy() from exc
        raise


def _read[T](db: Session, read: Callable[[], T]) -> T:
    # Rolling back ends the read transaction and its bounded timeouts; a connection left
    # idle in transaction for the whole wait would pin an xmin horizon for ten seconds.
    with _bounded(db):
        try:
            return read()
        finally:
            db.rollback()


def _preview_visibility(
    experiment_id: UUID,
    body: ResponsePreviewRequest,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    _read(db, lambda: check_preview_visibility(
        db, active_workspace(actor).id, experiment_id, body.run_id, body.spec
    ))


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
    preview_id, token, stop = await anyio.to_thread.run_sync(
        lambda: _admit(db, actor, experiment_id, body)
    )
    reason = await _await_outcome(request, db, preview_id, token, stop)
    if reason != "prepared":
        raise preview_refusal(reason)
    return await anyio.to_thread.run_sync(
        lambda: _release(db, actor, preview_id, token, stop)
    )


def _admit(db: Session, actor: Principal, experiment_id: UUID, body: ResponsePreviewRequest):
    with _bounded(db, lock_timeout_ms=ADMIT_LOCK_TIMEOUT_MS):
        preview = admit_preview(db, actor, experiment_id, body)
        remaining = (preview.deadline_at - database_now(db)).total_seconds()
        identity = (preview.id, preview.token, monotonic() + max(remaining, 0))
        db.commit()
    return identity


def _release(
    db: Session, actor: Principal, preview_id: UUID, token: UUID, stop: float
) -> ResponsePreview:
    remaining_ms = int((stop - monotonic()) * 1000)
    if remaining_ms <= 0:
        raise preview_refusal("preview_deadline_exceeded")
    with _bounded(db, timeout_ms=min(TRANSACTION_MS, remaining_ms)):
        try:
            released, withheld = release_preview_payload(db, actor, preview_id, token)
        except (HTTPException, Refusal):
            # The payload is already cleared; a refused caller must not leave it for a later read.
            db.commit()
            raise
        db.commit()
    if released is None:
        raise preview_refusal(withheld)
    return released


def _cancel(db: Session, preview_id: UUID, token: UUID) -> None:
    # A cancel that cannot be written in its budget leaves the child to its own deadline;
    # the caller still gets the refusal it was owed.
    with suppress(PreviewBusy), _bounded(db):
        cancel_preview(db, preview_id, token)
        db.commit()


async def _await_outcome(
    request: Request,
    db: Session,
    preview_id: UUID,
    token: UUID,
    stop: float,
) -> str:
    """Wait for the contained consumer inside the original deadline, cancelling on disconnect.

    The admission transaction is committed before this runs, so no authority, control or
    scientific lock is held while the caller waits.
    """
    while True:
        if await request.is_disconnected():
            await anyio.to_thread.run_sync(lambda: _cancel(db, preview_id, token))
            return "preview_cancelled"
        try:
            reason = await anyio.to_thread.run_sync(
                lambda: _read(db, lambda: preview_terminal_reason(db, preview_id, token))
            )
        except PreviewBusy:
            await anyio.to_thread.run_sync(lambda: _cancel(db, preview_id, token))
            raise
        if reason is not None:
            return reason
        if monotonic() >= stop:
            await anyio.to_thread.run_sync(lambda: _cancel(db, preview_id, token))
            return "preview_runtime_unavailable"
        await anyio.sleep(POLL_SECONDS)
