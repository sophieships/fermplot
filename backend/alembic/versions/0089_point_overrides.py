"""Add point overrides and the channel columns the retained-input reader needs.

``measurement_point_overrides`` holds what one curation action set on one source cell
(data source, column, row index): a quality, a finite value, or both. Its composite keys
put the action, the source and the row in one workspace, and deleting the action deletes
its overrides. The table is empty: nothing writes it yet.

``measurement_channels`` gains ``metric_mapping_id``, which must be a mapping of the
channel's own source and is checked at commit, so a mapping is deleted only in a
transaction that also removes the channel rows naming it, and ``source_value``, the
values as the source reported them, held
only where ``source_unit_id`` and ``unit_id`` are both set and differ. ``metric_mappings``
gains a unique ``(id, data_source_id)`` key for that reference. Existing channel rows keep
both columns NULL until their source is next ingested.

No existing row changes; alpha needs no corpus reload. The downgrade drops the table, the
two columns and the key, losing only overrides and the two columns' values.

Revision ID: point_overrides_20261116_01
Revises: layout_fingerprints_20261115_01
Create Date: 2026-11-16
"""

from alembic import op

revision = "point_overrides_20261116_01"
down_revision = "layout_fingerprints_20261115_01"
branch_labels = None
depends_on = None

_OVERRIDES = """
CREATE TABLE public.measurement_point_overrides (
    curation_action_id uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES public.workspaces (id) ON DELETE RESTRICT,
    data_source_id uuid NOT NULL,
    column_name character varying(255) NOT NULL,
    row_index integer NOT NULL,
    quality character varying(20),
    value double precision,
    CONSTRAINT measurement_point_overrides_pkey
        PRIMARY KEY (curation_action_id, data_source_id, column_name, row_index),
    CONSTRAINT measurement_point_overrides_curation_action_id_fkey
        FOREIGN KEY (curation_action_id, workspace_id)
        REFERENCES public.curation_actions (id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT measurement_point_overrides_data_source_id_fkey
        FOREIGN KEY (data_source_id, workspace_id)
        REFERENCES public.data_sources (id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT chk_measurement_point_overrides_row_index CHECK (row_index >= 0),
    CONSTRAINT chk_measurement_point_overrides_sets_a_field CHECK (
        quality IS NOT NULL OR value IS NOT NULL
    ),
    CONSTRAINT chk_measurement_point_overrides_quality CHECK (
        quality IS NULL OR quality IN ('good', 'suspect', 'bad')
    ),
    CONSTRAINT chk_measurement_point_overrides_value_finite CHECK (
        value IS NULL
        OR value NOT IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
    )
);
CREATE INDEX idx_measurement_point_overrides_source_cell
    ON public.measurement_point_overrides (data_source_id, column_name, row_index);
"""

_CHANNEL_COLUMNS = """
ALTER TABLE public.metric_mappings
    ADD CONSTRAINT uq_metric_mappings_id_source UNIQUE (id, data_source_id);
ALTER TABLE public.measurement_channels
    ADD COLUMN metric_mapping_id uuid,
    ADD COLUMN source_value double precision[],
    ADD CONSTRAINT measurement_channels_metric_mapping_id_fkey
        FOREIGN KEY (metric_mapping_id, data_source_id)
        REFERENCES public.metric_mappings (id, data_source_id)
        DEFERRABLE INITIALLY DEFERRED,
    ADD CONSTRAINT chk_measurement_channels_source_value CHECK (
        source_value IS NULL
        OR (
            array_ndims(source_value) = 1 AND cardinality(source_value) = point_count
            AND source_unit_id IS NOT NULL AND unit_id IS NOT NULL
            AND source_unit_id <> unit_id
            AND NOT ('Infinity'::float8 = ANY(source_value)
                     OR '-Infinity'::float8 = ANY(source_value))
            AND NOT 'NaN'::float8 = ANY(source_value)
        )
    );
"""


def upgrade() -> None:
    """Create the override table, the mapping source key and the two channel columns."""
    op.execute(_OVERRIDES)
    op.execute(_CHANNEL_COLUMNS)


def downgrade() -> None:
    """Drop the two channel columns, the mapping source key and the override table."""
    op.execute(
        "ALTER TABLE public.measurement_channels "
        "DROP CONSTRAINT chk_measurement_channels_source_value, "
        "DROP CONSTRAINT measurement_channels_metric_mapping_id_fkey, "
        "DROP COLUMN source_value, "
        "DROP COLUMN metric_mapping_id"
    )
    op.execute(
        "ALTER TABLE public.metric_mappings DROP CONSTRAINT uq_metric_mappings_id_source"
    )
    op.execute("DROP TABLE public.measurement_point_overrides")
