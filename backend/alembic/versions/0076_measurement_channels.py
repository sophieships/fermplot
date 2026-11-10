"""Add channel-array measurement storage beside the three row layers.

``measurement_channels`` holds one row per (ingestion job, acquisition source segment,
chunk) with the points of that channel as equal-length arrays. ``measurement_point_overrides``
holds what a person did to one source cell and references no generation. Both tables are
empty: nothing writes them yet. Segments gain a unique ``(id, acquisition_id,
data_source_id)`` key so a channel's segment must belong to the channel's source. No
existing row changes; alpha needs no corpus reload. The downgrade drops both tables and
the key, losing only channel and override rows.

Revision ID: measurement_channels_20261109_01
Revises: audit_chain_drop_20261109_01
Create Date: 2026-11-09
"""

from alembic import op

revision = "measurement_channels_20261109_01"
down_revision = "audit_chain_drop_20261109_01"
branch_labels = None
depends_on = None

_UNIT_RESOLUTIONS = "'absent','absent_default','resolved','explicit_unresolved','incompatible'"


def _shaped(column: str) -> str:
    return f"array_ndims({column}) = 1 AND cardinality({column}) = point_count"


def _not_infinite(column: str) -> str:
    return f"NOT ('Infinity'::float8 = ANY({column}) OR '-Infinity'::float8 = ANY({column}))"


def _sparse(column: str, allowed: str) -> str:
    return (
        f"{column} IS NULL OR ({column} <@ '{{{allowed}}}'::smallint[] "
        f"AND NOT {column} <@ '{{0}}'::smallint[])"
    )


_CHANNELS = f"""
CREATE TABLE public.measurement_channels (
    id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    workspace_id uuid NOT NULL REFERENCES public.workspaces (id) ON DELETE RESTRICT,
    run_id uuid NOT NULL,
    data_source_id uuid NOT NULL,
    ingestion_job_id uuid NOT NULL,
    acquisition_id uuid NOT NULL,
    acquisition_source_segment_id uuid NOT NULL,
    chunk_no integer NOT NULL DEFAULT 0,
    column_name character varying(255) NOT NULL,
    measurement_type_id uuid NOT NULL REFERENCES public.measurement_types (id),
    measurement_type_version integer,
    variable_name text,
    variable_display_name text,
    unit_symbol text,
    unit_id uuid REFERENCES public.units (id),
    source_unit_id uuid REFERENCES public.units (id),
    unit_resolution character varying(20) NOT NULL,
    unit_evidence jsonb,
    unit_review jsonb,
    time_source character varying(20),
    timezone character varying(64),
    time_hours double precision[] NOT NULL,
    value double precision[] NOT NULL,
    row_index integer[] NOT NULL,
    ts_utc timestamp with time zone[],
    quality smallint[],
    value_condition smallint[],
    flag_detail jsonb,
    point_count integer NOT NULL,
    first_time_hours double precision NOT NULL,
    last_time_hours double precision NOT NULL,
    min_value double precision,
    max_value double precision,
    last_value double precision,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_measurement_channels_generation_chunk
        UNIQUE (ingestion_job_id, acquisition_source_segment_id, chunk_no),
    CONSTRAINT measurement_channels_run_id_fkey FOREIGN KEY (run_id, workspace_id)
        REFERENCES public.runs (id, workspace_id),
    CONSTRAINT measurement_channels_data_source_id_fkey
        FOREIGN KEY (data_source_id, run_id, workspace_id)
        REFERENCES public.data_sources (id, run_id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT measurement_channels_ingestion_job_id_fkey
        FOREIGN KEY (ingestion_job_id, data_source_id)
        REFERENCES public.ingestion_jobs (id, data_source_id) ON DELETE CASCADE,
    CONSTRAINT measurement_channels_acquisition_id_fkey
        FOREIGN KEY (acquisition_id, workspace_id, run_id)
        REFERENCES public.acquisitions (id, workspace_id, run_id),
    CONSTRAINT measurement_channels_acquisition_source_segment_id_fkey
        FOREIGN KEY (acquisition_source_segment_id, acquisition_id, data_source_id)
        REFERENCES public.acquisition_source_segments (id, acquisition_id, data_source_id),
    CONSTRAINT chk_measurement_channels_chunk_no CHECK (chunk_no >= 0),
    CONSTRAINT chk_measurement_channels_point_count CHECK (point_count BETWEEN 1 AND 100000),
    CONSTRAINT chk_measurement_channels_point_arrays CHECK (
        {_shaped("time_hours")} AND {_shaped("value")} AND {_shaped("row_index")}
        AND (ts_utc IS NULL OR ({_shaped("ts_utc")}))
        AND (quality IS NULL OR ({_shaped("quality")}))
        AND (value_condition IS NULL OR ({_shaped("value_condition")}))
    ),
    CONSTRAINT chk_measurement_channels_time_hours CHECK (
        array_position(time_hours, NULL) IS NULL AND {_not_infinite("time_hours")}
    ),
    CONSTRAINT chk_measurement_channels_row_index CHECK (
        array_position(row_index, NULL) IS NULL AND 0 <= ALL(row_index)
    ),
    CONSTRAINT chk_measurement_channels_value_not_infinite CHECK ({_not_infinite("value")}),
    CONSTRAINT chk_measurement_channels_finite_values CHECK (
        value_condition IS NOT NULL
        OR (array_position(value, NULL) IS NULL AND NOT 'NaN'::float8 = ANY(value))
    ),
    CONSTRAINT chk_measurement_channels_ts_utc CHECK (
        ts_utc IS NULL OR time_source IS DISTINCT FROM 'projected'
    ),
    CONSTRAINT chk_measurement_channels_quality CHECK ({_sparse("quality", "0,1,2")}),
    CONSTRAINT chk_measurement_channels_value_condition CHECK (
        {_sparse("value_condition", "0,1,2,3,4,5")}
    ),
    CONSTRAINT chk_measurement_channels_flag_detail CHECK (
        (flag_detail IS NULL OR jsonb_typeof(flag_detail) = 'object')
        AND flag_detail IS DISTINCT FROM '{{}}'::jsonb
    ),
    CONSTRAINT chk_measurement_channels_unit_documents CHECK (
        (unit_evidence IS NULL OR jsonb_typeof(unit_evidence) = 'object')
        AND (unit_review IS NULL OR jsonb_typeof(unit_review) = 'object')
    ),
    CONSTRAINT chk_measurement_channels_unit_resolution CHECK (
        unit_resolution IN ({_UNIT_RESOLUTIONS})
    )
);
CREATE INDEX idx_measurement_channels_run_type
    ON public.measurement_channels (run_id, measurement_type_id);
CREATE INDEX idx_measurement_channels_workspace_run
    ON public.measurement_channels (workspace_id, run_id);
CREATE INDEX idx_measurement_channels_data_source_id
    ON public.measurement_channels (data_source_id);
CREATE INDEX idx_measurement_channels_acquisition_id
    ON public.measurement_channels (acquisition_id);
CREATE INDEX idx_measurement_channels_acquisition_source_segment_id
    ON public.measurement_channels (acquisition_source_segment_id);
"""

