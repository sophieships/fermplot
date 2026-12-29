"""Service identity and retained authority across the verifier migration."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration
_PREVIOUS = "response_quantity_20261207"


def test_service_identity_survives_a_round_trip_and_integrations_block_reversal(guarded_database):
    target = prepared_target(guarded_database, "service_principal", _PREVIOUS)
    engine = create_engine(target.migration_database_url)
    try:
        system = text("SELECT name, kind, is_active FROM service_principals WHERE id = :id")
        identity = {"id": SYSTEM_PRINCIPAL_ID}
        with engine.connect() as db:
            original = db.execute(system, identity).one()

        for operation, destination in (
            ("upgrade", "service_principal_keys_20261208"),
            ("downgrade", _PREVIOUS),
            ("upgrade", "service_principal_keys_20261208"),
        ):
            moved = _alembic(target, operation, destination)
            assert moved.returncode == 0, moved.stderr
            with engine.connect() as db:
                assert db.execute(system, identity).one() == original

        with engine.begin() as db:
            integration = db.scalar(
                text("INSERT INTO service_principals (name) VALUES ('Bench') RETURNING id")
            )
        refused = _alembic(target, "downgrade", _PREVIOUS)
        assert refused.returncode != 0
        assert "integration principals whose hashes are gone" in refused.stderr
        with engine.connect() as db:
            assert db.execute(system, {"id": integration}).one() == ("Bench", "integration", True)
    finally:
        engine.dispose()


def test_upgrade_refuses_stored_shared_key_authority_after_downgrade(guarded_database):
    target = prepared_target(
        guarded_database, "stored_authority", "service_principal_keys_20261208"
    )
    rolled_back = _alembic(target, "downgrade", _PREVIOUS)
    assert rolled_back.returncode == 0, rolled_back.stderr
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as db:
            board_id = db.scalar(
                text("""
                    INSERT INTO boards (workspace_id, title, principal_id, principal_type,
                                        actor_name, credential_kind, api_key_fingerprint)
                    SELECT id, 'Evidence', :actor, 'service', 'Integration', 'api_key', :fingerprint
                    FROM workspaces ORDER BY id LIMIT 1 RETURNING id
                """),
                {"actor": uuid4(), "fingerprint": "a" * 64},
            )
            db.execute(
                text("UPDATE boards SET title = 'Reviewed', record_revision = 2 WHERE id = :id"),
                {"id": board_id},
            )

        refused = _alembic(target, "upgrade", "service_principal_keys_20261208")
        assert refused.returncode != 0
        assert "Cannot upgrade 0169 while boards contains api_key authority" in refused.stderr
        with engine.connect() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == _PREVIOUS
            assert db.execute(
                text("SELECT title, api_key_fingerprint FROM boards WHERE id = :id"),
                {"id": board_id},
            ).one() == ("Reviewed", "a" * 64)
    finally:
        engine.dispose()
