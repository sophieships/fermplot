"""Immutable versions of an experiment's analysis declarations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    CheckConstraint,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.study_levels import FactorCoding, FactorStratum
from app.models.base import Base
from app.models.effects_captures import ExperimentAnalysisPlanEffectsPin

type AnalysisPlanCause = Literal["first_use", "revision"]


class ExperimentAnalysisPlanRevision(Base):
    """Full snapshot of the analysis plan and the conventions it pins."""

    __tablename__ = "experiment_analysis_plan_revisions"
    __table_args__ = (
        UniqueConstraint("experiment_id", "revision", name="uq_analysis_plan_experiment_revision"),
        UniqueConstraint(
            "id", "experiment_id", "workspace_id", name="uq_analysis_plan_revision_scope"
        ),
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
    has_control: Mapped[bool | None]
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
    effects_pins: Mapped[list[ExperimentAnalysisPlanEffectsPin]] = relationship(viewonly=True)
    factor_codings: Mapped[list[ExperimentAnalysisPlanFactorCoding]] = relationship(
        viewonly=True, order_by="ExperimentAnalysisPlanFactorCoding.factor_id"
    )
    interaction: Mapped[ExperimentAnalysisPlanInteraction | None] = relationship(viewonly=True)
    equivalence_targets: Mapped[list[ExperimentAnalysisPlanEquivalenceTarget]] = relationship(
        viewonly=True
    )
    response_limits: Mapped[list[ExperimentAnalysisPlanResponseLimit]] = relationship(viewonly=True)


class ExperimentAnalysisPlanFactorCoding(Base):
    """An immutable factor declaration within one analysis plan revision."""

    __tablename__ = "experiment_analysis_plan_factor_codings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "experiment_id", "workspace_id"],
            [
                "experiment_analysis_plan_revisions.id",
                "experiment_analysis_plan_revisions.experiment_id",
                "experiment_analysis_plan_revisions.workspace_id",
            ],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_coding_revision",
        ),
        ForeignKeyConstraint(
            ["factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definitions.id",
                "factor_definitions.experiment_id",
                "factor_definitions.workspace_id",
            ],
            name="fk_analysis_plan_coding_factor",
        ),
        CheckConstraint(
            "coding IN ('number', 'categories')", name="chk_analysis_plan_factor_coding"
        ),
        CheckConstraint(
            "(coding IS NOT NULL OR stratum IS NOT NULL OR control_name IS NOT NULL "
            "OR model_factor) "
            "AND (control_name IS NOT NULL OR control_value IS NULL) "
            "AND stratum IN ('whole_plot', 'sub_plot')",
            name="chk_analysis_plan_factor_stratum",
        ),
    )

    plan_revision_id: Mapped[UUID] = mapped_column(primary_key=True)
    factor_id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    control_name: Mapped[str | None] = mapped_column(Text)
    control_value: Mapped[str | None] = mapped_column(Text)
    coding: Mapped[FactorCoding | None] = mapped_column(Text)
    stratum: Mapped[FactorStratum | None] = mapped_column(Text)
    model_factor: Mapped[bool] = mapped_column(server_default=text("false"))


class ExperimentAnalysisPlanInteraction(Base):
    """An unordered pair of modeled factors selected for one immutable plan revision."""

    __tablename__ = "experiment_analysis_plan_interactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "experiment_id", "workspace_id"],
            [
                "experiment_analysis_plan_revisions.id",
                "experiment_analysis_plan_revisions.experiment_id",
                "experiment_analysis_plan_revisions.workspace_id",
            ],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_interaction_revision",
        ),
        *(
            ForeignKeyConstraint(
                [f"{side}_factor_id", "experiment_id", "workspace_id"],
                [
                    "factor_definitions.id",
                    "factor_definitions.experiment_id",
                    "factor_definitions.workspace_id",
                ],
                name=f"fk_analysis_plan_interaction_{side}",
            )
            for side in ("first", "second")
        ),
        CheckConstraint("first_factor_id < second_factor_id", name="chk_analysis_plan_interaction"),
    )

    plan_revision_id: Mapped[UUID] = mapped_column(primary_key=True)
    first_factor_id: Mapped[UUID]
    second_factor_id: Mapped[UUID]
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]


class ExperimentAnalysisPlanEquivalenceTarget(Base):
    """An immutable margin for one response contrast in an analysis plan revision."""

    __tablename__ = "experiment_analysis_plan_equivalence_targets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "experiment_id", "workspace_id"],
            [
                "experiment_analysis_plan_revisions.id",
                "experiment_analysis_plan_revisions.experiment_id",
                "experiment_analysis_plan_revisions.workspace_id",
            ],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_target_revision",
        ),
        ForeignKeyConstraint(
            ["response_id", "experiment_id", "workspace_id", "analysis_scale"],
            [
                "experiment_response_definitions.id",
                "experiment_response_definitions.experiment_id",
                "experiment_response_definitions.workspace_id",
                "experiment_response_definitions.analysis_scale",
            ],
            name="fk_analysis_plan_target_response",
        ),
        ForeignKeyConstraint(
            ["factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definitions.id",
                "factor_definitions.experiment_id",
                "factor_definitions.workspace_id",
            ],
            name="fk_analysis_plan_target_factor",
        ),
        CheckConstraint("level <> reference_level", name="chk_analysis_plan_target_levels"),
        CheckConstraint(
            "(analysis_scale = 'raw' AND low IS NOT NULL AND high IS NOT NULL "
            "AND low > '-Infinity' AND low < 0 AND high > 0 AND high < 'Infinity' "
            "AND ratio_low IS NULL AND ratio_high IS NULL) OR "
            "(analysis_scale = 'log' AND ratio_low IS NOT NULL AND ratio_high IS NOT NULL "
            "AND ratio_low > 0 AND ratio_low < 1 AND ratio_high > 1 AND ratio_high < 'Infinity' "
            "AND low IS NULL AND high IS NULL)",
            name="chk_analysis_plan_target_margin",
        ),
    )

    plan_revision_id: Mapped[UUID] = mapped_column(primary_key=True)
    response_id: Mapped[UUID] = mapped_column(primary_key=True)
    factor_id: Mapped[UUID] = mapped_column(primary_key=True)
    level: Mapped[str] = mapped_column(Text, primary_key=True)
    reference_level: Mapped[str] = mapped_column(Text, primary_key=True)
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    analysis_scale: Mapped[str] = mapped_column(Text)
    low: Mapped[float | None] = mapped_column(Double)
    high: Mapped[float | None] = mapped_column(Double)
    ratio_low: Mapped[float | None] = mapped_column(Double)
    ratio_high: Mapped[float | None] = mapped_column(Double)
    after_results: Mapped[bool]


class ExperimentAnalysisPlanResponseLimit(Base):
    """Immutable response limits and declaration timing within one plan revision."""

    __tablename__ = "experiment_analysis_plan_response_limits"
    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "experiment_id", "workspace_id"],
            [
                "experiment_analysis_plan_revisions.id",
                "experiment_analysis_plan_revisions.experiment_id",
                "experiment_analysis_plan_revisions.workspace_id",
            ],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_limit_revision",
        ),
        ForeignKeyConstraint(
            ["response_id", "experiment_id", "workspace_id", "analysis_scale"],
            [
                "experiment_response_definitions.id",
                "experiment_response_definitions.experiment_id",
                "experiment_response_definitions.workspace_id",
                "experiment_response_definitions.analysis_scale",
            ],
            name="fk_analysis_plan_limit_response",
        ),
        CheckConstraint(
            "(lower IS NOT NULL OR upper IS NOT NULL) AND "
            "(lower > '-Infinity' AND lower < 'Infinity') AND "
            "(upper > '-Infinity' AND upper < 'Infinity') AND lower < upper AND "
            "(analysis_scale <> 'log' OR (lower > 0 AND upper > 0))",
            name="chk_analysis_plan_limit_bounds",
        ),
    )

    plan_revision_id: Mapped[UUID] = mapped_column(primary_key=True)
    response_id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    analysis_scale: Mapped[str] = mapped_column(Text)
    lower: Mapped[float | None] = mapped_column(Double)
    upper: Mapped[float | None] = mapped_column(Double)
    after_results: Mapped[bool]
