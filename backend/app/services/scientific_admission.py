"""Workspace-serialized admission for queued scalar jobs, execution slots and preparations.

Every count is taken under the workspace control row lock so two admissions cannot both
see room for the last slot. Occupancy is counted from the rows that hold it, never kept
in a counter that a failed worker would have to decrement.

One pool serves every interactive preparation: typed queries, response previews, artifact
previews and the claims of artifact materialization jobs. Moving the same work to another
route cannot multiply a principal's allowance.
"""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import Exists, and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS
from app.core.clock import database_now, statement_time
from app.core.job_status import JobState
from app.core.response_job_status import PREVIEW_JOB_KIND, RETAINED_JOB_KINDS
from app.db.results import affected_rows
from app.models.domain import (
    Job,
    PreviewJob,
    ScientificPreparationAdmission,
    ScientificWorkspaceControl,
    SourcePreviewJob,
    UserSession,
)
from app.services.command_receipts import advisory_lock_key

QUEUE_LIMIT_PER_WORKSPACE = 500
SYSTEM_QUEUE_SHARE = 200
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


def _held_job() -> Exists:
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
    """Return how many response jobs are waiting in the workspace queue."""
    return db.execute(
        select(func.count(Job.id)).where(
            Job.workspace_id == workspace_id,
            Job.kind.in_(RETAINED_JOB_KINDS),
            Job.state == JobState.QUEUED,
        )
    ).scalar_one()


def _system_queue_capacity(db: Session, workspace_id: UUID) -> tuple[int, int]:
    system = Job.credential_kind == "system"
    queued, system_queued = db.execute(
        select(func.count(), func.count().filter(system)).where(
            Job.workspace_id == workspace_id,
            Job.kind.in_(RETAINED_JOB_KINDS),
            Job.state == JobState.QUEUED,
        )
    ).one()
    available = min(QUEUE_LIMIT_PER_WORKSPACE - queued, SYSTEM_QUEUE_SHARE - system_queued)
    return queued, max(0, available)


def system_queue_available(db: Session, workspace_id: UUID) -> int:
    """Size a system request before admission checks the capacity under its lock."""
    return _system_queue_capacity(db, workspace_id)[1]


def assert_queue_capacity(
    db: Session, workspace_id: UUID, requested: int, *, system: bool = False
) -> None:
    """Refuse a whole request that does not fit the queue; nothing is queued partially.

    Raises:
        AdmissionRefused: ``queue_capacity_exceeded`` with the queued, available and
            requested counts so the caller can select fewer runs or responses.
    """
    if requested > PAIR_LIMIT_PER_COMMAND:
        raise AdmissionRefused(
            "selection_too_large", requested=requested, limit=PAIR_LIMIT_PER_COMMAND
        )
    if system:
        queued, available = _system_queue_capacity(db, workspace_id)
    else:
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
    demo_session_id: UUID | None = None,
) -> ScientificPreparationAdmission:
    """Admit one interactive preparation under the workspace control lock.

    Raises:
        AdmissionRefused: ``preparation_rate_exceeded`` or ``preparation_concurrency_exceeded``.
    """
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    # The per-principal limits span workspaces, so the principal is serialised before the
    # workspace control row.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": advisory_lock_key("scientific-preparation-principal", principal_id)},
    )
    lock_workspace_control(db, workspace_id)
    moment = database_now(db)
    model = ScientificPreparationAdmission
    # Demo sessions share one account's minute budget even when the visitor signs in again.
    rate_principal = model.principal_id == principal_id
    if demo_session_id is not None:
        sessions = select(UserSession.id).where(UserSession.user_id == principal_id)
        rate_principal = or_(rate_principal, model.principal_id.in_(sessions))
    slot_owner = demo_session_id or principal_id
    workspace = model.workspace_id == workspace_id
    scopes = {
        "workspace": (workspace, workspace),
        "principal": (rate_principal, model.principal_id == slot_owner),
    }
    for scope, (rate_scope, concurrent_scope) in scopes.items():
        recent = db.execute(
            select(func.count(model.id)).where(rate_scope, model.admitted_at > moment - _MINUTE)
        ).scalar_one()
        if recent >= PREPARATION_MINUTE_LIMITS[scope]:
            raise AdmissionRefused(
                "preparation_rate_exceeded", scope=scope, limit=PREPARATION_MINUTE_LIMITS[scope]
            )
        active = db.execute(
            select(func.count(model.id)).where(
                concurrent_scope,
                or_(
                    and_(model.finished_at.is_(None), model.expires_at > moment - _OVERRUN),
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
        principal_id=slot_owner,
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
    """Delete ended or abandoned preview jobs with their admissions, then other expired ones.

    A preview job that ended, or that is still queued because its caller went away, goes
    with its subject row and its admission a minute after its caller's deadline. A job
    with a backend registered keeps its row and its admission until that backend is proven
    absent, so cleanup can never erase an unconfirmed backend. Jobs go first, as finishing
    and cancelling lock a job before its admission. The count returned is of the other
    admissions only.
    """
    horizon = statement_time() - EXPIRY_SWEEP_AGE
    awaited = select(PreviewJob.id).where(
        PreviewJob.id == Job.id, PreviewJob.deadline_at >= horizon
    )
    db.execute(
        delete(Job).where(
            or_(
                and_(Job.kind == PREVIEW_JOB_KIND, ~awaited.exists()),
                and_(
                    Job.kind == "source_preview",
                    ~select(SourcePreviewJob.id).where(SourcePreviewJob.id == Job.id).exists(),
                ),
            ),
            or_(Job.finished_at.is_not(None), Job.state == JobState.QUEUED),
            Job.backend_pid.is_(None),
        )
    )
    result = db.execute(
        delete(ScientificPreparationAdmission).where(
            ScientificPreparationAdmission.expires_at < horizon, ~_held_job()
        )
    )
    return affected_rows(result)


def admit_job(db: Session, job: Job, *, ttl_seconds: int) -> bool:
    """Charge a claim of ``job`` to its principal's allowance; False when there is no room."""
    try:
        admission = admit_preparation(
            db,
            workspace_id=job.workspace_id,
            principal_id=job.principal_id,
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
