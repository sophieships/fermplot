"""A legacy manual result keeps its acquisition through the assay-repeat revision."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_assay_repeat_migration_round_trips_a_legacy_manual_result(guarded_database):
    previous = "pilot_catalogue_scope_20261206"
    revision = "assay_repeats_20261207"
    target = prepared_target(guarded_database, "assay_repeats", previous)
    engine = create_engine(target.migration_database_url)
    ids = {name: uuid4() for name in ("run", "sample", "metric", "acquisition", "result")}
    try:
        with engine.begin() as connection:
            for statement in (
                """INSERT INTO measurement_types (id, code, name)
                   VALUES (:metric, 'repeat_probe', 'Repeat probe')""",
                """INSERT INTO runs (id, workspace_id, name)
                   SELECT :run, id, 'Assay repeat migration' FROM workspaces ORDER BY slug LIMIT 1""",
                "INSERT INTO samples (id, run_id, sample_code) VALUES (:sample, :run, 'S10')",
                """INSERT INTO acquisitions
                       (id, workspace_id, run_id, source_kind, identity_status, native_origin)
                   SELECT :acquisition, workspace_id, id, 'assay', 'recorded',
                          jsonb_build_object('schema_version', 1, 'kind', 'manual_entry',
                                             'entry_id', CAST(:result AS text))
                   FROM runs WHERE id = :run""",
                """INSERT INTO assay_results
                       (id, sample_id, run_id, measurement_type_id,
                        acquisition_id, observation_origin, value_numeric)
                   VALUES (:result, :sample, :run, :metric, :acquisition,
                           jsonb_build_object('kind', 'manual_entry',
                                              'entry_id', CAST(:result AS text)), 5.4)""",
            ):
                connection.execute(text(statement), ids)

        for action, destination in (
            ("upgrade", revision),
            ("downgrade", previous),
            ("upgrade", revision),
        ):
            result = _alembic(target, action, destination)
            assert result.returncode == 0, result.stdout + result.stderr
            with engine.connect() as connection:
                row = connection.execute(
                    text("""
                    SELECT r.acquisition_id, r.value_numeric, a.native_origin
                    FROM assay_results r JOIN acquisitions a ON a.id = r.acquisition_id
                    WHERE r.id = :result
                """),
                    ids,
                ).one()
                assert (row.acquisition_id, row.value_numeric) == (ids["acquisition"], 5.4)
                assert row.native_origin["entry_id"] == str(ids["result"])
    finally:
        engine.dispose()
