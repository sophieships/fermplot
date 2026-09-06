"""Workspace-serialized admission for queued scalar jobs, execution slots and preparations.

Every count is taken under the workspace control row lock so two admissions cannot both
see room for the last slot. Execution occupancy is the number of unreleased attempts,
never a counter that a failed process would have to decrement.

One pool serves every interactive preparation: typed queries, response previews, artifact
previews and the artifact materialization attempts a supervisor claims. Moving the same
work to another route cannot multiply a principal's allowance.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ResponseJob,
    ResponseJobAttempt,
    ScientificPreparationAdmission,
    ScientificPreviewAttempt,
    ScientificWorkspaceControl,
)
from app.services.command_receipts import _advisory_lock_key

QUEUE_LIMIT_PER_WORKSPACE = 500
ACTIVE_LIMIT_PER_WORKSPACE = 2
ACTIVE_LIMIT_PER_PROCESS = 1
PAIR_LIMIT_PER_COMMAND = 6144
PREPARATION_MINUTE_LIMITS = {"principal": 60, "workspace": 300}
PREPARATION_CONCURRENT_LIMITS = {"principal": 2, "workspace": 8}
_MINUTE = timedelta(seconds=60)


class AdmissionRefused(Exception):
    """A bounded admission was refused; ``detail`` is safe to return to the caller."""

    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.detail = {"code": code, **detail}


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def preview_occupies_slot():
    """Match a preview holding an execution slot because a real process may still exist.

    Occupancy needs something physical to prove: a claimed preview that recorded a child
    process or a scientific backend. A request no consumer ever claimed started nothing,
    so it must not pin its admission — otherwise two undispatched previews would lock a
    principal out of every preparation, durable recompute included, for good.
    """
    return and_(
        ScientificPreviewAttempt.released_at.is_(None),
        ScientificPreviewAttempt.claimed_at.is_not(None),
        or_(
            ScientificPreviewAttempt.child_pid.is_not(None),
            ScientificPreviewAttempt.backend_pid.is_not(None),
        ),
    )


def _held_preview(admission_id):
    return (
        select(ScientificPreviewAttempt.id)
        .where(ScientificPreviewAttempt.admission_id == admission_id, preview_occupies_slot())
        .exists()
    )


def artifact_attempt_occupies_slot():
    """Match a materialization attempt holding a slot because a real process may still exist.

    Same rule as a preview: occupancy needs something physical. An attempt that started a
    contained child or registered a scientific backend keeps its admission past the
    admission's own expiry, and one that started neither pins nothing.
    """
    return and_(
        ArtifactMaterializationAttempt.released_at.is_(None),
        or_(
            ArtifactMaterializationAttempt.child_pid.is_not(None),
            ArtifactMaterializationAttempt.backend_pid.is_not(None),
        ),
    )


def _attempt_references(admission_id):
    return (
        select(ArtifactMaterializationAttempt.id)
        .where(ArtifactMaterializationAttempt.admission_id == admission_id)
        .exists()
    )


def _held_attempt(admission_id):
    return (
        select(ArtifactMaterializationAttempt.id)
        .where(
            ArtifactMaterializationAttempt.admission_id == admission_id,
            artifact_attempt_occupies_slot(),
        )
        .exists()
    )


def lock_workspace_control(db: Session, workspace_id: UUID) -> None:
    """Take the workspace control row for update, creating it on first use."""
    db.execute(
        insert(ScientificWorkspaceControl)
        .values(workspace_id=workspace_id)
        .on_conflict_do_nothing(index_elements=[ScientificWorkspaceControl.workspace_id])
    )
    db.execute(
        select(ScientificWorkspaceControl.workspace_id)
        .where(ScientificWorkspaceControl.workspace_id == workspace_id)
        .with_for_update()
    ).scalar_one()


def queued_job_count(db: Session, workspace_id: UUID) -> int:
    """Return how many jobs are waiting in the workspace queue."""
    return db.execute(
        select(func.count(ResponseJob.id)).where(
            ResponseJob.workspace_id == workspace_id, ResponseJob.state == "queued"
        )
    ).scalar_one()


def occupied_slot_count(db: Session, workspace_id: UUID) -> int:
    """Return how many execution slots unreleased attempts still occupy."""
    return db.execute(
        select(func.count(ResponseJobAttempt.id)).where(
            ResponseJobAttempt.workspace_id == workspace_id,
            ResponseJobAttempt.released_at.is_(None),
        )
    ).scalar_one()


def assert_queue_capacity(db: Session, workspace_id: UUID, requested: int) -> None:
    """Refuse a whole request that does not fit the queue; nothing is queued partially.

    Raises:
        AdmissionRefused: ``queue_capacity_exceeded`` with the queued, available and
            requested counts so the caller can select fewer runs or responses.
    """
    if requested > PAIR_LIMIT_PER_COMMAND:
        raise AdmissionRefused(
            "selection_too_large", requested=requested, limit=PAIR_LIMIT_PER_COMMAND
        )
    queued = queued_job_count(db, workspace_id)
    available = max(QUEUE_LIMIT_PER_WORKSPACE - queued, 0)
    if requested > available:
        raise AdmissionRefused(
            "queue_capacity_exceeded",
            queued=queued,
            available=available,
            requested=requested,
            instruction="select fewer runs or responses",
        )


def admit_preparation(
    db: Session,
    *,
    workspace_id: UUID,
    principal_id: UUID,
    ttl_seconds: int,
    now: datetime | None = None,
) -> ScientificPreparationAdmission:
    """Admit one interactive preparation under the workspace control lock.

    Raises:
        AdmissionRefused: ``preparation_rate_exceeded`` or ``preparation_concurrency_exceeded``.
    """
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    moment = _now(now)
    # The per-principal limits span workspaces, so the principal is serialised before the
    # workspace control row; the caller's live authority locks precede both.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _advisory_lock_key("scientific-preparation-principal", principal_id)},
    )
    lock_workspace_control(db, workspace_id)
    model = ScientificPreparationAdmission
    scopes = {
        "workspace": model.workspace_id == workspace_id,
        "principal": model.principal_id == principal_id,
    }
    for scope, predicate in scopes.items():
        recent = db.execute(
            select(func.count(model.id)).where(predicate, model.admitted_at > moment - _MINUTE)
        ).scalar_one()
        if recent >= PREPARATION_MINUTE_LIMITS[scope]:
            raise AdmissionRefused(
                "preparation_rate_exceeded", scope=scope, limit=PREPARATION_MINUTE_LIMITS[scope]
            )
        active = db.execute(
            select(func.count(model.id)).where(
                predicate,
                or_(
                    and_(model.finished_at.is_(None), model.expires_at > moment),
                    _held_preview(model.id),
                    _held_attempt(model.id),
                ),
            )
        ).scalar_one()
        if active >= PREPARATION_CONCURRENT_LIMITS[scope]:
            raise AdmissionRefused(
                "preparation_concurrency_exceeded",
                scope=scope,
                limit=PREPARATION_CONCURRENT_LIMITS[scope],
            )
    admission = model(
        id=uuid4(),
        workspace_id=workspace_id,
        principal_id=principal_id,
        token=uuid4(),
        admitted_at=moment,
        expires_at=moment + timedelta(seconds=ttl_seconds),
    )
    db.add(admission)
    db.flush()
    return admission


def finish_preparation(db: Session, token: UUID, *, now: datetime | None = None) -> bool:
    """Release an admitted slot early; returns whether an unfinished admission matched."""
    admission = db.execute(
        select(ScientificPreparationAdmission)
        .where(
            ScientificPreparationAdmission.token == token,
            ScientificPreparationAdmission.finished_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if admission is None:
        return False
    admission.finished_at = _now(now)
    db.flush()
    return True


def expire_preparations(db: Session, *, now: datetime | None = None) -> int:
    """Delete long-expired admissions that no live preview process still occupies.

    A preview or materialization attempt that recorded a child or a backend keeps its row
    until that identity is proven released, so cleanup can never erase an unconfirmed
    process. A preview no consumer claimed started nothing and is deleted with its
    admission. A materialization attempt is durable control state that is never deleted and
    references its admission, so an admission any attempt consumed is retained with it.
    """
    stale = ScientificPreparationAdmission.expires_at < _now(now) - _MINUTE
    db.execute(
        delete(ScientificPreviewAttempt).where(
            ~preview_occupies_slot(),
            ScientificPreviewAttempt.admission_id.in_(
                select(ScientificPreparationAdmission.id).where(stale)
            ),
        )
    )
    result = db.execute(
        delete(ScientificPreparationAdmission).where(
            stale,
            ~_held_preview(ScientificPreparationAdmission.id),
            ~_attempt_references(ScientificPreparationAdmission.id),
        )
    )
    return result.rowcount


def finish_admission(db: Session, admission_id: UUID, *, now: datetime | None = None) -> bool:
    """Release the slot an attempt holds by admission identity rather than by token."""
    token = db.execute(
        select(ScientificPreparationAdmission.token).where(
            ScientificPreparationAdmission.id == admission_id
        )
    ).scalar_one_or_none()
    return False if token is None else finish_preparation(db, token, now=now)
