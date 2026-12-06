"""Analysis executions and their results."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text

from app.models.base import Base
from app.models.core import vocabulary_check


class AnalysisRunStatus(StrEnum):
    """Status of one persisted analysis execution; every writer records a finished run."""

    COMPLETED = "completed"


class AnalysisRun(Base):
    """Persisted execution record for reproducible analysis results.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner.
        run_id: Optional run linked through analyzed measurements.
        input_manifest_id: Immutable retained input manifest for scientific scalar executions.
        analysis_type: Analysis family executed.
        method_version: Versioned calculation method identifier.
        parameters: JSONB request parameters.
        input_query: JSONB description of the selected input data.
        quality_filter: JSONB quality values included in the run.
        warnings: JSONB non-fatal analysis warnings.
        status: Execution status, one of ``AnalysisRunStatus``.
        created_at: Timestamp of analysis execution.
        created_by: Actor who created the analysis run.
        release: Image tag of the release that computed it; null outside a container.
    """

    __tablename__ = "analysis_runs"
    __table_args__ = (
        UniqueConstraint("input_manifest_id", name="uq_analysis_run_input_manifest"),
        UniqueConstraint("id", "input_manifest_id", name="uq_analysis_runs_id_manifest"),
        UniqueConstraint("id", "run_id", "workspace_id", name="uq_analysis_runs_id_run_workspace"),
        ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["scientific_input_manifests.id", "scientific_input_manifests.workspace_id"],
            name="analysis_run_input_manifest_fkey",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(analysis_type = 'scientific_scalar') = (input_manifest_id IS NOT NULL) "
            "AND (input_manifest_id IS NULL OR (status = 'completed' AND run_id IS NOT NULL))",
            name="chk_analysis_run_scientific_manifest",
        ),
        CheckConstraint(
            vocabulary_check("status", AnalysisRunStatus), name="chk_analysis_runs_status"
        ),
        Index("idx_analysis_runs_run_id", "run_id"),
        Index("idx_analysis_runs_created_at", "created_at"),
        UniqueConstraint("id", "workspace_id", name="uq_analysis_runs_id_workspace"),
        Index("idx_analysis_runs_workspace_created", "workspace_id", "created_at"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="analysis_runs_run_id_fkey",
            ondelete="SET NULL (run_id)",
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
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    input_manifest_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    analysis_type: Mapped[str] = mapped_column(String(50), nullable=False)
    method_version: Mapped[str] = mapped_column(String(100), nullable=False)
    parameters: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    input_query: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    quality_filter: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    warnings: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="completed")
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    release: Mapped[str | None] = mapped_column(String(128), nullable=True)

    results = relationship(
        "AnalysisResult",
        back_populates="analysis_run",
        cascade="all, delete-orphan",
    )


class AnalysisResult(Base):
    """Persisted output from one analysis calculation.

    Attributes:
        id: Primary key UUID.
        analysis_run_id: Parent analysis execution.
        result_type: Result family; retained execution writes ``scientific_scalar``.
        measurement_type_id: Optional metric identity associated with the output.
        variable_code: Selected variable code.
        variable_display_name: Selected variable display name.
        scalar_outputs: JSONB scalar result values.
        series_outputs: JSONB time-series result values.
        window_outputs: JSONB selected analysis windows.
        warnings: JSONB result-specific warnings.
        catalogue_digest: Content digest of the catalogue rows a scalar result consumed.
        plan_approval_digest: Content digest of the approval a scalar result consumed.
        created_at: Timestamp of result creation.
    """

    __tablename__ = "analysis_results"
    __table_args__ = (
        UniqueConstraint("id", "analysis_run_id", name="uq_analysis_results_id_run"),
        Index("idx_analysis_results_run_id", "analysis_run_id"),
        Index("idx_analysis_results_type", "result_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    result_type: Mapped[str] = mapped_column(String(50), nullable=False)
    measurement_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id", ondelete="SET NULL"), nullable=True
    )
    variable_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    variable_display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    scalar_outputs: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    series_outputs: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    window_outputs: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    warnings: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    catalogue_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    plan_approval_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    analysis_run = relationship("AnalysisRun", back_populates="results")
