"""Exercise upgrade and rollback of the expanded run-volume declarations."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

_PREVIOUS = "board_item_layout_20261208"
_REVISION = "run_volume_inputs_20261208"


@pytest.fixture
def volume_migration(guarded_database):
    target = prepared_target(guarded_database, "run_volume_inputs", _PREVIOUS)
    engine = create_engine(target.migration_database_url)
    run, metric = uuid4(), uuid4()
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                    INSERT INTO measurement_types (id, code, name, quantity_kind)
                    VALUES (:metric, 'volume_migration_probe', 'Vessel volume', 'volume')
                """),
                {"metric": metric},
            )
            connection.execute(
                text("""
                    INSERT INTO runs (id, workspace_id, name, status)
                    SELECT :run, id, 'Volume migration', 'completed'
                    FROM workspaces ORDER BY slug LIMIT 1
                """),
                {"run": run},
            )
            connection.execute(
                text("""
                    INSERT INTO run_volume_sources (
                        workspace_id, run_id, source, reading, metric_id,
                        principal_id, actor_name, declared_at
                    )
                    SELECT workspace_id, id, 'measured', 'ungassed_volume', :metric,
                        :principal, 'tester', now() FROM runs WHERE id = :run
                """),
                {"run": run, "metric": metric, "principal": uuid4()},
            )
        yield target, engine, run
    finally:
        engine.dispose()


def test_upgrade_requires_correcting_an_existing_non_positive_density(volume_migration):
    target, engine, run = volume_migration
    with engine.begin() as connection:
        connection.execute(
            text("""
                UPDATE run_volume_sources
                SET source = 'reconstructed', reading = NULL, gas_and_evaporation = 'counted',
                    density_form = 'constant', density_g_per_l = 0, density_source = 'Lab reading'
                WHERE run_id = :run
            """),
            {"run": run},
        )

    refused = _alembic(target, "upgrade", _REVISION)

    assert refused.returncode == 1, refused.stderr
    assert (
        "Cannot upgrade 0167 while run volume sources declare a density at or below zero"
        in refused.stderr
    )
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == _PREVIOUS
        corrected = connection.execute(
            text("""
                UPDATE run_volume_sources SET density_g_per_l = 1030
                WHERE run_id = :run AND density_g_per_l = 0 RETURNING run_id
            """),
            {"run": run},
        )
        assert corrected.scalar_one() == run

    upgraded = _alembic(target, "upgrade", _REVISION)
    assert upgraded.returncode == 0, upgraded.stderr


def test_downgrade_requires_removing_density_from_measured_volume(volume_migration):
    target, engine, run = volume_migration
    add_density = """
        UPDATE run_volume_sources
        SET density_form = 'constant', density_g_per_l = 1030, density_source = 'Lab reading'
        WHERE run_id = :run
    """
    upgraded = _alembic(target, "upgrade", _REVISION)
    assert upgraded.returncode == 0, upgraded.stderr
    with engine.begin() as connection:
        connection.execute(text(add_density), {"run": run})

    refused = _alembic(target, "downgrade", _PREVIOUS)
    assert refused.returncode == 1, refused.stderr
    assert "Cannot downgrade 0167 while measured volume declares a density" in refused.stderr
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == _REVISION
        assert (
            connection.scalar(
                text("SELECT density_g_per_l FROM run_volume_sources WHERE run_id = :run"),
                {"run": run},
            )
            == 1030
        )
        connection.execute(
            text("""
                UPDATE run_volume_sources
                SET density_form = NULL, density_g_per_l = NULL, density_source = NULL
                WHERE run_id = :run
            """),
            {"run": run},
        )

    downgraded = _alembic(target, "downgrade", _PREVIOUS)
    assert downgraded.returncode == 0, downgraded.stderr
    assert _refused(engine, add_density, {"run": run}) == (
        "23514",
        "chk_run_volume_sources_density_form",
    )
    reupgraded = _alembic(target, "upgrade", _REVISION)
    assert reupgraded.returncode == 0, reupgraded.stderr
    with engine.begin() as connection:
        connection.execute(text(add_density), {"run": run})
