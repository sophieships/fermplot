"""Channel-array measurement storage: one row per channel per generation, and point overrides."""

from collections.abc import Sequence

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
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
from sqlalchemy.sql import text

from app.core.quality import QUALITY_VALUES
from app.models.base import Base
from app.models.core import ValueCondition, unit_resolution_check, vocabulary_check

CHANNEL_QUALITY_CODES: tuple[str, ...] = QUALITY_VALUES
CHANNEL_VALUE_CONDITION_CODES: tuple[str, ...] = tuple(ValueCondition)
CHANNEL_POINT_LIMIT = 100_000


def _point_array(column: str, *, required: bool) -> str:
    shaped = f"array_ndims({column}) = 1 AND cardinality({column}) = point_count"
    return shaped if required else f"{column} IS NULL OR ({shaped})"


def _no_null_elements(column: str) -> str:
    return f"array_position({column}, NULL) IS NULL"


def _no_infinite_elements(column: str) -> str:
    return (
        f"NOT ('Infinity'::float8 = ANY({column}) OR '-Infinity'::float8 = ANY({column}))"
    )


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
        measurement_type_id: Metric the channel was normalized to.
        measurement_type_version: Metric definition version used for the generation.
        variable_name: Source variable name.
        variable_display_name: Source variable display name.
        unit_symbol: Unit symbol the readers display.
        unit_id: Canonical unit of ``value``.
        source_unit_id: Unit the source supplied, when resolved.
        unit_resolution: Persisted unit resolution state (``UnitResolutionState``).
        unit_evidence: Scientific unit evidence document of the generation.
        unit_review: Scientific unit review document for the channel.
        time_source: Where the time basis came from; ``projected`` leaves ``ts_utc`` NULL.
        timezone: IANA timezone of the source timestamps.
        time_hours: Elapsed hours of every point.
        value: Value of every point in the canonical unit; NaN or NULL when not finite.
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
        CheckConstraint("chunk_no >= 0", name="chk_measurement_channels_chunk_no"),
        CheckConstraint(
            f"point_count BETWEEN 1 AND {CHANNEL_POINT_LIMIT}",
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id = Column(UUID(as_uuid=True), nullable=False)
    data_source_id = Column(UUID(as_uuid=True), nullable=False)
    ingestion_job_id = Column(UUID(as_uuid=True), nullable=False)
    acquisition_id = Column(UUID(as_uuid=True), nullable=False)
    acquisition_source_segment_id = Column(UUID(as_uuid=True), nullable=False)
    chunk_no = Column(Integer, nullable=False, server_default="0")
    column_name = Column(String(255), nullable=False)
    measurement_type_id = Column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    measurement_type_version = Column(Integer, nullable=True)
    variable_name = Column(Text, nullable=True)
    variable_display_name = Column(Text, nullable=True)
    unit_symbol = Column(Text, nullable=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    source_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    unit_resolution = Column(String(20), nullable=False)
    unit_evidence = Column(JSONB(none_as_null=True), nullable=True)
    unit_review = Column(JSONB(none_as_null=True), nullable=True)
    time_source = Column(String(20), nullable=True)
    timezone = Column(String(64), nullable=True)
    time_hours = Column(ARRAY(Float), nullable=False)
    value = Column(ARRAY(Float), nullable=False)
    row_index = Column(ARRAY(Integer), nullable=False)
    ts_utc = Column(ARRAY(TIMESTAMP(timezone=True)), nullable=True)
    quality = Column(ARRAY(SmallInteger), nullable=True)
    value_condition = Column(ARRAY(SmallInteger), nullable=True)
    flag_detail = Column(JSONB(none_as_null=True), nullable=True)
    point_count = Column(Integer, nullable=False)
    first_time_hours = Column(Float, nullable=False)
    last_time_hours = Column(Float, nullable=False)
    min_value = Column(Float, nullable=True)
    max_value = Column(Float, nullable=True)
    last_value = Column(Float, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class MeasurementPointOverride(Base):
    """What a person did to one source cell; it outlives every generation of the channel.

    Automatic quality flags belong to the generation and live on ``MeasurementChannel``.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner.
        data_source_id: Source whose retained file holds the cell.
        column_name: Persisted parser column token of the cell.
        row_index: Source row of the cell.
        quality: Quality a person assigned, when one did.
        excluded: Whether a person excluded the point.
        edited_value: Value a person entered in the channel's canonical unit.
        note: Deviation note.
        curation_action_id: Curation action that made the override.
        created_at: Timestamp of record creation.
    """

    __tablename__ = "measurement_point_overrides"
    __table_args__ = (
        UniqueConstraint(
            "data_source_id", "column_name", "row_index",
            name="uq_measurement_point_overrides_cell",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="measurement_point_overrides_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["curation_action_id", "workspace_id"],
            ["curation_actions.id", "curation_actions.workspace_id"],
            name="measurement_point_overrides_curation_action_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint("row_index >= 0", name="chk_measurement_point_overrides_row_index"),
        CheckConstraint(
            vocabulary_check("quality", QUALITY_VALUES),
            name="chk_measurement_point_overrides_quality",
        ),
        CheckConstraint(
            "edited_value IS NULL OR (edited_value <> 'Infinity'::float8 "
            "AND edited_value <> '-Infinity'::float8 AND edited_value <> 'NaN'::float8)",
            name="chk_measurement_point_overrides_edited_value",
        ),
        CheckConstraint(
            "quality IS NOT NULL OR excluded OR edited_value IS NOT NULL OR note IS NOT NULL",
            name="chk_measurement_point_overrides_effect",
        ),
        Index("idx_measurement_point_overrides_workspace", "workspace_id"),
        Index("idx_measurement_point_overrides_curation_action_id", "curation_action_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    data_source_id = Column(UUID(as_uuid=True), nullable=False)
    column_name = Column(String(255), nullable=False)
    row_index = Column(Integer, nullable=False)
    quality = Column(String(20), nullable=True)
    excluded = Column(Boolean, nullable=False, server_default="false")
    edited_value = Column(Float, nullable=True)
    note = Column(Text, nullable=True)
    curation_action_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
