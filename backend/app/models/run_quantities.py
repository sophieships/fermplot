"""Run quantities and the response jobs that compute them."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RunQuantity(Base):
    """One computation request, with the declaration and dependency pins it reviewed.

    The first job identifies the quantity. A new declaration starts a new version.
    Recomputations retain that version and replace only the active job.
    """

    __tablename__ = "run_quantities"
    __table_args__ = (
        UniqueConstraint("id", "run_id", "workspace_id", name="uq_quantity_job_run"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"], ["runs.id", "runs.workspace_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["id", "workspace_id"], ["jobs.id", "jobs.workspace_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["quantity_id", "run_id", "workspace_id"],
            ["run_quantities.id", "run_quantities.run_id", "run_quantities.workspace_id"],
        ),
        ForeignKeyConstraint(
            ["spec_version_id", "run_id", "workspace_id"],
            ["run_quantities.id", "run_quantities.run_id", "run_quantities.workspace_id"],
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.run_id", "analysis_runs.workspace_id"],
        ),
        ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
        ),
        CheckConstraint(
            "(analysis_run_id IS NULL) = (analysis_result_id IS NULL)",
            name="chk_quantity_publication",
        ),
        Index(
            "uq_quantity_active",
            "quantity_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
        Index(
            "uq_quantity_name",
            "run_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
        Index("idx_quantity_history", "run_id", "quantity_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID]
    run_id: Mapped[UUID]
    quantity_id: Mapped[UUID]
    spec_version_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(100))
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    method: Mapped[str] = mapped_column(String(64))
    run_data_revision: Mapped[int] = mapped_column(BigInteger)
    catalogue_epoch: Mapped[int] = mapped_column(BigInteger)
    plan_registration_id: Mapped[UUID] = mapped_column(
        ForeignKey("pilot_catalogue_registrations.id")
    )
    implementation_digest: Mapped[str] = mapped_column(String(64))
    resolver_implementation_digest: Mapped[str] = mapped_column(String(64))
    analysis_run_id: Mapped[UUID | None]
    analysis_result_id: Mapped[UUID | None]
    closed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
