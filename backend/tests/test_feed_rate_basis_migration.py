"""Feed rate catalogue and stored declarations across migration replay."""

from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, RunSolution, Unit
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import load_unit_resolver
from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration


def test_rate_migration_round_trips_and_keeps_earlier_solutions(guarded_database):
    script = ScriptDirectory.from_config(alembic_config(guarded_database.migration_database_url))
    change = next(
        rev for rev in script.walk_revisions() if rev.path.endswith("_feed_rate_basis.py")
    )
    previous = change.down_revision
    assert isinstance(previous, str)
    target = prepared_target(guarded_database, "feed_basis", previous)
    engine = create_engine(target.migration_database_url)
    run_id = uuid4()
    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name, status) "
                    "SELECT :run, id, 'Run', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
                ),
                {"run": run_id},
            )
            db.execute(
                text(
                    "INSERT INTO run_solutions (workspace_id, run_id, name, principal_id, "
                    "actor_name, declared_at) "
                    "SELECT workspace_id, id, 'Existing feed', :principal, 'Scientist', now() "
                    "FROM runs WHERE id = :run"
                ),
                {"run": run_id, "principal": uuid4()},
            )

        for action, revision in (
            ("upgrade", change.revision),
            ("downgrade", previous),
            ("upgrade", change.revision),
        ):
            migrated = _alembic(target, action, revision)
            assert migrated.returncode == 0, migrated.stderr
            with Session(engine) as db:
                if action == "downgrade":
                    assert (
                        db.scalar(
                            select(MeasurementType).where(
                                MeasurementType.code == "feed_volume_rate"
                            )
                        )
                        is None
                    )
                    continue
                feed = db.scalars(select(RunSolution).where(RunSolution.run_id == run_id)).one()
                assert (feed.name, feed.rate_basis) == ("Existing feed", None)
                resolver = load_unit_resolver(db)
                for code, target_unit, expected in (
                    ("feed_volume_rate", "L/h", 0.002),
                    ("feed_volume_rate_per_liter", "L/(h·L)", 0.002),
                    ("feed_mass_rate", "kg/h", 0.002),
                    ("feed_mass_rate_per_liter", "g/(h·L)", 2),
                ):
                    unit = db.scalars(
                        select(Unit)
                        .join(MeasurementType, MeasurementType.default_unit_id == Unit.id)
                        .where(MeasurementType.code == code)
                    ).one()
                    target_row = resolver.resolve(target_unit).unit
                    assert target_row is not None
                    assert normalize_value(2, unit, target_row) == pytest.approx(expected)
    finally:
        engine.dispose()
