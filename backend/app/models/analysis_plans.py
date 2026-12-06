"""Immutable versions of an experiment's analysis declarations."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

type AnalysisPlanCause = Literal["first_use", "revision"]


class ExperimentAnalysisPlanRevision(Base):
    """Full snapshot of the analysis plan and the conventions it pins."""

    __tablename__ = "experiment_analysis_plan_revisions"
    __table_args__ = (
        UniqueConstraint("experiment_id", "revision", name="uq_analysis_plan_experiment_revision"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            ondelete="CASCADE",
            name="fk_analysis_plan_experiment",
        ),
        ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_change",
        ),
        CheckConstraint(
            "revision >= 1 AND cause IN ('first_use', 'revision') AND "
            "(cause = 'first_use') = (revision = 1) AND "
            "(cause = 'first_use') = (first_use_operation IS NOT NULL)",
            name="chk_analysis_plan_revision",
        ),
        CheckConstraint(
            "(first_use_operation IS NOT DISTINCT FROM 'backfill') = (change_id IS NULL)",
            name="chk_analysis_plan_change",
        ),
        CheckConstraint(
            "NOT correction OR (correction_evidence IS NOT NULL "
            "AND correction_evidence ~ '[^[:space:]]')",
            name="chk_analysis_plan_correction",
        ),
        CheckConstraint(
            "jsonb_typeof(results_evidence) = 'object' AND "
            "after_results = (results_evidence <> '{}'::jsonb)",
            name="chk_analysis_plan_results",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    experiment_id: Mapped[UUID]
    revision: Mapped[int]
    document: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    document_digest: Mapped[str]
    convention_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("analysis_convention_versions.id", ondelete="RESTRICT")
    )
    cause: Mapped[AnalysisPlanCause] = mapped_column(Text)
    first_use_operation: Mapped[str | None] = mapped_column(Text)
    after_results: Mapped[bool]
    results_evidence: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    correction: Mapped[bool]
    correction_evidence: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    change_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