_OVERRIDES = """
CREATE TABLE public.measurement_point_overrides (
    id uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    workspace_id uuid NOT NULL REFERENCES public.workspaces (id) ON DELETE RESTRICT,
    data_source_id uuid NOT NULL,
    column_name character varying(255) NOT NULL,
    row_index integer NOT NULL,
    quality character varying(20),
    excluded boolean NOT NULL DEFAULT false,
    edited_value double precision,
    note text,
    curation_action_id uuid,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_measurement_point_overrides_cell
        UNIQUE (data_source_id, column_name, row_index),
    CONSTRAINT measurement_point_overrides_data_source_id_fkey
        FOREIGN KEY (data_source_id, workspace_id)
        REFERENCES public.data_sources (id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT measurement_point_overrides_curation_action_id_fkey
        FOREIGN KEY (curation_action_id, workspace_id)
        REFERENCES public.curation_actions (id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT chk_measurement_point_overrides_row_index CHECK (row_index >= 0),
    CONSTRAINT chk_measurement_point_overrides_quality
        CHECK (quality IN ('good', 'suspect', 'bad')),
    CONSTRAINT chk_measurement_point_overrides_edited_value CHECK (
        edited_value IS NULL OR (edited_value <> 'Infinity'::float8
        AND edited_value <> '-Infinity'::float8 AND edited_value <> 'NaN'::float8)
    ),
    CONSTRAINT chk_measurement_point_overrides_effect CHECK (
        quality IS NOT NULL OR excluded OR edited_value IS NOT NULL OR note IS NOT NULL
    )
);
CREATE INDEX idx_measurement_point_overrides_workspace
    ON public.measurement_point_overrides (workspace_id);
CREATE INDEX idx_measurement_point_overrides_curation_action_id
    ON public.measurement_point_overrides (curation_action_id);
"""


def upgrade() -> None:
    """Create the segment source key, the channel table and the override table."""
    op.execute(
        "ALTER TABLE public.acquisition_source_segments ADD CONSTRAINT "
        "uq_acquisition_segments_id_source UNIQUE (id, acquisition_id, data_source_id)"
    )
    op.execute(_CHANNELS)
    op.execute(_OVERRIDES)


def downgrade() -> None:
    """Drop both tables and the segment source key."""
    op.execute("DROP TABLE public.measurement_point_overrides")
    op.execute("DROP TABLE public.measurement_channels")
    op.execute(
        "ALTER TABLE public.acquisition_source_segments "
        "DROP CONSTRAINT uq_acquisition_segments_id_source"
    )
