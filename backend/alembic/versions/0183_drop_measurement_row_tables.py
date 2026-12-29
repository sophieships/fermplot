"""Drop legacy measurement row tables and ``assay_results.measurement_id``.

Stages 1 through 3 moved all product reads and curation writes onto
``measurement_channels`` and ``measurement_point_overrides``. This revision drops
``measurements``, ``measurements_normalized``, and ``measurements_raw``, their
indexes and triggers, the seven trigger functions used only by those tables, and the
unused ``assay_results.measurement_id`` column along with its FK, index, censoring
clause, and trigger branches. ``fermplot_keep_lineage_identity`` and
``fermplot_validation_flags_are_valid`` stay in place for the remaining tables.

Alpha corpus reload: Stage 1 (``measurement_channels``) shipped on 2026-11-10 and
alpha was rebuilt on 2026-11-17, so alpha should already hold channel rows for every
generation and should not need a corpus reload. Before deploying in place, run the
read-only alpha verification query to confirm zero completed time-series generations
lack ``measurement_channels`` rows and zero ``assay_results`` rows hold
``measurement_id`` without a time-series ``source_cell`` origin. If any generation
lacks channel rows, rebuild alpha from the corpus instead of migrating in place.

Downgrade is refused because the dropped row tables cannot be reconstructed from
channel rows; restore from the pre-migration backup instead.

Revision ID: drop_measurement_rows_20261228
Revises: audit_export_action_20261228
"""

from alembic import op

revision = "drop_measurement_rows_20261228"
down_revision = "audit_export_action_20261228"
branch_labels = None
depends_on = None

_ASSAY_LINEAGE_FUNCTION = """
    DECLARE
        linked_run_id uuid;
    BEGIN
        SELECT run_id INTO linked_run_id
        FROM public.samples WHERE id = NEW.sample_id
        FOR SHARE;
        IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
            RAISE EXCEPTION 'assay sample belongs to another run'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.data_source_id IS NOT NULL THEN
            SELECT run_id INTO linked_run_id
            FROM public.data_sources WHERE id = NEW.data_source_id
            FOR SHARE;
            IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                RAISE EXCEPTION 'assay source belongs to another run'
                    USING ERRCODE = '23514';
            END IF;
        END IF;

        RETURN NEW;
    END;
"""

_ASSAY_ACQUISITION_FUNCTION = """
    DECLARE acquisition_run uuid; acquisition_workspace uuid; acquisition_kind text;
            run_workspace uuid; origin jsonb; source_id uuid; source_run uuid;
            channel_kind text; job_source uuid;
    BEGIN
        IF NEW.acquisition_id IS NULL THEN RETURN NEW; END IF;
        SELECT run_id, workspace_id, source_kind, native_origin
        INTO acquisition_run, acquisition_workspace, acquisition_kind, origin
        FROM public.acquisitions WHERE id = NEW.acquisition_id FOR KEY SHARE;
        SELECT workspace_id INTO run_workspace FROM public.runs WHERE id = NEW.run_id FOR KEY SHARE;
        IF acquisition_run IS DISTINCT FROM NEW.run_id OR acquisition_workspace IS DISTINCT FROM run_workspace THEN
            RAISE EXCEPTION 'assay acquisition belongs to another run or workspace' USING ERRCODE = '23514';
        END IF;
        IF acquisition_kind IS DISTINCT FROM 'assay' THEN
            RAISE EXCEPTION 'assay result is not on an assay acquisition' USING ERRCODE = '23514';
        END IF;
        IF NEW.acquisition_source_segment_id IS NOT NULL THEN
            SELECT data_source_id, run_id, segment.channel_kind
            INTO source_id, source_run, channel_kind
            FROM public.acquisition_source_segments segment
            WHERE id = NEW.acquisition_source_segment_id FOR KEY SHARE;
            IF channel_kind IS DISTINCT FROM 'assay_results' THEN
                RAISE EXCEPTION 'assay result is not on an assay segment' USING ERRCODE = '23514';
            END IF;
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
            IF NEW.observation_origin IS DISTINCT FROM jsonb_build_object(
                'kind', 'assay_result', 'data_source_id', source_id::text,
                'sample_id', NEW.sample_id::text,
                'measurement_type_id', NEW.measurement_type_id::text)
                || jsonb_strip_nulls(jsonb_build_object('aliquot', NEW.aliquot,
                    'injection', NEW.injection, 'repeat_ordinal', NEW.repeat_ordinal)) THEN
                RAISE EXCEPTION 'assay logical origin disagrees' USING ERRCODE = '23514';
            END IF;
        ELSIF NEW.data_source_id IS NOT NULL OR NEW.ingestion_job_id IS NOT NULL
              OR origin->>'kind' IS DISTINCT FROM 'manual_entry'
              OR NOT coalesce(CASE WHEN origin ? 'assay_set' THEN
                  origin - 'assay_set' = jsonb_build_object('schema_version', 1, 'kind', 'manual_entry')
                  AND origin->'assay_set'->>'measurement_type_id' = NEW.measurement_type_id::text
                  AND origin->'assay_set'->'method' = to_jsonb(public.fermplot_manual_assay_method_key(NEW.method))
                  AND (origin->'assay_set') - ARRAY['measurement_type_id', 'method'] = '{}'::jsonb
                  AND NEW.repeat_ordinal IS NOT NULL
              ELSE origin->>'entry_id' = NEW.id::text END, false)
              OR NEW.observation_origin IS DISTINCT FROM jsonb_build_object('kind', 'manual_entry', 'entry_id', NEW.id::text) THEN
            RAISE EXCEPTION 'manual assay origin disagrees' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
"""

