"""Replay the migration that backfills reconstructed volume accounting."""

from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.domain import RunVolumeSource
from app.services.run_volume_sources import volume_declaration
from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration


def test_rebuilt_declarations_are_backfilled_on_upgrade_and_reupgrade(guarded_database):
    scripts = ScriptDirectory.from_config(alembic_config(guarded_database.migration_database_url))
    migration = next(
        script
        for script in scripts.walk_revisions()
        if script.doc == "Declare whether reconstructed volume counts gas exchange and evaporation."
    )
    previous = migration.down_revision
    assert isinstance(previous, str)
    target = prepared_target(guarded_database, "rebuilt_volume", previous)
    engine = create_engine(target.migration_database_url)
    rebuilt, measured = uuid4(), uuid4()
    try:
        with engine.begin() as db:
            metric_id = db.scalar(
                text("""
                INSERT INTO measurement_types (code, name, quantity_kind)
                VALUES ('migration_volume', 'Migration volume', 'volume') RETURNING id
            """)
            )
            for row_id, source, reading in (
                (rebuilt, "reconstructed", None),
                (measured, "measured", "ungassed_volume"),
            ):
                run_id, workspace_id = db.execute(
                    text("""
                    INSERT INTO runs (workspace_id, name, status)
                    SELECT id, :source, 'completed' FROM workspaces ORDER BY slug LIMIT 1
                    RETURNING id, workspace_id
                """),
                    {"source": source},
                ).one()
                db.execute(
                    text("""
                    INSERT INTO run_volume_sources
                        (id, workspace_id, run_id, source, reading, metric_id,
                         principal_id, actor_name, declared_at)
                    VALUES (:id, :workspace, :run, :source, :reading, :metric,
                            :principal, 'Migration test', now())
                """),
                    {
                        "id": row_id,
                        "workspace": workspace_id,
                        "run": run_id,
                        "source": source,
                        "reading": reading,
                        "metric": metric_id,
                        "principal": uuid4(),
                    },
                )

        upgraded = _alembic(target, "upgrade", migration.revision)
        assert upgraded.returncode == 0, upgraded.stderr
        with Session(engine) as db:
            row = db.get_one(RunVolumeSource, rebuilt)
            assert volume_declaration(row).gas_and_evaporation == "not_counted"
            row.gas_and_evaporation = "counted"
            row.density_form, row.density_g_per_l, row.density_source = "constant", 1030, "Broth"
            row.evaporation_g_per_h, row.evaporation_source = 1.5, "Condensate trap"
            db.commit()

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        upgraded = _alembic(target, "upgrade", migration.revision)
        assert upgraded.returncode == 0, upgraded.stderr
        with Session(engine) as db:
            declaration = volume_declaration(db.get_one(RunVolumeSource, rebuilt))
            assert declaration.gas_and_evaporation == "not_counted"
            assert declaration.density is None
            assert declaration.evaporation is None
            probe = volume_declaration(db.get_one(RunVolumeSource, measured))
            assert probe.reading == "ungassed_volume"
            assert probe.gas_and_evaporation is None
    finally:
        engine.dispose()
