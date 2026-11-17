"""The preparation slot typed queries, previews and materialization jobs share."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class ScientificPreparationAdmission(Base):
    """One admitted interactive preparation slot with an absolute expiry.

    Attributes:
        id: Admission identity.
        workspace_id: Workspace whose per-minute and concurrent limits apply.
        principal_id: Principal whose per-minute and concurrent limits apply.
        token: Caller-held token proving this admission.
        admitted_at: Admission time, counted against the previous 60 seconds.
        expires_at: Absolute expiry after which the slot no longer counts.
        finished_at: Explicit completion, releasing the slot early.
        job_id: Job whose claim holds the slot, when a job does.
    """

    __tablename__ = "scientific_preparation_admissions"
    __table_args__ = (
        UniqueConstraint("token", name="uq_scientific_preparation_admissions_token"),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="scientific_preparation_admissions_job_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "expires_at > admitted_at AND (finished_at IS NULL OR finished_at >= admitted_at)",
            name="chk_scientific_preparation_admissions_times",
        ),
        Index(
            "idx_scientific_preparation_admissions_workspace",
            "workspace_id",
            "admitted_at",
        ),
        Index(
            "idx_scientific_preparation_admissions_principal",
            "principal_id",
            "admitted_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    admitted_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
