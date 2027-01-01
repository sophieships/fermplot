"""Runs: one fermentation or bioprocess run and how its time origin was established."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text

from app.core.record_producers import OriginKind
from app.core.run_status import RUN_STATUS, RunStatus
from app.core.state_machine import guard_state_column
from app.models.base import Base
from app.models.core import vocabulary_check

if TYPE_CHECKING:
    from app.models.organisms import Organism


class RunOriginKind(StrEnum):
    """How the absolute origin of a run was established."""

    DECLARED = "declared"
    DERIVED = "derived"


class RunTemplate(Base):
    """Workspace recipe snapshot with a live reference to the assigned equipment."""

    __tablename__ = "run_templates"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_run_templates_id_workspace"),
        ForeignKeyConstraint(
            ["vessel_id", "workspace_id"],
            ["vessels.id", "vessels.workspace_id"],
            name="run_templates_vessel_fkey",
        ),
        Index("uq_run_templates_name", "workspace_id", text("lower(name)"), unique=True),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT")
    )
    vessel_id: Mapped[uuid.UUID | None]
    name: Mapped[str] = mapped_column(String(255))
    record_revision: Mapped[int] = mapped_column(BigInteger, server_default="1")
    setup: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class Run(Base):
    """One fermentation or bioprocess run, optionally grouped under an Experiment.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        experiment_id: Optional reference to parent experiment.
        template_id: Workspace template used to start this run.
        vessel_id: Optional vessel in the run's workspace.
        name: Run name/identifier.
        description: Run description.
        status: Run status (draft, running, completed, archived).
        timezone: IANA timezone for this run's data.
        origin_ts_utc: Absolute UTC instant from which elapsed hours are measured.
        origin_kind: Whether the origin was declared or derived from source timestamps.
        run_start_ts_utc: Run start timestamp in UTC.
        run_end_ts_utc: Run end timestamp in UTC.
        run_metadata: JSONB for flexible metadata.
        operation_mode: Catalog code for the declared operating regime.
        operation_mode_origin: Evidence for the declared operating regime.
        organism_code: Optional code of the catalogue organism the run grew.
        strain: Optional free-text strain or cell line inside the organism.
        ph_calibration_buffers: Declared pH buffer values for the inline probe.
        do_calibration: Declared dissolved oxygen calibration conditions.
        scale_window: Equipment reporting interval and stated conditions.
        data_revision: Monotonic freshness identity for persisted scientific plot inputs.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_runs_id_workspace"),
        CheckConstraint(
            "data_revision >= 0",
            name="chk_runs_data_revision_nonnegative",
        ),
        CheckConstraint(vocabulary_check("status", RunStatus), name="chk_runs_status"),
        CheckConstraint(
            "(origin_ts_utc IS NULL AND origin_kind IS NULL) OR "
            "(origin_ts_utc IS NOT NULL AND origin_kind IN ('declared', 'derived'))",
            name="chk_runs_origin_coherent",
        ),
        CheckConstraint(
            "strain IS NULL OR (strain = btrim(strain) AND length(strain) > 0)",
            name="chk_runs_strain_trimmed",
        ),
        CheckConstraint(
            "strain IS NULL OR organism_code IS NOT NULL",
            name="chk_runs_strain_needs_organism",
        ),
        Index(
            "idx_runs_workspace_created_id",
            "workspace_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "idx_runs_workspace_status_created",
            "workspace_id",
            "status",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "idx_runs_workspace_seed",
            "workspace_id",
            text(
                "(CASE WHEN jsonb_typeof(metadata -> 'seed') = 'number' "
                "AND (metadata ->> 'seed') ~ '^-?[0-9]+$' "
                "AND (metadata ->> 'seed')::numeric >= -9223372036854775808 "
                "AND (metadata ->> 'seed')::numeric <= 9223372036854775807 "
                "THEN (metadata ->> 'seed')::bigint ELSE NULL END)"
            ),
        ),
        Index(
            "idx_runs_metadata_tags_gin",
            text("(metadata -> 'tags') jsonb_path_ops"),
            postgresql_using="gin",
        ),
        Index(
            "uq_runs_workspace_corpus_run_key",
            "workspace_id",
            text("(metadata ->> 'corpus_run_key')"),
            unique=True,
            postgresql_where=text(
                "metadata ? 'corpus_run_key' AND length(metadata ->> 'corpus_run_key') > 0"
            ),
        ),
        Index("idx_runs_workspace_name", "workspace_id", "name"),
        ForeignKeyConstraint(
            ["template_id", "workspace_id"],
            ["run_templates.id", "run_templates.workspace_id"],
            name="runs_template_fkey",
        ),
        Index("idx_runs_experiment_id", "experiment_id"),
        Index("idx_runs_status", "status"),
        Index(
            "idx_runs_workspace_vessel",
            "workspace_id",
            "vessel_id",
            postgresql_where=text("vessel_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["vessel_id", "workspace_id"],
            ["vessels.id", "vessels.workspace_id"],
            name="runs_vessel_id_fkey",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="runs_experiment_id_fkey",
            ondelete="SET NULL (experiment_id)",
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
    template_id: Mapped[uuid.UUID | None]
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    vessel_id: Mapped[uuid.UUID | None]
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="draft")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    origin_kind: Mapped[OriginKind | None] = mapped_column(String(20), nullable=True)
    run_start_ts_utc: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    run_end_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    duration_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    run_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    operation_mode: Mapped[str | None] = mapped_column(ForeignKey("operation_modes.code"))
    operation_mode_origin: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    organism_code: Mapped[str | None] = mapped_column(
        String(50),
        ForeignKey("organisms.code", ondelete="RESTRICT", name="runs_organism_code_fkey"),
        nullable=True,
    )
    strain: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ph_calibration_buffers: Mapped[list[Decimal] | None] = mapped_column(ARRAY(Numeric()))
    do_calibration: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    scale_window: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    data_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )

    organism: Mapped["Organism | None"] = relationship()


guard_state_column(Run.status, RUN_STATUS)


class SeedLink(Base):
    """One inoculation into a run from a recorded run or a named external bank."""

    __tablename__ = "seed_links"
    __table_args__ = (
        *(
            ForeignKeyConstraint(
                [column, "workspace_id"],
                ["runs.id", "runs.workspace_id"],
                name=f"seed_links_{column}_fkey",
                ondelete="CASCADE",
            )
            for column in ("run_id", "source_run_id")
        ),
        CheckConstraint(
            "(source_run_id IS NULL AND bank IS NOT NULL AND btrim(bank) <> '') OR "
            "(source_run_id IS NOT NULL AND bank IS NULL AND lot IS NULL AND passage IS NULL)",
            name="chk_seed_link_source",
        ),
        CheckConstraint(
            "passage >= 0 AND volume_ml > 0 AND volume_ml < 'Infinity'", name="chk_seed_link_values"
        ),
        UniqueConstraint(
            "run_id",
            "source_run_id",
            "bank",
            "lot",
            "passage",
            "transferred_at",
            name="uq_seed_link",
            postgresql_nulls_not_distinct=True,
        ),
        Index("idx_seed_links_source", "workspace_id", "source_run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[uuid.UUID]
    run_id: Mapped[uuid.UUID]
    source_run_id: Mapped[uuid.UUID | None]
    bank: Mapped[str | None] = mapped_column(String(200))
    lot: Mapped[str | None] = mapped_column(String(200))
    passage: Mapped[int | None]
    transferred_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    volume_ml: Mapped[float | None]
