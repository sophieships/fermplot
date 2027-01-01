"""Delegated credential identities, resource scope and usage records for workspace authority."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Literal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base
from app.models.core import vocabulary_check

DelegatedRoleCeilingName = Literal["viewer", "technician", "scientist"]
DelegatedScopeName = Literal[
    "data:read",
    "experiments:read",
    "experiments:draft",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
    "export:read",
    "files:stage",
]


class DelegatedResourceMode(StrEnum):
    """Whether a delegated credential covers a whole workspace or a fixed run list."""

    WORKSPACE = "workspace"
    RUNS = "runs"


class DelegatedScope(StrEnum):
    """Grants a delegated credential may carry."""

    DATA_READ = "data:read"
    EXPERIMENTS_READ = "experiments:read"
    EXPERIMENTS_DRAFT = "experiments:draft"
    ARTIFACTS_READ = "artifacts:read"
    ARTIFACTS_DRAFT = "artifacts:draft"
    TEMPLATES_READ = "templates:read"
    FILES_STAGE = "files:stage"
    EXPORT_READ = "export:read"


DELEGATED_FIXED_RUN_MIN = 1
DELEGATED_FIXED_RUN_MAX = 12


class CredentialRevocationReason(StrEnum):
    """Why a delegated credential was revoked; ``workspace_quarantined`` came from a migration."""

    REVOKED_BY_HOLDER = "revoked_by_holder"
    REVOKED_BY_WORKSPACE_ADMIN = "revoked_by_workspace_admin"
    REVOKED_BY_PLATFORM_ADMIN = "revoked_by_platform_admin"
    MEMBERSHIP_REVOKED = "membership_revoked"
    USER_DEACTIVATED = "user_deactivated"
    WORKSPACE_ARCHIVED = "workspace_archived"
    WORKSPACE_QUARANTINED = "workspace_quarantined"


class DelegatedCredential(Base):
    """One hash-only delegated credential; the secret exists only in the create response.

    Authority is never carried in the credential. Every request intersects the live
    workspace membership with the columns here, so a promotion cannot raise the
    issue-time ``role_ceiling`` and a revocation applies to work already in flight.

    Attributes:
        id: Primary key UUID, also the public token identifier clients revoke by.
        workspace_id: The single workspace this credential can select.
        user_id: The human whose live membership the credential borrows.
        name: Human-supplied label shown in the settings list.
        secret_hash: SHA-256 hex digest of the presented secret; the lookup key.
        fingerprint: Public non-invertible digest of ``secret_hash`` for display
            and for naming the credential in queued work.
        role_ceiling: Issue-time role the effective role is clamped down to.
        resource_mode: ``workspace`` or the fixed ``runs`` allow-list.
        issued_at: When the secret was minted.
        expires_at: Hard expiry; checked live on every request.
        revoked_at: When the credential was revoked; NULL while live.
        revoked_reason: One of ``CredentialRevocationReason``; NULL while live.
    """

    __tablename__ = "delegated_credentials"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_delegated_credentials_id_workspace"),
        CheckConstraint(
            vocabulary_check("resource_mode", DelegatedResourceMode),
            name="chk_delegated_credentials_resource_mode",
        ),
        CheckConstraint(
            "role_ceiling IN ('viewer', 'technician', 'scientist')",
            name="chk_delegated_credentials_role_ceiling",
        ),
        CheckConstraint(
            "secret_hash ~ '^[0-9a-f]{64}$'",
            name="chk_delegated_credentials_secret_hash",
        ),
        CheckConstraint(
            "fingerprint = left(encode(sha256(decode(secret_hash, 'escape')), 'hex'), 16)",
            name="chk_delegated_credentials_fingerprint",
        ),
        CheckConstraint(
            "expires_at > issued_at",
            name="chk_delegated_credentials_expiry_after_issue",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="chk_delegated_credentials_revocation_coherent",
        ),
        CheckConstraint(
            vocabulary_check("revoked_reason", CredentialRevocationReason),
            name="chk_delegated_credentials_revoked_reason",
        ),
        Index(
            "idx_delegated_credentials_user_workspace_live",
            "user_id",
            "workspace_id",
            "revoked_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    fingerprint: Mapped[str] = mapped_column(String(16), nullable=False)
    role_ceiling: Mapped[DelegatedRoleCeilingName] = mapped_column(String(50), nullable=False)
    resource_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)


class DelegatedCredentialScope(Base):
    """One granted scope of a delegated credential, stored as a row so grants stay auditable.

    Attributes:
        credential_id: The credential carrying the scope.
        scope: Member of ``DelegatedScope``.
    """

    __tablename__ = "delegated_credential_scopes"
    __table_args__ = (
        CheckConstraint(
            vocabulary_check("scope", DelegatedScope),
            name="chk_delegated_credential_scopes_scope",
        ),
    )

    credential_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delegated_credentials.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope: Mapped[DelegatedScopeName] = mapped_column(String(32), primary_key=True)


class DelegatedCredentialRun(Base):
    """One run a fixed-run credential may read; the list never grows with study membership.

    The composite foreign keys make the shared workspace a database fact, so a run
    from another workspace cannot enter an allow-list through an application bug.

    Attributes:
        credential_id: The fixed-run credential.
        run_id: The visible run.
        workspace_id: Workspace both rows must already belong to.
    """

    __tablename__ = "delegated_credential_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["credential_id", "workspace_id"],
            ["delegated_credentials.id", "delegated_credentials.workspace_id"],
            name="delegated_credential_runs_credential_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="delegated_credential_runs_run_id_fkey",
            ondelete="CASCADE",
        ),
        Index("idx_delegated_credential_runs_run", "run_id"),
    )

    credential_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)


class DelegatedCredentialUsage(Base):
    """Bounded last-use record, kept off the credential row that every request share-locks.

    A request holds ``FOR SHARE`` on its credential while it resolves, so a concurrent
    revocation serializes against that read. Writing last-use to the same row would need
    its exclusive lock and would deadlock two concurrent requests, so it lives here and is
    written on its own connection at most once per ``DELEGATED_LAST_USE_INTERVAL``.

    Attributes:
        credential_id: The credential that was presented.
        last_used_at: Start of the most recent interval in which it was presented.
    """

    __tablename__ = "delegated_credential_usage"

    credential_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delegated_credentials.id", ondelete="CASCADE"),
        primary_key=True,
    )
    last_used_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
