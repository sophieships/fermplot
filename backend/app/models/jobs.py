"""The one queue of background work: a job row, its lease and its outcome."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.job_status import JOB, JobState, JobStateName
from app.core.state_machine import guard_state_column
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.models.base import Base
from app.models.core import vocabulary_check
from app.models.responses import INITIATING_AUTHORITY_CHECK

_TIME = TIMESTAMP(timezone=True)

JOB_AUTHORITY_CHECK = (
    f"(principal_id <> '{SYSTEM_PRINCIPAL_ID}' AND ({INITIATING_AUTHORITY_CHECK})) OR "
    f"(principal_id = '{SYSTEM_PRINCIPAL_ID}' AND credential_kind = 'system' "
    "AND principal_type = 'service' AND kind = 'response' AND receipt_id IS NOT NULL "
    "AND session_id IS NULL AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)


class Job(Base):
    """One unit of background work of one kind, from its command to its outcome.

    ``docs/contracts/jobs.md`` holds the rules; the trigger ``fermplot_guard_job`` and the
    CHECKs below enforce them.

    Attributes:
        id: Job identity, which a kind's subject row shares.
        workspace_id: Workspace that owns the work and whose slots it occupies.
        kind: Registered kind that names the body, policy and slot pool.
        state: ``JobState``.
        payload: Arguments of a kind that has no subject row; empty otherwise.
        dedupe_key: Identity of the work within its kind, unique among live jobs.
        enqueue_order: Durable sequence that orders claims within a workspace.
        attempt_count: Claims so far.
        max_attempts: Claims allowed, fixed when the job was enqueued.
        run_after: Earliest time the job may be claimed.
        lease_token: Fence token of the current claim.
        lease_owner: Worker process that holds the claim.
        lease_expires_at: When the claim lapses unless a heartbeat renews it.
        claimed_at: When the current claim was made.
        sql_deadline_at: Absolute deadline of the claim's database work, never renewed.
        wall_deadline_at: Absolute deadline of the whole claim, never renewed.
        backend_pid: Registered scientific database backend, while one is open.
        backend_start: Start time of that backend.
        backend_application_name: Application name that backend carries.
        cancel_requested_at: When cancellation was requested, if ever.
        error_code: Stable failure code when failed.
        error_detail: Bounded figures behind the failure, for an operator.
        control_revision: Counter advanced once per state change or cancel request.
        receipt_id: Command receipt the job committed with; null for work no command asked for.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name.
        credential_kind: Session, API key, development or system credential.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed expiry the publication rechecks.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Enqueue time.
        finished_at: Terminal time.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_jobs_id_workspace"),
        CheckConstraint(vocabulary_check("state", JobState), name="chk_jobs_state"),
        CheckConstraint(
            "kind ~ '^[a-z][a-z0-9_]{0,39}$' "
            "AND (dedupe_key IS NULL OR length(dedupe_key) BETWEEN 1 AND 128) "
            "AND jsonb_typeof(payload) = 'object' "
            "AND octet_length(payload::text) <= 16384",
            name="chk_jobs_identity",
        ),
        CheckConstraint(
            "max_attempts >= 1 AND attempt_count BETWEEN 0 AND max_attempts "
            "AND control_revision >= 0 AND enqueue_order > 0 "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_jobs_counters",
        ),
        CheckConstraint(
            "(state = 'running') = (lease_token IS NOT NULL) "
            "AND (state = 'running') = (lease_owner IS NOT NULL) "
            "AND (state = 'running') = (lease_expires_at IS NOT NULL) "
            "AND (state = 'running') = (claimed_at IS NOT NULL) "
            "AND (state = 'running' OR (sql_deadline_at IS NULL AND wall_deadline_at IS NULL))",
            name="chk_jobs_lease",
        ),
        CheckConstraint(
            "lease_expires_at > claimed_at "
            "AND sql_deadline_at > claimed_at AND wall_deadline_at > claimed_at "
            "AND sql_deadline_at <= wall_deadline_at",
            name="chk_jobs_deadlines",
        ),
        CheckConstraint(
            "(backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL) "
            "AND (backend_pid IS NULL OR (backend_pid > 0 AND state <> 'queued'))",
            name="chk_jobs_backend",
        ),
        CheckConstraint(
            "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
            "AND (state = 'failed') = (error_code IS NOT NULL) "
            "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL) "
            "AND (state <> 'queued' OR cancel_requested_at IS NULL)",
            name="chk_jobs_outcome",
        ),
        CheckConstraint(
            "error_detail IS NULL OR (error_code IS NOT NULL "
            "AND jsonb_typeof(error_detail) = 'object' "
            "AND octet_length(error_detail::text) <= 4096)",
            name="chk_jobs_error_detail",
        ),
        CheckConstraint("principal_type IN ('user','service')", name="chk_jobs_principal"),
        CheckConstraint(JOB_AUTHORITY_CHECK, name="chk_jobs_authority"),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="jobs_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "uq_jobs_live_dedupe",
            "workspace_id",
            "kind",
            "dedupe_key",
            unique=True,
            postgresql_where=text("state IN ('queued','running')"),
        ),
        Index(
            "idx_jobs_claim",
            "kind",
            "workspace_id",
            "enqueue_order",
            postgresql_where=text("state = 'queued'"),
        ),
        Index("idx_jobs_receipt", "receipt_id", postgresql_where=text("receipt_id IS NOT NULL")),
        Index(
            "idx_jobs_occupied",
            "workspace_id",
            postgresql_where=text("state = 'running' OR backend_pid IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[JobStateName] = mapped_column(
        String(12), nullable=False, server_default=text("'queued'")
    )
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    dedupe_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    enqueue_order: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("nextval('jobs_enqueue_order_seq'::regclass)"),
    )
    attempt_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    run_after: Mapped[datetime] = mapped_column(
        _TIME, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    sql_deadline_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    wall_deadline_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    backend_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    backend_start: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    backend_application_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    error_detail: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    control_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    receipt_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        _TIME, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)


guard_state_column(Job.state, JOB)
