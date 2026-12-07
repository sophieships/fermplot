"""Bounded preview of an unsaved response specification against one run, run as a job."""

from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager, suppress
from time import monotonic
from uuid import UUID

import anyio
from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, admitted_preparation
from app.api.command_routes import BodyLimit, no_store_route
from app.core.attempt_policies import PREVIEW_POLICY
from app.core.authorization import (
    active_workspace,
    assert_live_workspace_authority,
    get_authorization_context,
    require_workspace_scientist,
)
from app.core.capabilities import require_capability_enabled
from app.core.clock import database_now
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.database_waits import is_bounded_wait_error
from app.kernel.refusals import Refusal
from app.schemas.auth import Principal
from app.schemas.response_preview import (
    PREVIEW_REQUEST_BYTES,
    BalancePreviewRequest,
    ResponsePreview,
    ResponsePreviewRequest,
)
from app.schemas.retained_balance import BalanceResponsePreview
from app.services.pilot_catalogue_plans import active_plan
from app.services.response_preview import (
    PreviewBusy,
    admit_preview,
    cancel_preview,
    check_preview_visibility,
    preview_outcome,
    preview_refusal,
    release_preview_payload,
)
from app.services.retained_balance import preview_balance
from app.services.retained_storage import RetainedStorageError
from app.services.upload_storage import resolve_upload_storage_dir

POLL_SECONDS = 0.05
ADMIT_LOCK_TIMEOUT_MS = 2_000
LOCK_TIMEOUT_MS = 250
TRANSACTION_MS = 5_000


router = APIRouter(
    route_class=no_store_route(
        "preview_validation_failed",
        max_body=BodyLimit(PREVIEW_REQUEST_BYTES, "preview_request_too_large"),
    )
)


@contextmanager
def _bounded(
    db: Session, *, lock_timeout_ms: int = LOCK_TIMEOUT_MS, timeout_ms: int = TRANSACTION_MS
) -> Generator[None]:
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
    body: ResponsePreviewRequest | BalancePreviewRequest,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    _read(
        db,
        lambda: check_preview_visibility(
            db, active_workspace(actor).id, experiment_id, body.run_id, body.spec
        ),
    )


def _admit_balance_preview(
    body: ResponsePreviewRequest | BalancePreviewRequest,
    actor: Principal = Depends(require_workspace_scientist),
) -> Iterator[PreparationSlot | None]:
    if isinstance(body, BalancePreviewRequest):
        require_capability_enabled("responses")
        yield from admitted_preparation(actor)
    else:
        yield None


