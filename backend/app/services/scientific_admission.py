"""Workspace-serialized admission for queued scalar jobs, execution slots and preparations.

Every count is taken under the workspace control row lock so two admissions cannot both
see room for the last slot. Execution occupancy is the number of unreleased attempts,
never a counter that a failed process would have to decrement.

One pool serves every interactive preparation: typed queries, response previews, artifact
previews and the claims of artifact materialization jobs. Moving the same work to another
route cannot multiply a principal's allowance.
"""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.core.clock import statement_time, database_now
from app.db.results import affected_rows
from app.models.domain import (
    Job,
    ResponseJob,
    ResponseJobAttempt,
    ScientificPreparationAdmission,
    ScientificPreviewAttempt,
    ScientificWorkspaceControl,
)
from app.services.attempt_state import occupies_slot
from app.services.command_receipts import advisory_lock_key

QUEUE_LIMIT_PER_WORKSPACE = 500
ACTIVE_LIMIT_PER_WORKSPACE = 2
PAIR_LIMIT_PER_COMMAND = 6144
PREPARATION_MINUTE_LIMITS = {"principal": 60, "workspace": 300}
PREPARATION_CONCURRENT_LIMITS = {"principal": 2, "workspace": 8}
_MINUTE = timedelta(seconds=60)
# A job body may run this long past its deadline before its worker ends it.
_OVERRUN = timedelta(seconds=TERMINATE_GRACE_SECONDS)
EXPIRY_SWEEP_AGE = _MINUTE


class AdmissionRefused(Exception):
    """A bounded admission was refused; ``detail`` is safe to return to the caller."""

    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.detail = {"code": code, **detail}


def _held_preview(admission_id):
    return (
        select(ScientificPreviewAttempt.id)
        .where(
            ScientificPreviewAttempt.admission_id == admission_id,
            occupies_slot(ScientificPreviewAttempt),
        )
        .exists()
    )


def _references(model, admission_id):
    return select(model.id).where(model.admission_id == admission_id).exists()


def _held_job():
    """Match an admission whose job still has a backend registered, whatever its expiry."""
    return (
        select(Job.id)
        .where(Job.id == ScientificPreparationAdmission.job_id, Job.backend_pid.is_not(None))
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
            occupies_slot(ResponseJobAttempt),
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
) -> ScientificPreparationAdmission:
    """Admit one interactive preparation under the workspace control lock.

    Raises:
        AdmissionRefused: ``preparation_rate_exceeded`` or ``preparation_concurrency_exceeded``.
    """
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    # The per-principal limits span workspaces, so the principal is serialised before the
    # workspace control row; the caller's live authority locks precede both.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": advisory_lock_key("scientific-preparation-principal", principal_id)},
    )
    lock_workspace_control(db, workspace_id)
    moment = database_now(db)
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
                    and_(model.finished_at.is_(None), model.expires_at > moment - _OVERRUN),
                    _held_preview(model.id),
                    _held_job(),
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


def finish_preparation(db: Session, token: UUID) -> bool:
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
    admission.finished_at = database_now(db)
    db.flush()
    return True


def expire_preparations(db: Session) -> int:
    """Delete long-expired admissions that no live preview process still occupies.

    A preview that recorded a child or a backend, and a job with a backend registered,
    keep their admission until that identity is proven released, so cleanup can never
    erase an unconfirmed process. A preview no consumer claimed started nothing and is
    deleted with its admission. An admission keeps its row while any preview row still
    names it, so a release committed between the two deletes leaves both rows for the
    next sweep.
    """
    stale = ScientificPreparationAdmission.expires_at < statement_time() - EXPIRY_SWEEP_AGE
    db.execute(
        delete(ScientificPreviewAttempt).where(
            ~occupies_slot(ScientificPreviewAttempt),
            ScientificPreviewAttempt.admission_id.in_(
                select(ScientificPreparationAdmission.id).where(stale)
            ),
        )
    )
    result = db.execute(
        delete(ScientificPreparationAdmission).where(
            stale,
            ~_references(ScientificPreviewAttempt, ScientificPreparationAdmission.id),
            ~_held_job(),
        )
    )
    return affected_rows(result)


def admit_job(db: Session, job: Job, *, ttl_seconds: int) -> bool:
    """Charge a claim of ``job`` to its principal's allowance; False when there is no room."""
    try:
        admission = admit_preparation(
            db, workspace_id=job.workspace_id, principal_id=job.principal_id,
            ttl_seconds=ttl_seconds,
        )
    except AdmissionRefused:
        return False
    admission.job_id = job.id
    db.flush()
    return True


def release_job(db: Session, job: Job) -> None:
    """Free the allowance the claims of ``job`` hold."""
    db.execute(
        update(ScientificPreparationAdmission)
        .where(
            ScientificPreparationAdmission.job_id == job.id,
            ScientificPreparationAdmission.finished_at.is_(None),
        )
        .values(finished_at=statement_time())
        .execution_options(synchronize_session=False)
    )


def finish_admission(db: Session, admission_id: UUID) -> bool:
    """Release the slot an attempt holds by admission identity rather than by token."""
    token = db.execute(
        select(ScientificPreparationAdmission.token).where(
            ScientificPreparationAdmission.id == admission_id
        )
    ).scalar_one_or_none()
    return False if token is None else finish_preparation(db, token)
