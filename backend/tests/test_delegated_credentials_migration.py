"""Delegated credential upgrade, reversal and the rows the database itself refuses."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.db.test_database import reset_test_database
from tests.test_schema_baseline import _alembic

pytestmark = pytest.mark.integration

REVISION = "delegated_tokens_20260906_01"
PREVIOUS_REVISION = "boards_20260906_01"

_INSERT_CREDENTIAL = text(
    """
    INSERT INTO delegated_credentials (
        id, workspace_id, user_id, name, secret_hash, fingerprint,
        role_ceiling, resource_mode, expires_at
    ) VALUES (
        :id, :workspace_id, :user_id, 'Synthetic agent', :secret_hash, :fingerprint,
        'viewer', 'workspace', CURRENT_TIMESTAMP + interval '30 days'
    )
    """
)
_INSERT_AUDIT = text(
    """
    INSERT INTO audit_logs (actor, action, target_type, target_id, row_hash)
    VALUES ('Synthetic operator', 'create', 'delegated_credential', :target_id, :row_hash)
    """
)


def _seed_bearer(connection):
    workspace_id = connection.execute(
        text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
    ).scalar_one()
    user_id = connection.execute(
        text(
            "INSERT INTO users (email, display_name)"
            " VALUES (:email, 'Synthetic bearer') RETURNING id"
        ),
        {"email": f"bearer-{uuid4()}@example.test"},
    ).scalar_one()
    return workspace_id, user_id


def _mint(connection, workspace_id, user_id, *, credential_id=None):
    credential_id = credential_id or uuid4()
    digest = uuid4().hex + uuid4().hex
    connection.execute(
        _INSERT_CREDENTIAL,
        {
            "id": credential_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "secret_hash": digest,
            "fingerprint": digest[:16],
        },
    )
    connection.execute(
        _INSERT_AUDIT, {"target_id": str(credential_id), "row_hash": digest}
    )
    return credential_id


@pytest.fixture
def minted(guarded_database):
    """Upgrade a sibling database to head and leave one issued credential in it."""
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_delegated"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.begin() as connection:
            workspace_id, user_id = _seed_bearer(connection)
            credential_id = _mint(connection, workspace_id, user_id)
            connection.execute(
                text(
                    "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                    " VALUES (:credential_id, 'data:read')"
                ),
                {"credential_id": credential_id},
            )
        yield target, engine, workspace_id, user_id, credential_id
    finally:
        engine.dispose()


def test_a_minted_credential_does_not_block_the_downgrade(minted):
    target, engine, _, _, credential_id = minted

    down = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert down.returncode == 0, down.stderr
    with engine.begin() as connection:
        surviving = connection.execute(
            text("SELECT count(*) FROM audit_logs WHERE target_id = :id"),
            {"id": str(credential_id)},
        ).scalar_one()
        tables = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.tables"
                " WHERE table_name LIKE 'delegated_credential%'"
            )
        ).scalar_one()
    up = _alembic(target, "upgrade", REVISION)

    assert surviving == 1
    assert tables == 0
    assert up.returncode == 0, up.stderr


def test_the_narrowed_vocabulary_still_refuses_a_new_delegated_audit_row(minted):
    target, engine, _, _, _ = minted
    assert _alembic(target, "downgrade", PREVIOUS_REVISION).returncode == 0

    with pytest.raises(DBAPIError) as refused, engine.begin() as connection:
        connection.execute(
            _INSERT_AUDIT, {"target_id": str(uuid4()), "row_hash": uuid4().hex}
        )

    assert "audit_logs_target_type_check" in str(refused.value)
