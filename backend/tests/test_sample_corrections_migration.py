"""The correction migration preserves recorded sample and assay values."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_populated_observations_upgrade_and_downgrade_until_corrected(guarded_database):
    previous = "factor_bindings_20261205_01"
    target = prepared_target(guarded_database, "sample_corrections", previous)
    engine = create_engine(target.migration_database_url)
    ids = {name: uuid4() for name in ("run", "sample", "metric", "assay")}
    try:
        with engine.begin() as connection:
            for statement in (
                (
                    "INSERT INTO runs (id, workspace_id, name) "
                    "SELECT :run, id, 'Correction migration' FROM workspaces ORDER BY slug LIMIT 1"
                ),
                (
                    "INSERT INTO samples (id, run_id, sample_code, sample_time_hours, volume_ml) "
                    "VALUES (:sample, :run, 'S-1', 4, 50)"
                ),
                (
                    "INSERT INTO measurement_types (id, code, name) "
                    "VALUES (:metric, 'correction_probe', 'Correction probe')"
                ),
                (
                    "INSERT INTO assay_results (id, run_id, sample_id, measurement_type_id, value_numeric) "
                    "VALUES (:assay, :run, :sample, :metric, 1.25)"
                ),
            ):
                connection.execute(text(statement), ids)

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            sample = connection.execute(
                text(
                    "SELECT sample_time_hours, volume_ml, correction_history FROM samples WHERE id = :sample"
                ),
                ids,
            ).one()
            assay = connection.execute(
                text(
                    "SELECT value_numeric, correction_history FROM assay_results WHERE id = :assay"
                ),
                ids,
            ).one()
        assert sample == (4, 50, [])
        assert assay == (1.25, [])
        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE assay_results SET value_numeric = 1.5, "
                    'correction_history = \'[{"before": 1.25, "after": 1.5}]\' '
                    "WHERE id = :assay"
                ),
                ids,
            )
        refused = _alembic(target, "downgrade", previous)
        assert refused.returncode != 0
        assert "correction history requires a backup" in refused.stderr
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT value_numeric FROM assay_results WHERE id = :assay"), ids
                )
                == 1.5
            )
    finally:
        engine.dispose()
