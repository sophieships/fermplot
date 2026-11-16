"""Refuse an assay result that is not on an assay acquisition through an assay segment.

The assay guard from revision 0017 accepted a result on a time-series acquisition through
a ``parser_column`` segment, which is how the corpus loader wrote every assay until it
loaded them as assay uploads (ADR-0007, invariant A4). The guard now refuses a result
whose acquisition is not an assay acquisition, or whose segment is not an
``assay_results`` segment. Three kinds of row stay outside that rule as before: a result
with no acquisition, which is unresolved legacy lineage; a projection, which names its
curated measurement and must carry that measurement's acquisition; and a former
projection whose measurement was deleted, which keeps the identity it already had as long
as nothing else about it changes in the same write.

Nothing is dropped and stored rows are not rechecked, so alpha's corpus assays stay as the
older loader wrote them until alpha is rebuilt from empty (#1997). The deploy itself needs
no corpus reload: the loader adopts a run it loaded before this revision with a warning
and leaves its assays in place, and replacing the corpus reloads them as assay uploads.

The downgrade restores the 0017 guard.

Revision ID: assay_acquisition_20261115_01
Revises: analyser_units_20261115_01
Create Date: 2026-11-15
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "assay_acquisition_20261115_01"
down_revision = "analyser_units_20261115_01"
branch_labels = None
depends_on = None

_ASSAY_FUNCTION = """
    DECLARE acquisition_run uuid; acquisition_workspace uuid; acquisition_kind text;
            run_workspace uuid; origin jsonb; source_id uuid; source_run uuid;
            channel_kind text; job_source uuid; projection_acquisition uuid;
            projection_segment uuid; projection_origin jsonb;
    BEGIN
        IF TG_OP = 'UPDATE' AND OLD.measurement_id IS NOT NULL AND NEW.measurement_id IS NULL
           AND NEW.data_source_id IS NOT DISTINCT FROM OLD.data_source_id
           AND NEW.ingestion_job_id IS NOT DISTINCT FROM OLD.ingestion_job_id
           AND NEW.measurement_type_id IS NOT DISTINCT FROM OLD.measurement_type_id THEN
            RETURN NEW;
        END IF;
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
        SELECT run_id, workspace_id, source_kind, native_origin
        INTO acquisition_run, acquisition_workspace, acquisition_kind, origin
        FROM public.acquisitions WHERE id = NEW.acquisition_id FOR KEY SHARE;
        SELECT workspace_id INTO run_workspace FROM public.runs WHERE id = NEW.run_id FOR KEY SHARE;
        IF acquisition_run IS DISTINCT FROM NEW.run_id OR acquisition_workspace IS DISTINCT FROM run_workspace THEN
            RAISE EXCEPTION 'assay acquisition belongs to another run or workspace' USING ERRCODE = '23514';
        END IF;
        IF NEW.measurement_id IS NULL AND acquisition_kind IS DISTINCT FROM 'assay' THEN
            RAISE EXCEPTION 'assay result is not on an assay acquisition' USING ERRCODE = '23514';
        END IF;
        IF NEW.acquisition_source_segment_id IS NOT NULL THEN
            SELECT data_source_id, run_id, segment.channel_kind
            INTO source_id, source_run, channel_kind
            FROM public.acquisition_source_segments segment
            WHERE id = NEW.acquisition_source_segment_id FOR KEY SHARE;
            IF NEW.measurement_id IS NULL AND channel_kind IS DISTINCT FROM 'assay_results' THEN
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
            IF NEW.measurement_id IS NULL AND NEW.observation_origin IS DISTINCT FROM jsonb_build_object(
                'kind', 'assay_result', 'data_source_id', source_id::text,
                'sample_id', NEW.sample_id::text,
                'measurement_type_id', NEW.measurement_type_id::text) THEN
                RAISE EXCEPTION 'assay logical origin disagrees' USING ERRCODE = '23514';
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


def _replace_guard(body: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION public.fermplot_check_assay_acquisition() "
        f"RETURNS trigger LANGUAGE plpgsql AS $$ {body} $$"
    )


def _acquisition_revision():
    path = Path(__file__).with_name("0017_acquisition_identity.py")
    spec = importlib.util.spec_from_file_location("acquisition_identity_0017", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    """Accept an acquired assay only on an assay acquisition and segment, or as a projection."""
    _replace_guard(_ASSAY_FUNCTION)


def downgrade() -> None:
    """Restore the 0017 guard, which also accepts a time-series source cell."""
    _replace_guard(_acquisition_revision()._ASSAY_FUNCTION)
