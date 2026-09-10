"""Token-fenced claims, guard checks and terminal control of contained response previews.

Every write names the preview token, so a superseded or forged owner matches zero rows.
A preview's admission slot is released only when the child's exit and the absence of its
registered scientific backend are both proven, which can outlast the logical deadline.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID

from sqlalchemy import Connection, Engine, func, select, text, update
from sqlalchemy.orm import Session

from app.models.domain import ScientificPreviewAttempt
from app.schemas.response_preview import PreviewClaim, ResponsePreview
from app.services.retained_storage import RetainedStorageError
from app.workers.process_identity import HostIdentity
from app.workers.response_control import (
    AttemptRefused,
    bound_control_session,
    stop_registered_backend,
)

PREVIEW_APPLICATION_PREFIX = "fermplot-response-preview"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fenced_preview_update(
    db: Session, preview_id: UUID, token: UUID, values: dict, *, uncancelled: bool = False
) -> bool:
    fence = [
        ScientificPreviewAttempt.id == preview_id,
        ScientificPreviewAttempt.token == token,
        ScientificPreviewAttempt.finished_at.is_(None),
    ]
    if uncancelled:
        fence.append(ScientificPreviewAttempt.cancel_requested_at.is_(None))
    result = db.execute(
        update(ScientificPreviewAttempt)
        .where(*fence)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def claim_next_preview(
    db: Session,
    *,
    host: HostIdentity,
    supervisor_pid: int,
    supervisor_start_ticks: int,
) -> PreviewClaim | None:
    """Take the oldest unclaimed preview still inside its original deadline, and commit it."""
    bound_control_session(db)
    preview = db.execute(
        select(ScientificPreviewAttempt)
        .where(
            ScientificPreviewAttempt.claimed_at.is_(None),
            ScientificPreviewAttempt.finished_at.is_(None),
            ScientificPreviewAttempt.cancel_requested_at.is_(None),
            ScientificPreviewAttempt.deadline_at > func.clock_timestamp(),
        )
        .order_by(ScientificPreviewAttempt.created_at, ScientificPreviewAttempt.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if preview is None:
        db.rollback()
        return None
    preview.claimed_at = _now()
    preview.service_instance_id = host.service_instance_id
    preview.host_boot_id = host.boot_id
    preview.pid_namespace_inode = host.pid_namespace_inode
    preview.supervisor_pid = supervisor_pid
    preview.supervisor_start_ticks = supervisor_start_ticks
    claim = PreviewClaim(
        preview_id=preview.id,
        admission_id=preview.admission_id,
        token=preview.token,
        workspace_id=preview.workspace_id,
        experiment_id=preview.experiment_id,
        run_id=preview.run_id,
        deadline_at=preview.deadline_at,
    )
    db.commit()
    return claim


def record_preview_child(
    db: Session, claim: PreviewClaim, *, child_pid: int, child_start_ticks: int
) -> bool:
    """Persist the verified child identity, or refuse when the preview is already refused.

    A cancelled preview matches nothing here, so the supervisor never sends GO to a child
    whose caller has already disconnected or whose deadline has passed.
    """
    bound_control_session(db)
    matched = _fenced_preview_update(
        db,
        claim.preview_id,
        claim.token,
        {"child_pid": child_pid, "child_start_ticks": child_start_ticks},
        uncancelled=True,
    )
    db.commit()
    return matched


def preview_refused(db: Session, claim: PreviewClaim) -> str | None:
    """Return the closed reason this preview may not continue, or None while it may."""
    row = db.execute(
        select(
            ScientificPreviewAttempt.cancel_requested_at,
            ScientificPreviewAttempt.deadline_at,
            func.clock_timestamp(),
        ).where(
            ScientificPreviewAttempt.id == claim.preview_id,
            ScientificPreviewAttempt.token == claim.token,
        )
    ).one_or_none()
    if row is None:
        return "preview_cancelled"
    cancelled, deadline, moment = row
    if cancelled is not None:
        return "preview_cancelled"
    if deadline <= moment:
        return "preview_deadline_exceeded"
    return None


def finalize_preview(
    db: Session,
    *,
    preview_id: UUID,
    token: UUID,
    code: str,
    payload: ResponsePreview | None,
    exit_confirmed: bool,
    backend_confirmed: bool,
) -> str | None:
    """Finish one preview, store any payload, and release its slot once containment is proven.

    Returns the terminal reason the row now carries, or None when a stale owner matched
    nothing. Occupancy, the recorded child identity and the registered backend triple all
    survive until ``exit_confirmed`` and ``backend_confirmed`` are both true.
    """
    moment = _now()
    bound_control_session(db)
    preview = db.execute(
        select(ScientificPreviewAttempt)
        .where(
            ScientificPreviewAttempt.id == preview_id,
            ScientificPreviewAttempt.token == token,
            ScientificPreviewAttempt.released_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if preview is None:
        return None
    if preview.finished_at is None:
        preview.finished_at = moment
        preview.terminal_reason = code
        if payload is not None and preview.cancel_requested_at is None:
            preview.payload = payload.model_dump(mode="json")
            preview.payload_bytes = len(payload.model_dump_json().encode())
    else:
        code = preview.terminal_reason
    if exit_confirmed and preview.exit_confirmed_at is None:
        preview.exit_confirmed_at = moment
    if exit_confirmed and backend_confirmed:
        preview.backend_pid = preview.backend_start = None
        preview.backend_application_name = None
        preview.released_at = moment
    db.flush()
    return code


def stop_preview_backend(db: Session, preview_id: UUID, token: UUID, *, terminate: bool) -> bool:
    """Cancel or terminate this preview's registered science backend; true means proven absent.

    The row is reread here so the decision uses the backend triple as it stands now, not
    one an earlier pass cached.
    """
    preview = db.execute(
        select(ScientificPreviewAttempt).where(
            ScientificPreviewAttempt.id == preview_id,
            ScientificPreviewAttempt.token == token,
        )
    ).scalar_one_or_none()
    if preview is None:
        return True
    return stop_registered_backend(db, preview, terminate=terminate)


class PreviewGuard:
    """The preparation fence the shared evaluator core calls at every checkpoint.

    Its deadline is the original one counted from admission and is never renewed; the
    registered backend triple is written through an independent control engine so the
    supervisor and the route can end the science connection while the child is busy.
    """

    def __init__(
        self,
        control: Engine,
        claim: PreviewClaim,
        *,
        stop: threading.Event,
        deadline_monotonic: float,
    ) -> None:
        self._control = control
        self.claim = claim
        self._stop = stop
        self._deadline = deadline_monotonic

    def check_active(self) -> None:
        """Raise on a stop request or the original absolute deadline."""
        if self._stop.is_set():
            raise AttemptRefused("preview_cancelled")
        if monotonic() > self._deadline:
            raise AttemptRefused("preview_deadline_exceeded")

    def register_backend(self, connection: Connection) -> None:
        """Name the scientific connection and record its PID and start time."""
        application_name = f"{PREVIEW_APPLICATION_PREFIX}:{self.claim.preview_id}"
        connection.execute(
            text("SELECT set_config('application_name', :name, false)"),
            {"name": application_name},
        )
        pid, backend_start = connection.execute(
            text("SELECT pid, backend_start FROM pg_stat_activity WHERE pid = pg_backend_pid()")
        ).one()
        with Session(self._control) as db:
            bound_control_session(db)
            matched = _fenced_preview_update(
                db,
                self.claim.preview_id,
                self.claim.token,
                {
                    "backend_pid": pid,
                    "backend_start": backend_start,
                    "backend_application_name": application_name,
                },
                uncancelled=True,
            )
            db.commit()
        if not matched:
            raise AttemptRefused("preview_cancelled")
        self.check_active()

    def clear_backend(self) -> None:
        """Forget the backend identity after its snapshot connection has closed."""
        with Session(self._control) as db:
            bound_control_session(db)
            _fenced_preview_update(
                db,
                self.claim.preview_id,
                self.claim.token,
                {"backend_pid": None, "backend_start": None, "backend_application_name": None},
            )
            db.commit()


PREVIEW_STORAGE_REFUSALS = {
    "retained_observation_limit": "preview_input_limit",
    "retained_snapshot_timeout": "preview_deadline_exceeded",
    "retained_context_limit": "preview_payload_too_large",
    "retained_record_limit": "preview_payload_too_large",
    "retained_source_limit": "preview_payload_too_large",
}


def storage_refusal_code(error: RetainedStorageError) -> str:
    """Map a shared-core storage refusal onto its closed preview code."""
    return PREVIEW_STORAGE_REFUSALS.get(str(error), "preview_internal_error")
