"""Record acquisition and observation origins without merging legacy streams.

Revision ID: acquisition_identity_20260905_01
Revises: study_planning_20260905_01
Create Date: 2026-09-05
"""

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "acquisition_identity_20260905_01"
down_revision = "study_planning_20260905_01"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")
_TABLES = ("measurements_raw", "measurements_normalized", "measurements", "assay_results")
_INDEX_PREFIXES = ("raw", "norm", "measurements", "assay_results")


def _create_identity_tables() -> None:
    op.create_table(
        "acquisitions",
        sa.Column("id", postgresql.UUID(), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("workspace_id", postgresql.UUID(), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("run_id", postgresql.UUID(), nullable=False),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("native_origin", postgresql.JSONB(), nullable=False),
        sa.Column("identity_status", sa.String(20), nullable=False),
        sa.Column("instrument_label", sa.String(255)),
        sa.Column("channel_label", sa.String(255)),
        sa.Column("technical_replicate_label", sa.String(255)),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("id", "workspace_id", "run_id", name="uq_acquisitions_id_workspace_run"),
        sa.ForeignKeyConstraint(["run_id", "workspace_id"], ["runs.id", "runs.workspace_id"], name="acquisitions_run_id_fkey", ondelete="CASCADE"),
        sa.CheckConstraint("source_kind IN ('timeseries', 'assay')", name="chk_acquisitions_source_kind"),
        sa.CheckConstraint("identity_status IN ('recorded', 'legacy_proven')", name="chk_acquisitions_identity_status"),
        sa.CheckConstraint(
            "(jsonb_typeof(native_origin) = 'object' AND native_origin->'schema_version' = '1'::jsonb "
            "AND native_origin->>'kind' IN "
            "('absolute_utc', 'source_relative', 'sample_collection', 'manual_entry')) IS TRUE",
            name="chk_acquisitions_native_origin",
        ),
    )
    op.create_index("idx_acquisitions_workspace_run", "acquisitions", ["workspace_id", "run_id"])
    op.create_table(
        "acquisition_source_segments",
        sa.Column("id", postgresql.UUID(), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("workspace_id", postgresql.UUID(), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("run_id", postgresql.UUID(), nullable=False),
        sa.Column("acquisition_id", postgresql.UUID(), nullable=False),
        sa.Column("data_source_id", postgresql.UUID(), nullable=False),
        sa.Column("channel_key", sa.String(255), nullable=False),
        sa.Column("channel_kind", sa.String(20), nullable=False),
        sa.Column("mapping_policy", sa.String(20), nullable=False),
        sa.Column("segment_metadata", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("data_source_id", "channel_kind", "channel_key", name="uq_acquisition_segments_source_channel"),
        sa.UniqueConstraint("id", "acquisition_id", name="uq_acquisition_segments_id_acquisition"),
        sa.ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="acquisition_source_segments_acquisition_id_fkey", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id", "workspace_id"], ["data_sources.id", "data_sources.workspace_id"],
            name="acquisition_source_segments_data_source_id_fkey", ondelete="CASCADE",
        ),
        sa.CheckConstraint("channel_kind IN ('parser_column', 'assay_results')", name="chk_acquisition_segments_channel_kind"),
        sa.CheckConstraint("length(channel_key) > 0", name="chk_acquisition_segments_channel_key"),
        sa.CheckConstraint("mapping_policy IN ('new_channel', 'explicit_segment')", name="chk_acquisition_segments_mapping_policy"),
        sa.CheckConstraint(
            "(jsonb_typeof(segment_metadata) = 'object' "
            "AND segment_metadata->'schema_version' = '1'::jsonb "
            "AND segment_metadata->>'kind' = 'whole_channel') IS TRUE",
            name="chk_acquisition_segments_metadata",
        ),
    )
    op.create_index("idx_acquisition_segments_acquisition_id", "acquisition_source_segments", ["acquisition_id"])
    op.create_index("idx_acquisition_segments_workspace_run", "acquisition_source_segments", ["workspace_id", "run_id"])
    op.create_index("uq_acquisition_segments_new_channel", "acquisition_source_segments", ["acquisition_id"], unique=True, postgresql_where=sa.text("mapping_policy = 'new_channel'"))


def _add_observation_columns() -> None:
    for table, prefix in zip(_TABLES, _INDEX_PREFIXES, strict=True):
        op.add_column(table, sa.Column("acquisition_id", postgresql.UUID()))
        op.add_column(table, sa.Column("acquisition_source_segment_id", postgresql.UUID()))
        if table != "measurements":
            op.create_foreign_key(f"{table}_acquisition_id_fkey", table, "acquisitions", ["acquisition_id"], ["id"])
        else:
            op.create_foreign_key(
                "measurements_acquisition_id_fkey", table, "acquisitions",
                ["acquisition_id", "workspace_id", "run_id"], ["id", "workspace_id", "run_id"],
                deferrable=True, initially="IMMEDIATE",
            )
        op.create_foreign_key(
            f"{table}_acquisition_source_segment_id_fkey", table, "acquisition_source_segments",
            ["acquisition_source_segment_id", "acquisition_id"], ["id", "acquisition_id"],
            deferrable=True, initially="IMMEDIATE",
        )
        op.create_index(f"idx_{prefix}_acquisition_id", table, ["acquisition_id"])
        op.create_index(f"idx_{prefix}_acquisition_source_segment_id", table, ["acquisition_source_segment_id"])
        if table in ("measurements_raw", "measurements_normalized"):
            op.create_check_constraint(
                f"chk_{table}_acquisition_pair", table,
                "(acquisition_id IS NULL) = (acquisition_source_segment_id IS NULL)",
            )
        else:
            op.add_column(table, sa.Column("observation_origin", postgresql.JSONB()))
            condition = "observation_origin IS NOT NULL"
            if table == "measurements":
                condition = f"run_id IS NOT NULL AND {condition}"
            op.create_check_constraint(f"chk_{table}_acquisition_origin", table, f"acquisition_id IS NULL OR ({condition})")


def _backfill() -> None:
    op.execute("""
        CREATE TEMP TABLE acquisition_channels ON COMMIT DROP AS
        SELECT gen_random_uuid() AS acquisition_id, gen_random_uuid() AS segment_id,
               source.id AS source_id, source.workspace_id, source.run_id, source.source_kind,
               channel.column_name AS channel_key, 'parser_column'::text AS channel_kind,
               CASE WHEN source.origin_provenance = 'relative_frame'
                    THEN 'source_relative' ELSE channel.coordinate_frame END AS coordinate_frame,
               source.parser_version, source.timestamp_policy,
               source.interpretation_timezone
        FROM public.data_sources source
        JOIN (
            SELECT data_source_id, column_name, bool_and(time_hours IS NOT NULL) AS has_hours,
                CASE WHEN bool_and(ts_utc IS NOT NULL) THEN 'absolute_utc'
                     WHEN bool_and(ts_utc IS NULL AND time_hours IS NOT NULL)
                     THEN 'source_relative' END AS coordinate_frame
            FROM public.measurements_raw
            WHERE length(column_name) > 0
            GROUP BY data_source_id, column_name
        ) channel ON channel.data_source_id = source.id
        WHERE source.source_kind = 'timeseries' AND channel.coordinate_frame IS NOT NULL
          AND (source.origin_provenance IS DISTINCT FROM 'relative_frame' OR channel.has_hours);

        INSERT INTO acquisition_channels
        SELECT gen_random_uuid(), gen_random_uuid(), source.id, source.workspace_id,
               source.run_id, source.source_kind, 'assay_results', 'assay_results',
               'sample_collection', source.parser_version, source.timestamp_policy,
               source.interpretation_timezone
        FROM public.data_sources source
        WHERE source.source_kind = 'assay'
          AND EXISTS (SELECT 1 FROM public.assay_results result WHERE result.data_source_id = source.id)
          AND NOT EXISTS (
              SELECT 1 FROM public.assay_results result WHERE result.data_source_id = source.id
              GROUP BY result.ingestion_job_id, result.sample_id, result.measurement_type_id
              HAVING count(*) > 1
          );

        INSERT INTO public.acquisitions
            (id, workspace_id, run_id, source_kind, native_origin, identity_status)
        SELECT acquisition_id, workspace_id, run_id, source_kind,
               jsonb_build_object('schema_version', 1, 'kind', coordinate_frame)
               || CASE WHEN coordinate_frame = 'source_relative'
                  THEN jsonb_build_object('data_source_id', source_id::text)
                  ELSE '{}'::jsonb END,
               'legacy_proven'
        FROM acquisition_channels;

        INSERT INTO public.acquisition_source_segments
            (id, workspace_id, run_id, acquisition_id, data_source_id, channel_key,
             channel_kind, mapping_policy, segment_metadata)
        SELECT segment_id, workspace_id, run_id, acquisition_id, source_id, channel_key,
               channel_kind, 'new_channel', jsonb_build_object(
                   'schema_version', 1, 'kind', 'whole_channel',
                   'coordinate_frame', coordinate_frame, 'parser_version', parser_version,
                   'timestamp_policy', timestamp_policy,
                   'interpretation_timezone', interpretation_timezone)
        FROM acquisition_channels;

        UPDATE public.measurements_raw raw
        SET acquisition_id = channel.acquisition_id, acquisition_source_segment_id = channel.segment_id
        FROM acquisition_channels channel
        WHERE channel.channel_kind = 'parser_column'
          AND raw.data_source_id = channel.source_id AND raw.column_name = channel.channel_key;

        UPDATE public.measurements_normalized normalized
        SET acquisition_id = raw.acquisition_id,
            acquisition_source_segment_id = raw.acquisition_source_segment_id
        FROM public.measurements_raw raw
        WHERE normalized.raw_measurement_id = raw.id
          AND normalized.data_source_id = raw.data_source_id AND normalized.job_id = raw.job_id
          AND raw.acquisition_id IS NOT NULL;

        UPDATE public.measurements curated
        SET acquisition_id = normalized.acquisition_id,
            acquisition_source_segment_id = normalized.acquisition_source_segment_id,
            observation_origin = jsonb_build_object('kind', 'source_cell',
                'data_source_id', raw.data_source_id::text,
                'row_index', raw.row_index, 'column_name', raw.column_name)
        FROM public.measurements_normalized normalized
        JOIN public.measurements_raw raw ON raw.id = normalized.raw_measurement_id
        JOIN public.data_sources source ON source.id = normalized.data_source_id
        WHERE curated.normalized_measurement_id = normalized.id
          AND curated.run_id = source.run_id AND curated.workspace_id = source.workspace_id
          AND (curated.ingestion_job_id IS NULL OR curated.ingestion_job_id = normalized.job_id)
          AND normalized.acquisition_id IS NOT NULL;

        UPDATE public.assay_results result
        SET acquisition_id = channel.acquisition_id,
            acquisition_source_segment_id = channel.segment_id,
            observation_origin = jsonb_build_object('kind', 'assay_result',
                'data_source_id', result.data_source_id::text,
                'sample_id', result.sample_id::text,
                'measurement_type_id', result.measurement_type_id::text)
        FROM acquisition_channels channel
        WHERE result.measurement_id IS NULL AND result.data_source_id = channel.source_id
          AND result.run_id = channel.run_id
          AND (channel.channel_kind = 'assay_results' OR (
              channel.channel_kind = 'parser_column' AND result.method = 'synthetic_csv'
              AND result.metadata->'synthetic' = 'true'::jsonb
              AND result.metadata->>'column_name' = channel.channel_key))
          AND NOT EXISTS (
              SELECT 1 FROM public.assay_results other
              WHERE other.data_source_id = result.data_source_id
                AND other.sample_id = result.sample_id
                AND other.measurement_type_id = result.measurement_type_id
                AND other.ingestion_job_id IS NOT DISTINCT FROM result.ingestion_job_id
                AND other.id <> result.id
          );

        UPDATE public.assay_results result
        SET acquisition_id = curated.acquisition_id,
            acquisition_source_segment_id = curated.acquisition_source_segment_id,
            observation_origin = curated.observation_origin
        FROM public.measurements curated
        JOIN public.acquisition_source_segments segment
          ON segment.id = curated.acquisition_source_segment_id
        WHERE result.measurement_id = curated.id AND curated.acquisition_id IS NOT NULL
          AND result.run_id = curated.run_id
          AND (result.data_source_id IS NULL OR result.data_source_id = segment.data_source_id);
    """)
    for table in _TABLES:
        counts = op.get_bind().execute(sa.text(
            f"SELECT count(*) FILTER (WHERE acquisition_id IS NOT NULL), "
            f"count(*) FILTER (WHERE acquisition_id IS NULL) FROM public.{table}"
        )).one()
        logger.warning("Acquisition backfill %s: proven=%d unresolved=%d", table, *counts)


_SEGMENT_FUNCTION = """
    DECLARE source_run uuid; source_kind text; origin jsonb; acquisition_kind text;
            parser text; policy text; source_timezone text;
    BEGIN
        SELECT source.run_id, source.source_kind, source.parser_version,
               source.timestamp_policy, source.interpretation_timezone
        INTO source_run, source_kind, parser, policy, source_timezone
        FROM public.data_sources source WHERE id = NEW.data_source_id FOR KEY SHARE;
        SELECT acquisition.native_origin, acquisition.source_kind INTO origin, acquisition_kind
        FROM public.acquisitions acquisition WHERE id = NEW.acquisition_id FOR KEY SHARE;
        IF source_run IS DISTINCT FROM NEW.run_id OR source_kind IS DISTINCT FROM acquisition_kind
           OR NEW.segment_metadata->>'parser_version' IS DISTINCT FROM parser
           OR NEW.segment_metadata->>'timestamp_policy' IS DISTINCT FROM policy
           OR NEW.segment_metadata->>'interpretation_timezone' IS DISTINCT FROM source_timezone
           OR NEW.segment_metadata->>'coordinate_frame' IS DISTINCT FROM origin->>'kind'
           OR (NEW.channel_kind = 'assay_results') IS DISTINCT FROM (source_kind = 'assay')
           OR (NEW.channel_kind = 'assay_results' AND origin->>'kind' <> 'sample_collection')
           OR (NEW.channel_kind = 'parser_column' AND origin->>'kind' NOT IN ('absolute_utc', 'source_relative'))
           OR (NEW.mapping_policy = 'new_channel' AND origin->>'kind' = 'source_relative'
               AND origin->>'data_source_id' IS DISTINCT FROM NEW.data_source_id::text) THEN
            RAISE EXCEPTION 'acquisition source segment lineage disagrees' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
"""

_RAW_FUNCTION = """
    DECLARE source_id uuid; channel text; channel_kind text;
    BEGIN
        IF NEW.acquisition_id IS NULL THEN RETURN NEW; END IF;
        SELECT data_source_id, channel_key, segment.channel_kind INTO source_id, channel, channel_kind
        FROM public.acquisition_source_segments segment
        WHERE id = NEW.acquisition_source_segment_id FOR KEY SHARE;
        IF source_id IS DISTINCT FROM NEW.data_source_id OR channel IS DISTINCT FROM NEW.column_name
           OR channel_kind IS DISTINCT FROM 'parser_column' THEN
            RAISE EXCEPTION 'raw acquisition source channel disagrees' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
"""

_NORMALIZED_FUNCTION = """
    DECLARE acquisition uuid; segment uuid;
    BEGIN
        SELECT acquisition_id, acquisition_source_segment_id INTO acquisition, segment
        FROM public.measurements_raw WHERE id = NEW.raw_measurement_id FOR KEY SHARE;
        IF NEW.acquisition_id IS DISTINCT FROM acquisition
           OR NEW.acquisition_source_segment_id IS DISTINCT FROM segment THEN
            RAISE EXCEPTION 'normalized acquisition differs from its raw observation' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
"""

_CURATED_FUNCTION = """
    DECLARE acquisition uuid; segment uuid; raw_id uuid; job uuid; expected_origin jsonb;
    BEGIN
        IF NEW.normalized_measurement_id IS NOT NULL THEN
            SELECT acquisition_id, acquisition_source_segment_id, raw_measurement_id, job_id
            INTO acquisition, segment, raw_id, job FROM public.measurements_normalized
            WHERE id = NEW.normalized_measurement_id FOR KEY SHARE;
            SELECT jsonb_build_object('kind', 'source_cell', 'data_source_id', data_source_id::text,
                                     'row_index', row_index, 'column_name', column_name)
            INTO expected_origin FROM public.measurements_raw WHERE id = raw_id FOR KEY SHARE;
            IF NEW.acquisition_id IS DISTINCT FROM acquisition
               OR NEW.acquisition_source_segment_id IS DISTINCT FROM segment
               OR (NEW.ingestion_job_id IS NOT NULL AND NEW.ingestion_job_id IS DISTINCT FROM job)
               OR (acquisition IS NOT NULL AND NEW.observation_origin IS DISTINCT FROM expected_origin) THEN
                RAISE EXCEPTION 'curated acquisition differs from its normalized observation' USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END;
"""

_ASSAY_FUNCTION = """
    DECLARE acquisition_run uuid; acquisition_workspace uuid; run_workspace uuid;
            source_id uuid; source_run uuid; channel_kind text; channel text; origin jsonb; identity_status text;
            job_source uuid; projection_acquisition uuid; projection_segment uuid; projection_origin jsonb;
            logical_origin jsonb; cell_origin jsonb;
    BEGIN
        IF NEW.measurement_id IS NOT NULL THEN
            SELECT acquisition_id, acquisition_source_segment_id, observation_origin
            INTO projection_acquisition, projection_segment, projection_origin
            FROM public.measurements WHERE id = NEW.measurement_id FOR KEY SHARE;
            IF NEW.acquisition_id IS DISTINCT FROM projection_acquisition
               OR NEW.acquisition_source_segment_id IS DISTINCT FROM projection_segment
               OR NEW.observation_origin IS DISTINCT FROM projection_origin THEN
                RAISE EXCEPTION 'assay projection names another observation' USING ERRCODE = '23514';
            END IF;
        END IF;
        IF NEW.acquisition_id IS NULL THEN RETURN NEW; END IF;
        SELECT run_id, workspace_id, native_origin, acquisition.identity_status
        INTO acquisition_run, acquisition_workspace, origin, identity_status
        FROM public.acquisitions acquisition WHERE id = NEW.acquisition_id FOR KEY SHARE;
        SELECT workspace_id INTO run_workspace FROM public.runs WHERE id = NEW.run_id FOR KEY SHARE;
        IF acquisition_run IS DISTINCT FROM NEW.run_id OR acquisition_workspace IS DISTINCT FROM run_workspace THEN
            RAISE EXCEPTION 'assay acquisition belongs to another run or workspace' USING ERRCODE = '23514';
        END IF;
        IF NEW.acquisition_source_segment_id IS NOT NULL THEN
            SELECT data_source_id, run_id, segment.channel_kind, channel_key
            INTO source_id, source_run, channel_kind, channel
            FROM public.acquisition_source_segments segment
            WHERE id = NEW.acquisition_source_segment_id FOR KEY SHARE;
            IF source_run IS DISTINCT FROM NEW.run_id
               OR (NEW.data_source_id IS NOT NULL AND source_id IS DISTINCT FROM NEW.data_source_id) THEN
                RAISE EXCEPTION 'assay acquisition source disagrees' USING ERRCODE = '23514';
            END IF;
            IF NEW.ingestion_job_id IS NOT NULL THEN
                SELECT data_source_id INTO job_source FROM public.ingestion_jobs
                WHERE id = NEW.ingestion_job_id FOR KEY SHARE;
                IF job_source IS DISTINCT FROM source_id THEN
                    RAISE EXCEPTION 'assay acquisition job disagrees' USING ERRCODE = '23514';
                END IF;
            END IF;
            IF NEW.measurement_id IS NULL THEN
                logical_origin := jsonb_build_object('kind', 'assay_result',
                    'data_source_id', source_id::text, 'sample_id', NEW.sample_id::text,
                    'measurement_type_id', NEW.measurement_type_id::text);
                cell_origin := jsonb_build_object('kind', 'source_cell',
                    'data_source_id', source_id::text, 'column_name', channel,
                    'row_index', NEW.observation_origin->'row_index');
                IF channel_kind = 'assay_results' AND NEW.observation_origin IS DISTINCT FROM logical_origin THEN
                    RAISE EXCEPTION 'assay logical origin disagrees' USING ERRCODE = '23514';
                ELSIF channel_kind = 'parser_column' AND NOT (
                    (NEW.observation_origin = cell_origin
                     AND jsonb_typeof(NEW.observation_origin->'row_index') = 'number'
                     AND NEW.observation_origin->>'row_index' ~ '^[0-9]+$'
                     AND (NEW.metadata->'source_row_index' IS NULL
                          OR NEW.metadata->'source_row_index' = NEW.observation_origin->'row_index')
                     AND (NEW.metadata->>'column_name' IS NULL OR NEW.metadata->>'column_name' = channel))
                    OR (TG_OP = 'UPDATE' AND identity_status = 'legacy_proven'
                        AND NEW.method = 'synthetic_csv' AND NEW.metadata->'synthetic' = 'true'::jsonb
                        AND NEW.metadata->>'column_name' = channel AND NEW.observation_origin = logical_origin)
                ) IS TRUE THEN
                    RAISE EXCEPTION 'assay source-cell origin disagrees' USING ERRCODE = '23514';
                END IF;
            END IF;
        ELSIF NEW.data_source_id IS NOT NULL OR NEW.ingestion_job_id IS NOT NULL
              OR origin->>'kind' IS DISTINCT FROM 'manual_entry'
              OR origin->>'entry_id' IS DISTINCT FROM NEW.id::text
              OR NEW.observation_origin IS DISTINCT FROM jsonb_build_object('kind', 'manual_entry', 'entry_id', NEW.id::text) THEN
            RAISE EXCEPTION 'manual assay origin disagrees' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
"""

_TRIGGERS = (
    ("acquisition_source_segments", "segment", "acquisition_id, data_source_id, run_id, workspace_id, channel_key, channel_kind, mapping_policy, segment_metadata", _SEGMENT_FUNCTION),
    ("measurements_raw", "raw", "acquisition_id, acquisition_source_segment_id, data_source_id, column_name", _RAW_FUNCTION),
    ("measurements_normalized", "normalized", "acquisition_id, acquisition_source_segment_id, raw_measurement_id", _NORMALIZED_FUNCTION),
    ("measurements", "curated", "acquisition_id, acquisition_source_segment_id, normalized_measurement_id, ingestion_job_id, observation_origin", _CURATED_FUNCTION),
    ("assay_results", "assay", "acquisition_id, acquisition_source_segment_id, data_source_id, ingestion_job_id, measurement_id, measurement_type_id, observation_origin", _ASSAY_FUNCTION),
)
_IMMUTABLE = (
    ("acquisitions", ("id", "workspace_id", "run_id", "source_kind", "native_origin", "identity_status", "instrument_label", "channel_label", "technical_replicate_label")),
    ("acquisition_source_segments", ("id", "workspace_id", "run_id", "acquisition_id", "data_source_id", "channel_key", "channel_kind", "mapping_policy", "segment_metadata")),
    ("measurements_raw", ("acquisition_id", "acquisition_source_segment_id", "row_index", "column_name")),
    ("measurements_normalized", ("acquisition_id", "acquisition_source_segment_id")),
    ("measurements", ("acquisition_id", "acquisition_source_segment_id", "observation_origin")),
    ("assay_results", ("acquisition_id", "acquisition_source_segment_id", "observation_origin")),
)


def _create_guards() -> None:
    for table, suffix, columns, body in _TRIGGERS:
        name = f"fermplot_check_{suffix}_acquisition"
        op.execute(f"CREATE FUNCTION public.{name}() RETURNS trigger LANGUAGE plpgsql AS $$ {body} $$")
        op.execute(f"""
            CREATE CONSTRAINT TRIGGER trg_{suffix}_acquisition
            AFTER INSERT OR UPDATE OF {columns} ON public.{table}
            DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.{name}()
        """)
    for table, columns in _IMMUTABLE:
        arguments = ", ".join(f"'{column}'" for column in columns)
        op.execute(f"""
            CREATE TRIGGER trg_{table}_immutable_acquisition
            BEFORE UPDATE OF {', '.join(columns)} ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity({arguments})
        """)


def upgrade() -> None:
    """Preserve proven source channels and leave unresolved historical observations unassigned."""
    _create_identity_tables()
    _add_observation_columns()
    _backfill()
    _create_guards()
    op.drop_index("uq_measurements_generation_metric_instant", table_name="measurements")
    op.create_index(
        "uq_measurements_generation_acquisition_metric_instant", "measurements",
        ["ingestion_job_id", "acquisition_id", "measurement_type_id", "ts_utc"],
        unique=True, postgresql_where=sa.text("ts_utc IS NOT NULL"),
    )


def downgrade() -> None:
    """Refuse to discard recorded acquisition identity or independent observations."""
    raise RuntimeError("Acquisition identity is retained; restore a verified backup instead")
