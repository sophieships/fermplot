"""Verify that the production-start event kind preserves catalogue order."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_production_start_downgrade_restores_catalog_order(guarded_database):
    previous = "volumetric_gas_rate_20261207"
    target = prepared_target(guarded_database, "production_start", previous)
    engine = create_engine(target.migration_database_url)
    catalog = text("SELECT code, position FROM event_kinds ORDER BY position")
    try:
        with engine.connect() as connection:
            original = connection.execute(catalog).all()

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            with_production = connection.execute(catalog).all()

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as connection:
            restored = connection.execute(catalog).all()
        assert restored[:-1] == original
        assert restored[-1].code == "production_start"

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            assert connection.execute(catalog).all() == with_production
    finally:
        engine.dispose()
