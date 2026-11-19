"""Token-fenced claims, guard checks and terminal control of contained response previews.

Every write names the preview token, so a superseded or forged owner matches zero rows.
A preview's admission slot is released only when its body has returned and its registered
scientific backend is proven absent, which can outlast the logical deadline.
"""

from __future__ import annotations

import threading
from time import monotonic
from uuid import UUID

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.models.domain import ScientificPreviewAttempt
from app.schemas.response_preview import PreviewClaim, ResponsePreview
from app.services.attempt_state import lapse, live
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_admission import finish_admission
from app.workers.attempt_updates import (
    bound_control_session,
    clear_attempt_backend,
    close_attempt,
    lock_unreleased_attempt,
    register_attempt_backend,
    stop_registered_backend,
)
from app.workers.process_identity import HostIdentity

PREVIEW_APPLICATION_PREFIX = "fermplot-response-preview"


class AttemptRefused(Exception):
    """The preview may not continue; ``code`` is a closed safe reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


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
            live(ScientificPreviewAttempt),
        )
        .order_by(ScientificPreviewAttempt.created_at, ScientificPreviewAttempt.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if preview is None:
        db.rollback()
        return None
    preview.claimed_at = database_now(db)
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


def preview_refused(db: Session, claim: PreviewClaim) -> str | None:
    """Return the closed reason this preview may not continue, or None while it may."""
    preview = db.execute(
        select(ScientificPreviewAttempt).where(
            ScientificPreviewAttempt.id == claim.preview_id,
            ScientificPreviewAttempt.token == claim.token,
        )
    ).scalar_one_or_none()
    if preview is None or preview.cancel_requested_at is not None:
        return "preview_cancelled"
    if lapse(preview, database_now(db)) is not None:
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
    nothing. Occupancy, the registered backend triple and the unfinished preparation
    admission all survive until ``exit_confirmed`` and ``backend_confirmed`` are both true.
    """
    bound_control_session(db)
    preview = lock_unreleased_attempt(db, ScientificPreviewAttempt, preview_id, token)
    if preview is None:
        return None
    moment = database_now(db)
    if preview.finished_at is None and payload is not None and preview.cancel_requested_at is None:
        preview.payload = payload.model_dump(mode="json")
        preview.payload_bytes = len(payload.model_dump_json().encode())
    code, released = close_attempt(
        preview, code, moment, exit_confirmed=exit_confirmed, backend_confirmed=backend_confirmed
    )
    if released:
        finish_admission(db, preview.admission_id)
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
    loop and the reaper can end the science connection while the preview is busy.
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
        if not register_attempt_backend(
            self._control,
            connection,
            ScientificPreviewAttempt,
            self.claim.preview_id,
            self.claim.token,
            f"{PREVIEW_APPLICATION_PREFIX}:{self.claim.preview_id}",
            ScientificPreviewAttempt.cancel_requested_at.is_(None),
        ):
            raise AttemptRefused("preview_cancelled")
        self.check_active()

    def clear_backend(self) -> None:
        """Forget the backend identity after its snapshot connection has closed."""
        clear_attempt_backend(
            self._control, ScientificPreviewAttempt, self.claim.preview_id, self.claim.token
        )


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
