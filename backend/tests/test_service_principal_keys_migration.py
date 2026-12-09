"""The service identity survives the verifier migration."""

import pytest
from sqlalchemy import create_engine, text

from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_service_identity_survives_a_round_trip_and_integrations_block_reversal(guarded_database):
    previous = "response_quantity_20261207"
    target = prepared_target(guarded_database, "service_principal", previous)
    engine = create_engine(target.migration_database_url)
    try:
        system = text("SELECT name, kind, is_active FROM service_principals WHERE id = :id")
        identity = {"id": SYSTEM_PRINCIPAL_ID}
        with engine.connect() as db:
            original = db.execute(system, identity).one()

        for operation, destination in (
            ("upgrade", "head"),
            ("downgrade", previous),
            ("upgrade", "head"),
        ):
            moved = _alembic(target, operation, destination)
            assert moved.returncode == 0, moved.stderr
            with engine.connect() as db:
                assert db.execute(system, identity).one() == original

        with engine.begin() as db:
            integration = db.scalar(
                text("INSERT INTO service_principals (name) VALUES ('Bench') RETURNING id")
            )
        refused = _alembic(target, "downgrade", previous)
        assert refused.returncode != 0
        assert "integration principals whose hashes are gone" in refused.stderr
        with engine.connect() as db:
            assert db.execute(system, {"id": integration}).one() == ("Bench", "integration", True)
    finally:
        engine.dispose()
