"""A run's declared working-volume source and its density and evaporation inputs."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class RunVolumeSource(Base):
    """The one declared source of a run's working volume; removing it deletes the row.

    A ``weight_over_density`` row states that its broth-mass channel is tared and carries
    its density in one of three forms, always in g/L: the channel of a density metric
    (``series``), one measured value with the elapsed hours it holds for, both ends
    included (``value``), or a declared constant with the text that says where it comes
    from (``constant``). Measured and reconstructed sources can also carry a density.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner, the run's.
        run_id: Run whose working volume is declared; one declaration per run.
        source: ``measured``, ``weight_over_density``, ``controller`` or ``reconstructed``.
        reading: What a ``measured`` probe reads: ``ungassed_volume`` or ``gassed_level``.
        metric_id: Metric whose channel on the run holds the volume, or for
            ``weight_over_density`` the broth mass.
        broth_mass_tared: True on a ``weight_over_density`` row: the channel has the
            empty vessel and what hangs on it taken off.
        density_form: ``series``, ``value`` or ``constant`` when a density is declared.
        density_metric_id: Density metric whose channel holds a ``series`` density.
        density_g_per_l: A ``value`` or ``constant`` density in g/L.
        density_start_hours: First elapsed hour a ``value`` density holds for.
        density_end_hours: Last elapsed hour a ``value`` density holds for.
        density_source: Where a ``constant`` density comes from; never blank.
        gas_and_evaporation: Whether reconstructed volume already includes both terms.
        evaporation_metric_id: Metric holding cumulative evaporated mass in grams.
        evaporation_g_per_h: A constant evaporation rate when no metric is declared.
        evaporation_source: The source of a constant evaporation rate.
        liquid_fraction: The fraction of working volume occupied by liquid.
        principal_id: Principal who declared it.
        actor_name: That principal's audit name at the declaration.
        declared_at: Instant of the declaration.
    """

    __tablename__ = "run_volume_sources"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_run_volume_sources_run"),
        CheckConstraint(
            "liquid_fraction > 0 AND liquid_fraction <= 1",
            name="chk_run_volume_sources_liquid_fraction",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="run_volume_sources_run_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "source IN ('measured', 'weight_over_density', 'controller', 'reconstructed')",
            name="chk_run_volume_sources_source",
        ),
        CheckConstraint(
            "(source = 'measured') = (reading IS NOT NULL) "
            "AND (reading IS NULL OR reading IN ('ungassed_volume', 'gassed_level'))",
            name="chk_run_volume_sources_reading",
        ),
        CheckConstraint(
            "(source = 'weight_over_density') = (broth_mass_tared IS NOT NULL) "
            "AND broth_mass_tared IS NOT FALSE",
            name="chk_run_volume_sources_tared",
        ),
        CheckConstraint(
            "(source <> 'weight_over_density' OR density_form IS NOT NULL) "
            "AND (source <> 'controller' OR density_form IS NULL) "
            "AND (density_form IS NULL OR density_form IN ('series', 'value', 'constant'))",
            name="chk_run_volume_sources_density_form",
        ),
        CheckConstraint(
            "(density_form IS NOT DISTINCT FROM 'series') = (density_metric_id IS NOT NULL) "
            "AND COALESCE(density_form IN ('value', 'constant'), false) "
            "= (density_g_per_l IS NOT NULL) "
            "AND (density_form IS NOT DISTINCT FROM 'value') = (density_start_hours IS NOT NULL) "
            "AND (density_form IS NOT DISTINCT FROM 'value') = (density_end_hours IS NOT NULL) "
            "AND (density_form IS NOT DISTINCT FROM 'constant') = (density_source IS NOT NULL)",
            name="chk_run_volume_sources_density_fields",
        ),
        CheckConstraint(
            "density_start_hours IS NULL OR density_start_hours <= density_end_hours",
            name="chk_run_volume_sources_density_range",
        ),
        CheckConstraint(
            "density_g_per_l IS NULL OR density_g_per_l > 0",
            name="chk_run_volume_sources_density_positive",
        ),
        CheckConstraint(
            "density_source IS NULL OR length(btrim(density_source)) > 0",
            name="chk_run_volume_sources_density_source",
        ),
        CheckConstraint(
            "(source = 'reconstructed') = (gas_and_evaporation IS NOT NULL) "
            "AND gas_and_evaporation IN ('counted', 'not_counted')",
            name="chk_run_volume_sources_gas_and_evaporation",
        ),
        CheckConstraint(
            "(source <> 'controller' OR "
            "(evaporation_metric_id IS NULL AND evaporation_g_per_h IS NULL)) "
            "AND (evaporation_g_per_h IS NOT NULL) = (evaporation_source IS NOT NULL) "
            "AND (evaporation_g_per_h IS NULL OR "
            "(evaporation_metric_id IS NULL AND evaporation_g_per_h >= 0 "
            "AND evaporation_g_per_h < 'Infinity'::float8 "
            "AND length(btrim(evaporation_source)) > 0))",
            name="chk_run_volume_sources_evaporation",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    reading: Mapped[str | None] = mapped_column(String(32), nullable=True)
    metric_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    broth_mass_tared: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    density_form: Mapped[str | None] = mapped_column(String(16), nullable=True)
    density_metric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=True
    )
    density_g_per_l: Mapped[float | None] = mapped_column(Float, nullable=True)
    density_start_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    density_end_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    density_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    gas_and_evaporation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    evaporation_metric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=True
    )
    evaporation_g_per_h: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaporation_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    liquid_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
