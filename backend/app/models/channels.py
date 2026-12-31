"""Channel-array measurement storage: one row per channel per generation."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.quality import QUALITY_VALUES, MeasurementQuality
from app.models.base import Base
from app.models.core import ValueCondition, unit_resolution_check, vocabulary_check

CHANNEL_QUALITY_CODES: tuple[MeasurementQuality, ...] = QUALITY_VALUES
CHANNEL_VALUE_CONDITION_CODES: tuple[str, ...] = tuple(ValueCondition)


def _point_array(column: str, *, required: bool) -> str:
    shaped = f"array_ndims({column}) = 1 AND cardinality({column}) = point_count"
    return shaped if required else f"{column} IS NULL OR ({shaped})"


def _no_null_elements(column: str) -> str:
    return f"array_position({column}, NULL) IS NULL"


def _no_infinite_elements(column: str) -> str:
    return f"NOT ('Infinity'::float8 = ANY({column}) OR '-Infinity'::float8 = ANY({column}))"


def _sparse_codes(column: str, codes: Sequence[str]) -> str:
    allowed = ",".join(str(code) for code in range(len(codes)))
    return (
        f"{column} IS NULL OR ({column} <@ '{{{allowed}}}'::smallint[] "
        f"AND NOT {column} <@ '{{0}}'::smallint[])"
    )


def _object_or_null(column: str) -> str:
    return f"{column} IS NULL OR jsonb_typeof({column}) = 'object'"


class MeasurementChannel(Base):
    """One source channel of one ingestion generation, stored as equal-length point arrays.

    A row covers one (ingestion job, acquisition source segment, chunk). The point at array
    position ``i`` is the source cell (``data_source_id``, ``column_name``, ``row_index[i]``).
    The sparse arrays are NULL when every point is ordinary; their elements index
    ``CHANNEL_QUALITY_CODES`` and ``CHANNEL_VALUE_CONDITION_CODES``.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner.
        run_id: Run that owns the source and acquisition.
        data_source_id: Source whose retained file holds the channel.
        ingestion_job_id: Generation that wrote the row; a reprocess replaces it.
        acquisition_id: Recorded observation stream.
        acquisition_source_segment_id: Source channel assigned to the acquisition.
        chunk_no: Position of this row among the chunks of a long channel.
        column_name: Persisted parser column token of the source cells.
        measurement_type_id: Metric, absent while the source column awaits assignment.
        measurement_type_version: Metric definition version used for the generation.
        variable_name: Source variable name.
        variable_display_name: Source variable display name.
        unit_symbol: Unit symbol the readers display.
        unit_id: Canonical unit of ``value``.
        source_unit_id: Unit the source supplied, when resolved.
        unit_resolution: Persisted unit resolution state (``UnitResolutionState``).
        unit_evidence: Scientific unit evidence document of the generation.
        unit_review: Scientific unit reviews of the channel's points: ``groups`` of sorted
            row-index ranges (``rows``) that share one review and its ``manifest_digests``.
        metric_mapping_id: Column mapping of the same source the generation was normalized by;
            the mapping cannot be deleted while a committed channel row names it.
        time_source: Where the time basis came from; ``projected`` leaves ``ts_utc`` NULL.
        timezone: IANA timezone the naive source timestamps were placed in; NULL when every
            timestamp carried its own offset.
        time_hours: Elapsed hours of every point.
        value: Value of every point in the canonical unit; NaN or NULL when not finite.
        source_value: Value of every point as the source reported it, in ``source_unit_id``,
            NULL where the cell held no number. The whole array is NULL unless
            ``source_unit_id`` and ``unit_id`` are both set and differ.
        row_index: Source row of every point.
        ts_utc: Observed UTC instant of every point, NULL when time is projected.
        quality: Automatic quality code of every point, NULL when all are good.
        value_condition: Value condition code of every point, NULL when all are finite.
        flag_detail: Validation flags keyed by row index, NULL when no point is flagged.
        point_count: Number of points in every array.
        first_time_hours: Smallest elapsed hour.
        last_time_hours: Largest elapsed hour.
        min_value: Smallest finite value.
        max_value: Largest finite value.
        last_value: Finite value at the latest time.
        created_at: Timestamp of record creation.
    """

    __tablename__ = "measurement_channels"
    __table_args__ = (
        UniqueConstraint(
            "ingestion_job_id",
            "acquisition_source_segment_id",
            "chunk_no",
            name="uq_measurement_channels_generation_chunk",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="measurement_channels_run_id_fkey",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="measurement_channels_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["ingestion_job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="measurement_channels_ingestion_job_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="measurement_channels_acquisition_id_fkey",
        ),
        ForeignKeyConstraint(
            ["acquisition_source_segment_id", "acquisition_id", "data_source_id"],
            [
                "acquisition_source_segments.id",
                "acquisition_source_segments.acquisition_id",
                "acquisition_source_segments.data_source_id",
            ],
            name="measurement_channels_acquisition_source_segment_id_fkey",
        ),
        ForeignKeyConstraint(
            ["metric_mapping_id", "data_source_id"],
            ["metric_mappings.id", "metric_mappings.data_source_id"],
            name="measurement_channels_metric_mapping_id_fkey",
            # Deferred: a reprocess deletes the source's unconfirmed mappings before it
            # replaces the generation that names them, in one transaction.
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "measurement_type_id IS NOT NULL OR (metric_mapping_id IS NOT NULL AND "
            "variable_name IS NOT NULL AND measurement_type_version IS NULL AND "
            "unit_id IS NULL AND source_unit_id IS NULL AND "
            "unit_evidence IS NULL AND unit_review IS NULL)",
            name="chk_measurement_channels_unassigned",
        ),
        CheckConstraint("chunk_no >= 0", name="chk_measurement_channels_chunk_no"),
        CheckConstraint(
            "point_count >= 1",
            name="chk_measurement_channels_point_count",
        ),
        CheckConstraint(
            " AND ".join(
                [
                    _point_array("time_hours", required=True),
                    _point_array("value", required=True),
                    _point_array("row_index", required=True),
                    *(
                        f"({_point_array(column, required=False)})"
                        for column in ("ts_utc", "quality", "value_condition")
                    ),
                ]
            ),
            name="chk_measurement_channels_point_arrays",
        ),
        CheckConstraint(
            f"{_no_null_elements('time_hours')} AND {_no_infinite_elements('time_hours')}",
            name="chk_measurement_channels_time_hours",
        ),
        CheckConstraint(
            f"{_no_null_elements('row_index')} AND 0 <= ALL(row_index)",
            name="chk_measurement_channels_row_index",
        ),
        CheckConstraint(
            _no_infinite_elements("value"), name="chk_measurement_channels_value_not_infinite"
        ),
        CheckConstraint(
            f"value_condition IS NOT NULL OR ({_no_null_elements('value')} "
            "AND NOT 'NaN'::float8 = ANY(value))",
            name="chk_measurement_channels_finite_values",
        ),
        CheckConstraint(
            f"source_value IS NULL OR ({_point_array('source_value', required=True)} "
            "AND source_unit_id IS NOT NULL AND unit_id IS NOT NULL "
            "AND source_unit_id <> unit_id "
            f"AND {_no_infinite_elements('source_value')} "
            "AND NOT 'NaN'::float8 = ANY(source_value))",
            name="chk_measurement_channels_source_value",
        ),
        CheckConstraint(
            "ts_utc IS NULL OR time_source IS DISTINCT FROM 'projected'",
            name="chk_measurement_channels_ts_utc",
        ),
        CheckConstraint(
            _sparse_codes("quality", CHANNEL_QUALITY_CODES),
            name="chk_measurement_channels_quality",
        ),
        CheckConstraint(
            _sparse_codes("value_condition", CHANNEL_VALUE_CONDITION_CODES),
            name="chk_measurement_channels_value_condition",
        ),
        CheckConstraint(
            f"({_object_or_null('flag_detail')}) AND flag_detail IS DISTINCT FROM '{{}}'::jsonb",
            name="chk_measurement_channels_flag_detail",
        ),
        CheckConstraint(
            f"({_object_or_null('unit_evidence')}) AND ({_object_or_null('unit_review')})",
            name="chk_measurement_channels_unit_documents",
        ),
        CheckConstraint(
            unit_resolution_check("unit_resolution"),
            name="chk_measurement_channels_unit_resolution",
        ),
        Index("idx_measurement_channels_run_type", "run_id", "measurement_type_id"),
        Index("idx_measurement_channels_workspace_run", "workspace_id", "run_id"),
        Index("idx_measurement_channels_data_source_id", "data_source_id"),
        Index("idx_measurement_channels_acquisition_id", "acquisition_id"),
        Index(
            "idx_measurement_channels_acquisition_source_segment_id",
            "acquisition_source_segment_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ingestion_job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    acquisition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    acquisition_source_segment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    chunk_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    column_name: Mapped[str] = mapped_column(String(255), nullable=False)
    measurement_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=True
    )
    measurement_type_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    variable_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    variable_display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit_symbol: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    source_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    unit_resolution: Mapped[str] = mapped_column(String(20), nullable=False)
    unit_evidence: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    unit_review: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    metric_mapping_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    time_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    time_hours: Mapped[list[float]] = mapped_column(ARRAY(Float), nullable=False)
    value: Mapped[list[float]] = mapped_column(ARRAY(Float), nullable=False)
    source_value: Mapped[list[float | None] | None] = mapped_column(ARRAY(Float), nullable=True)
    row_index: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    ts_utc: Mapped[list[datetime] | None] = mapped_column(
        ARRAY(TIMESTAMP(timezone=True)), nullable=True
    )
    quality: Mapped[list[int] | None] = mapped_column(ARRAY(SmallInteger), nullable=True)
    value_condition: Mapped[list[int] | None] = mapped_column(ARRAY(SmallInteger), nullable=True)
    flag_detail: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    point_count: Mapped[int] = mapped_column(Integer, nullable=False)
    first_time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    last_time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    min_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class MeasurementPointOverride(Base):
    """What one curation action set on one source cell, applied over channel rows at read.

    The cell is (``data_source_id``, ``column_name``, ``row_index``), so a row names no
    generation and outlives a reprocess. A NULL ``quality`` or ``value`` leaves that field
    of the point as it was (``docs/contracts/measurement-rw.md``, "Point overrides").

    Attributes:
        curation_action_id: Curation action that set the override; deleting it deletes the row.
        workspace_id: Required direct workspace owner, shared with the action and the source.
        data_source_id: Source whose retained file holds the cell.
        column_name: Persisted parser column token of the cell.
        row_index: Source row of the cell.
        quality: Quality the action set, NULL when it set none.
        value: Finite value the action set in the channel's canonical unit, NULL when it set none.
    """

    __tablename__ = "measurement_point_overrides"
    __table_args__ = (
        ForeignKeyConstraint(
            ["curation_action_id", "workspace_id"],
            ["curation_actions.id", "curation_actions.workspace_id"],
            name="measurement_point_overrides_curation_action_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="measurement_point_overrides_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint("row_index >= 0", name="chk_measurement_point_overrides_row_index"),
        CheckConstraint(
            "quality IS NOT NULL OR value IS NOT NULL",
            name="chk_measurement_point_overrides_sets_a_field",
        ),
        CheckConstraint(
            f"quality IS NULL OR {vocabulary_check('quality', QUALITY_VALUES)}",
            name="chk_measurement_point_overrides_quality",
        ),
        CheckConstraint(
            "value IS NULL OR value NOT IN "
            "('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)",
            name="chk_measurement_point_overrides_value_finite",
        ),
        Index(
            "idx_measurement_point_overrides_source_cell",
            "data_source_id",
            "column_name",
            "row_index",
        ),
    )

    curation_action_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    column_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    row_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    quality: Mapped[str | None] = mapped_column(String(20), nullable=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)


class RemovedSourceRow(Base):
    """A row held outside the live generation until its file is put back."""

    __tablename__ = "removed_source_rows"
    __table_args__ = (
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="fk_removed_source_owner",
            ondelete="CASCADE",
        ),
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    row_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[uuid.UUID]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
