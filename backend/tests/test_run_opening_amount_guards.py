"""Database enforcement of run opening amount declarations."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import Run, RunOpeningAmount, Workspace
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


def test_opening_amount_requires_a_known_species_reason_and_owning_run(migrated_engine):
    engine = migrated_engine
    with Session(engine) as db:
        owner = db.scalars(select(Workspace).order_by(Workspace.slug).limit(1)).one()
        other = Workspace(slug="another-opening-owner", name="Another owner")
        db.add(other)
        db.flush()
        run = Run(name="Opening amount run", workspace_id=owner.id, status="draft")
        db.add(run)
        db.flush()
        run_id, workspace_id, other_id = run.id, owner.id, other.id
        db.commit()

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

    with Session(engine) as db:
        db.delete(db.get_one(Run, run_id))
        db.commit()
        assert not db.scalars(select(RunOpeningAmount)).all()
