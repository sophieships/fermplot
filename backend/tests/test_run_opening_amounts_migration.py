"""Opening declaration ownership and history through a migration round trip."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import insert, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import Run, RunOpeningAmount, Workspace
from tests.migration_fixtures import _alembic, alembic_config
from tests.migration_fixtures import migration_database as migration_database

pytestmark = pytest.mark.integration


def test_opening_amount_schema_can_upgrade_downgrade_and_reupgrade(migration_database):
    target, engine = migration_database
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    revision = scripts.get_revision("opening_amounts_")

    previous = revision.down_revision
    assert isinstance(previous, str)
    first = _alembic(target, "upgrade", previous)
    assert first.returncode == 0, first.stderr
    with Session(engine) as db:
        owner = db.scalars(select(Workspace).order_by(Workspace.slug).limit(1)).one()
        other = Workspace(slug="another-opening-owner", name="Another owner")
        db.add(other)
        db.flush()
        run = Run(name="Opening amount migration", workspace_id=owner.id, status="draft")
        db.add(run)
        db.flush()
        run_id, workspace_id, other_id = run.id, owner.id, other.id
        db.commit()

    upgrade = _alembic(target, "upgrade", revision.revision)
    assert upgrade.returncode == 0, upgrade.stderr
    base = {
        "run_id": run_id,
        "species": "product",
        "reason": "The medium held no product.",
        "principal_id": uuid4(),
        "actor_name": "A scientist",
        "declared_at": datetime(2026, 12, 6, tzinfo=UTC),
    }
    with Session(engine) as db:
        for values in (
            {**base, "workspace_id": other_id},
            {**base, "workspace_id": workspace_id, "reason": " \t \n "},
            {**base, "workspace_id": workspace_id, "species": "unknown_species"},
        ):
            with pytest.raises(IntegrityError), db.begin_nested():
                db.execute(insert(RunOpeningAmount).values(id=uuid4(), **values))
        db.add(RunOpeningAmount(id=uuid4(), workspace_id=workspace_id, **base))
        db.commit()

    downgrade = _alembic(target, "downgrade", previous)
    assert downgrade.returncode == 0, downgrade.stderr
    assert not inspect(engine).has_table("run_opening_amounts")
    reupgrade = _alembic(target, "upgrade", revision.revision)
    assert reupgrade.returncode == 0, reupgrade.stderr
    with Session(engine) as db:
        assert db.get(Run, run_id) is not None
        assert not db.scalars(select(RunOpeningAmount)).all()
        db.add(RunOpeningAmount(id=uuid4(), workspace_id=workspace_id, **base))
        db.commit()
        db.delete(db.get_one(Run, run_id))
        db.commit()
        assert not db.scalars(select(RunOpeningAmount)).all()
