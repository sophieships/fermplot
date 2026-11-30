"""Revision source_fp_index_20261014_01: workspace catalogue status reads by data source."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "run_ts_index_20261014_01"
INDEX_REVISION = "source_fp_index_20261014_01"

_INDEX_STATE = text(
    """
    SELECT i.indisvalid, pg_get_indexdef(c.oid)
    FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid
    WHERE c.relname = 'idx_norm_source_catalogue_fingerprint'
    """
)


def _state(engine) -> tuple[list[tuple[bool, str]], str]:
    with engine.connect() as connection:
        return (
            [tuple(row) for row in connection.execute(_INDEX_STATE)],
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
        )


def test_upgrade_builds_the_source_fingerprint_index_and_downgrade_drops_it(guarded_database):
    target = prepared_target(guarded_database, "source_fingerprint_index", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        assert _state(engine) == ([], PREVIOUS_REVISION)

        upgrade = _alembic(target, "upgrade", INDEX_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _state(engine) == (
            [
                (
                    True,
                    (
                        "CREATE INDEX idx_norm_source_catalogue_fingerprint ON public.measurements_normalized "
                        "USING btree (data_source_id, (((norm_metadata -> 'scientific_unit_evidence'::text) "
                        "->> 'catalogue_fingerprint'::text))) WHERE (((norm_metadata -> "
                        "'scientific_unit_evidence'::text) ->> 'catalogue_fingerprint'::text) IS NOT NULL)"
                    ),
                )
            ],
            INDEX_REVISION,
        )

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _state(engine) == ([], PREVIOUS_REVISION)
    finally:
        engine.dispose()