_ASSAY_GUARDED_COLUMNS = (
    "acquisition_id, acquisition_source_segment_id, data_source_id, ingestion_job_id, "
    "measurement_type_id, observation_origin, aliquot, injection, repeat_ordinal, method"
)

_DROPPED_FUNCTIONS = (
    "fermplot_check_curated_acquisition",
    "fermplot_check_curated_measurement_lineage",
    "fermplot_check_normalized_acquisition",
    "fermplot_check_normalized_measurement_lineage",
    "fermplot_keep_normalized_mapping_identity",
    "fermplot_check_raw_acquisition",
    "fermplot_check_raw_measurement_lineage",
)


def upgrade() -> None:
    """Drop legacy measurement row tables, their functions, and assay_results.measurement_id."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1
                FROM public.assay_results ar
                LEFT JOIN public.acquisitions a ON a.id = ar.acquisition_id
                WHERE ar.measurement_id IS NOT NULL
                  AND (
                      a.source_kind = 'timeseries'
                      AND ar.observation_origin->>'kind' = 'source_cell'
                  ) IS NOT TRUE
            ) THEN
                RAISE EXCEPTION
                    'assay_results row with measurement_id lacks a timeseries source_cell origin';
            END IF;
        END $$
    """)
    op.execute(
        "CREATE OR REPLACE FUNCTION public.fermplot_check_assay_lineage() "
        f"RETURNS trigger LANGUAGE plpgsql AS $$ {_ASSAY_LINEAGE_FUNCTION} $$"
    )
    op.execute(
        "CREATE OR REPLACE FUNCTION public.fermplot_check_assay_acquisition() "
        f"RETURNS trigger LANGUAGE plpgsql AS $$ {_ASSAY_ACQUISITION_FUNCTION} $$"
    )
    op.execute("DROP TRIGGER trg_assay_acquisition ON public.assay_results")
    op.execute(f"""
        CREATE CONSTRAINT TRIGGER trg_assay_acquisition
        AFTER INSERT OR UPDATE OF {_ASSAY_GUARDED_COLUMNS} ON public.assay_results
        DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_assay_acquisition()
    """)
    op.drop_constraint("chk_assay_results_censoring", "assay_results", type_="check")
    op.create_check_constraint(
        "chk_assay_results_censoring",
        "assay_results",
        "censoring IS NULL OR (censoring IN ('left', 'right') AND value_numeric IS NOT NULL "
        "AND (observation_origin IS NULL "
        "OR observation_origin->>'kind' IS DISTINCT FROM 'source_cell'))",
    )
    op.drop_index("idx_assay_results_measurement_id", table_name="assay_results")
    op.drop_constraint("assay_results_measurement_id_fkey", "assay_results", type_="foreignkey")
    op.drop_column("assay_results", "measurement_id")

    op.drop_table("measurements")
    op.drop_table("measurements_normalized")
    op.drop_table("measurements_raw")

    for function in _DROPPED_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{function}()")


def downgrade() -> None:
    """Refuse downgrade because dropped row tables cannot be reconstructed."""
    raise RuntimeError(
        "Dropped measurement row tables cannot be reconstructed; restore a pre-migration backup."
    )
