"""Store assay repeat identities and group new manual entries into assay sets.

Existing results and acquisitions keep their identities. Alpha needs no corpus reload.
Downgrade requires a backup once a repeat identity or a manual assay set is stored.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "assay_repeats_20261207"
down_revision = "pilot_catalogue_scope_20261206"
branch_labels = None
depends_on = None

_GENERATION_INDEX = "uq_assay_results_generation_identity"
_MANUAL_INDEX = "uq_acquisitions_manual_assay_set"
_MANUAL_REPEAT_INDEX = "uq_assay_results_manual_repeat"
_REPEAT_CHECK = "chk_assay_results_repeat_ordinal"
_BASE_COLUMNS = ["ingestion_job_id", "sample_id", "measurement_type_id"]
_REPEAT_COLUMNS = ["aliquot", "injection", "repeat_ordinal"]
_MANUAL_REPEAT_WHERE = "observation_origin->>'kind' = 'manual_entry' AND repeat_ordinal IS NOT NULL"
_GUARDED_COLUMNS = (
    "acquisition_id, acquisition_source_segment_id, data_source_id, ingestion_job_id, "
    "measurement_id, measurement_type_id, observation_origin"
)
_IMPORTED_ORIGIN = "'measurement_type_id', NEW.measurement_type_id::text) THEN"
_REPEAT_ORIGIN = """'measurement_type_id', NEW.measurement_type_id::text)
                || jsonb_strip_nulls(jsonb_build_object('aliquot', NEW.aliquot,
                    'injection', NEW.injection, 'repeat_ordinal', NEW.repeat_ordinal)) THEN"""
_ENTRY_ORIGIN = "OR origin->>'entry_id' IS DISTINCT FROM NEW.id::text"
_SET_OR_ENTRY_ORIGIN = """OR NOT coalesce(CASE WHEN origin ? 'assay_set' THEN
                  origin - 'assay_set' = jsonb_build_object('schema_version', 1, 'kind', 'manual_entry')
                  AND origin->'assay_set'->>'measurement_type_id' = NEW.measurement_type_id::text
                  AND origin->'assay_set'->'method' = to_jsonb(public.fermplot_manual_assay_method_key(NEW.method))
                  AND (origin->'assay_set') - ARRAY['measurement_type_id', 'method'] = '{}'::jsonb
                  AND NEW.repeat_ordinal IS NOT NULL
              ELSE origin->>'entry_id' = NEW.id::text END, false)"""


def _guard_revision():
    path = Path(__file__).with_name("0084_assay_acquisition_guard.py")
    spec = importlib.util.spec_from_file_location("assay_acquisition_0084", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _replace_trigger(columns: str) -> None:
    op.execute("DROP TRIGGER trg_assay_acquisition ON public.assay_results")
    op.execute(f"""
        CREATE CONSTRAINT TRIGGER trg_assay_acquisition
        AFTER INSERT OR UPDATE OF {columns} ON public.assay_results
        DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_check_assay_acquisition()
    """)


def _generation_index(*, repeats: bool) -> None:
    op.drop_index(_GENERATION_INDEX, table_name="assay_results")
    op.create_index(
        _GENERATION_INDEX,
        "assay_results",
        [*_BASE_COLUMNS, *(_REPEAT_COLUMNS if repeats else [])],
        unique=True,
        postgresql_where=sa.text("ingestion_job_id IS NOT NULL"),
        postgresql_nulls_not_distinct=repeats or None,
    )


def upgrade() -> None:
    """Allow source repeats and metric and method sets for manual entries."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("assay_results", sa.Column("aliquot", sa.String(255)))
    op.add_column("assay_results", sa.Column("injection", sa.String(255)))
    op.add_column("assay_results", sa.Column("repeat_ordinal", sa.Integer()))
    op.create_check_constraint(_REPEAT_CHECK, "assay_results", "repeat_ordinal > 0")
    _generation_index(repeats=True)
    op.create_index(
        _MANUAL_REPEAT_INDEX,
        "assay_results",
        ["acquisition_id", "sample_id", "measurement_type_id", "repeat_ordinal"],
        unique=True,
        postgresql_where=sa.text(_MANUAL_REPEAT_WHERE),
    )
    op.create_index(
        _MANUAL_INDEX,
        "acquisitions",
        ["run_id", sa.text("(native_origin['assay_set'])")],
        unique=True,
        postgresql_where=sa.text("native_origin ? 'assay_set'"),
    )
    op.execute(r"""
        CREATE FUNCTION public.fermplot_manual_assay_method_key(method text)
        RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE
        RETURN lower(btrim(coalesce(method, ''),
            U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F\0020\0085\00A0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029\202F\205F\3000'))
    """)
    guard = _guard_revision()
    guard._replace_guard(
        guard._ASSAY_FUNCTION.replace(_IMPORTED_ORIGIN, _REPEAT_ORIGIN).replace(
            _ENTRY_ORIGIN, _SET_OR_ENTRY_ORIGIN
        )
    )
    _replace_trigger(", ".join([_GUARDED_COLUMNS, *_REPEAT_COLUMNS, "method"]))


def downgrade() -> None:
    """Restore the old identity rules while all stored identities still fit them."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE assay_results, acquisitions IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM assay_results WHERE aliquot IS NOT NULL
                       OR injection IS NOT NULL OR repeat_ordinal IS NOT NULL)
               OR EXISTS (SELECT 1 FROM acquisitions WHERE native_origin ? 'assay_set') THEN
                RAISE EXCEPTION 'Assay repeats and manual sets are retained; restore a backup';
            END IF;
        END $$
    """)
    guard = _guard_revision()
    guard._replace_guard(guard._ASSAY_FUNCTION)
    _replace_trigger(_GUARDED_COLUMNS)
    op.execute("DROP FUNCTION public.fermplot_manual_assay_method_key(text)")
    op.drop_index(_MANUAL_INDEX, table_name="acquisitions")
    op.drop_index(_MANUAL_REPEAT_INDEX, table_name="assay_results")
    _generation_index(repeats=False)
    op.drop_constraint(_REPEAT_CHECK, "assay_results", type_="check")
    for column in reversed(_REPEAT_COLUMNS):
        op.drop_column("assay_results", column)