@router.post(
    "/experiments/{experiment_id}/responses/preview",
    response_model=ResponsePreview | BalanceResponsePreview,
    operation_id="preview_experiment_response",
    dependencies=[Depends(_preview_visibility), Depends(_admit_balance_preview)],
)
@limiter.limit(DATA_LIMIT)
async def post_preview(
    request: Request,
    experiment_id: UUID,
    body: ResponsePreviewRequest | BalancePreviewRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> ResponsePreview | BalanceResponsePreview:
    """Evaluate an unsaved specification for one run without saving or publishing anything."""
    workspace_id = active_workspace(actor).id
    if isinstance(body, BalancePreviewRequest):
        return await to_thread.run_sync(
            lambda: _balance_preview(db, actor, workspace_id, experiment_id, body)
        )
    job_id, stop = await to_thread.run_sync(lambda: _admit(db, actor, experiment_id, body))
    reason = await _await_outcome(request, db, workspace_id, job_id, stop)
    if reason != "prepared":
        raise preview_refusal(reason)
    return await to_thread.run_sync(lambda: _release(db, actor, job_id, stop))


def _balance_preview(
    db: Session,
    actor: Principal,
    workspace_id: UUID,
    experiment_id: UUID,
    body: BalancePreviewRequest,
) -> BalanceResponsePreview:
    seconds = PREVIEW_POLICY.wall_deadline_seconds
    deadline = monotonic() + seconds

    def checkpoint() -> None:
        if monotonic() >= deadline:
            raise preview_refusal("preview_deadline_exceeded")

    _read(db, lambda: assert_live_workspace_authority(db, actor, "scientist"))
    db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    with _bounded(db, timeout_ms=int(seconds * 1000)):
        db.execute(text("SET TRANSACTION READ ONLY"))
        check_preview_visibility(db, workspace_id, experiment_id, body.run_id, body.spec)
        plan = active_plan(db)
        if plan is None:
            raise preview_refusal("preview_plan_changed")
        try:
            preview = preview_balance(
                db,
                workspace_id,
                body.run_id,
                body.spec,
                experiment_id=experiment_id,
                catalogue_plan=plan.registration.id,
                storage_root=resolve_upload_storage_dir(),
                checkpoint=checkpoint,
            )
        except RetainedStorageError as exc:
            mapped = {
                "retained_observation_limit": "preview_input_limit",
                "retained_context_limit": "preview_payload_too_large",
                "retained_catalogue_unapproved": "preview_catalogue_changed",
                "retained_metric_unapproved": "preview_plan_changed",
            }
            raise preview_refusal(mapped.get(exc.code, exc.code)) from exc
        db.rollback()
    _read(db, lambda: assert_live_workspace_authority(db, actor, "scientist"))
    return preview


def _admit(
    db: Session, actor: Principal, experiment_id: UUID, body: ResponsePreviewRequest
) -> tuple[UUID, float]:
    with _bounded(db, lock_timeout_ms=ADMIT_LOCK_TIMEOUT_MS):
        preview = admit_preview(db, actor, experiment_id, body)
        remaining = (preview.deadline_at - database_now(db)).total_seconds()
        identity = (preview.id, monotonic() + max(remaining, 0))
        db.commit()
    return identity


def _release(db: Session, actor: Principal, job_id: UUID, stop: float) -> ResponsePreview:
    remaining_ms = int((stop - monotonic()) * 1000)
    if remaining_ms <= 0:
        raise preview_refusal("preview_deadline_exceeded")
    with _bounded(db, timeout_ms=min(TRANSACTION_MS, remaining_ms)):
        try:
            outcome = release_preview_payload(db, actor, job_id)
        except (HTTPException, Refusal):
            # The payload is already cleared; a refused caller must not leave it for a later read.
            db.commit()
            raise
        db.commit()
    if outcome[1] is not None:
        raise preview_refusal(outcome[1])
    return outcome[0]


def _cancel(db: Session, workspace_id: UUID, job_id: UUID) -> bool:
    # A cancel that cannot be written in its budget leaves the job to its own deadline;
    # the caller still gets the refusal it was owed.
    claimed = False
    with suppress(PreviewBusy), _bounded(db):
        claimed = cancel_preview(db, workspace_id, job_id)
        db.commit()
    return claimed


async def _await_outcome(
    request: Request,
    db: Session,
    workspace_id: UUID,
    job_id: UUID,
    stop: float,
) -> str:
    """Wait for the preview job inside the original deadline, cancelling it on disconnect.

    The admission transaction is committed before this runs, so no authority, control or
    scientific lock is held while the caller waits.
    """
    while True:
        if await request.is_disconnected():
            await to_thread.run_sync(lambda: _cancel(db, workspace_id, job_id))
            return "preview_cancelled"
        try:
            reason = await to_thread.run_sync(
                lambda: _read(db, lambda: preview_outcome(db, workspace_id, job_id))
            )
        except PreviewBusy:
            await to_thread.run_sync(lambda: _cancel(db, workspace_id, job_id))
            raise
        if reason is not None:
            return reason
        if monotonic() >= stop:
            claimed = await to_thread.run_sync(lambda: _cancel(db, workspace_id, job_id))
            return "preview_deadline_exceeded" if claimed else "preview_runtime_unavailable"
        await anyio.sleep(POLL_SECONDS)
