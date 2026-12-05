"""Pilot plan registration history across an upgrade and a refused downgrade."""

from datetime import UTC, datetime

import pytest
from psycopg.errors import UniqueViolation
from sqlalchemy import create_engine, insert, select
from sqlalchemy.exc import IntegrityError

from app.models.domain import PilotCatalogueRegistration
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "amount_units_20261204_01"
REVISION = "pilot_plan_epoch_20261204_01"


def test_upgrade_retains_registrations_and_enforces_one_per_epoch(guarded_database):
    target = prepared_target(guarded_database, "pilot_plan_epoch", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    registration = PilotCatalogueRegistration
    add_plan = (
        insert(registration)
        .values(
            plan={},
            plan_digest="a" * 64,
            catalogue_digest="b" * 64,
            reviewer="Fixture reviewer",
            reviewed_at=datetime(2026, 12, 4, tzinfo=UTC),
            operator_actor="Fixture operator",
            audit_log_id=1,
        )
        .returning(registration.id)
    )
    try:
        with engine.begin() as connection:
            original_id = connection.scalar(add_plan.values(catalogue_epoch=1))

        upgrade = _alembic(target, "upgrade", REVISION)
        assert upgrade.returncode == 0, upgrade.stderr

        with engine.begin() as connection:
            new_id = connection.scalar(add_plan.values(catalogue_epoch=2))
            with pytest.raises(IntegrityError) as duplicate, connection.begin_nested():
                connection.execute(add_plan.values(catalogue_epoch=2))
            assert isinstance(duplicate.value.orig, UniqueViolation)

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode != 0
        assert "UniqueViolation" in downgrade.stderr
        with engine.connect() as connection:
            epochs = connection.execute(select(registration.id, registration.catalogue_epoch))
            assert set(epochs) == {
                (original_id, 1),
                (new_id, 2),
            }
    finally:
        engine.dispose()
