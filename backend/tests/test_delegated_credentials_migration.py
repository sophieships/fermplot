"""Delegated credential upgrade, reversal and the rows the database itself refuses."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.delegated_credentials import fingerprint_of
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
            "fingerprint": fingerprint_of(digest),
        },
    )
    connection.execute(
        _INSERT_AUDIT, {"target_id": str(credential_id), "row_hash": digest}
    )
    return credential_id


def _credential_state(engine, credential_id):
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT * FROM delegated_credentials WHERE id = :id"),
            {"id": credential_id},
        ).mappings().one()


def _grant_values(engine, credential_id, table="delegated_credential_scopes", column="scope"):
    with engine.connect() as connection:
        return connection.execute(
            text(f"SELECT {column} FROM {table} WHERE credential_id = :id"),
            {"id": credential_id},
        ).scalars().all()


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


def test_direct_sql_refuses_a_fingerprint_that_is_not_its_own_digest(minted):
    _, engine, workspace_id, user_id, _ = minted
    digest = uuid4().hex + uuid4().hex
    row = {
        "id": uuid4(),
        "workspace_id": workspace_id,
        "user_id": user_id,
        "secret_hash": digest,
        "fingerprint": fingerprint_of(digest),
    }

    # Positive control: the derived fingerprint is accepted.
    with engine.begin() as connection:
        connection.execute(_INSERT_CREDENTIAL, row)

    with engine.begin() as connection, pytest.raises(DBAPIError) as mislabelled:
        connection.execute(
            _INSERT_CREDENTIAL, {**row, "id": uuid4(), "fingerprint": digest[:16]}
        )
    not_a_digest = "not a digest".ljust(64, "z")
    with engine.begin() as connection, pytest.raises(DBAPIError) as unhashed:
        connection.execute(
            _INSERT_CREDENTIAL,
            {
                **row,
                "id": uuid4(),
                "secret_hash": not_a_digest,
                "fingerprint": fingerprint_of(not_a_digest),
            },
        )

    assert mislabelled.value.orig.sqlstate == "23514"
    assert unhashed.value.orig.sqlstate == "23514"
    assert (
        mislabelled.value.orig.diag.constraint_name == "chk_delegated_credentials_fingerprint"
    )
    assert unhashed.value.orig.diag.constraint_name == "chk_delegated_credentials_secret_hash"


def test_the_narrowed_vocabulary_still_refuses_a_new_delegated_audit_row(minted):
    target, engine, _, _, _ = minted
    assert _alembic(target, "downgrade", PREVIOUS_REVISION).returncode == 0

    with pytest.raises(DBAPIError) as refused, engine.begin() as connection:
        connection.execute(
            _INSERT_AUDIT, {"target_id": str(uuid4()), "row_hash": uuid4().hex}
        )

    assert refused.value.orig.sqlstate == "23514"
    assert refused.value.orig.diag.constraint_name == "audit_logs_target_type_check"


def test_an_issued_credential_takes_no_edit_but_its_own_revocation(minted):
    _, engine, _, _, credential_id = minted

    issued = _credential_state(engine, credential_id)

    with pytest.raises(DBAPIError) as renamed, engine.begin() as connection:
        connection.execute(
            text("UPDATE delegated_credentials SET name = 'widened' WHERE id = :id"),
            {"id": credential_id},
        )
    with pytest.raises(DBAPIError) as raised, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials SET role_ceiling = 'scientist' WHERE id = :id"
            ),
            {"id": credential_id},
        )
    with pytest.raises(DBAPIError) as extended, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET expires_at = expires_at + interval '365 days' WHERE id = :id"
            ),
            {"id": credential_id},
        )
    assert _credential_state(engine, credential_id) == issued
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET revoked_at = CURRENT_TIMESTAMP, revoked_reason = 'revoked_by_holder'"
                " WHERE id = :id"
            ),
            {"id": credential_id},
        )
        revoked_at = connection.execute(
            text("SELECT revoked_at FROM delegated_credentials WHERE id = :id"),
            {"id": credential_id},
        ).scalar_one()

    assert renamed.value.orig.sqlstate == "23514"
    assert raised.value.orig.sqlstate == "23514"
    assert extended.value.orig.sqlstate == "23514"
    assert revoked_at is not None


def test_a_revocation_cannot_be_undone(minted):
    _, engine, _, _, credential_id = minted
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET revoked_at = CURRENT_TIMESTAMP, revoked_reason = 'revoked_by_holder'"
                " WHERE id = :id"
            ),
            {"id": credential_id},
        )

    revoked = _credential_state(engine, credential_id)
    assert revoked["revoked_at"] is not None
    with pytest.raises(DBAPIError) as restored, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET revoked_at = NULL, revoked_reason = NULL WHERE id = :id"
            ),
            {"id": credential_id},
        )

    assert restored.value.orig.sqlstate == "23514"
    assert _credential_state(engine, credential_id) == revoked


def test_a_revoked_credential_takes_no_further_write(minted):
    _, engine, _, _, credential_id = minted
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET revoked_at = CURRENT_TIMESTAMP, revoked_reason = 'revoked_by_holder'"
                " WHERE id = :id"
            ),
            {"id": credential_id},
        )

    with pytest.raises(DBAPIError) as rewritten, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials SET revoked_reason = 'rotated' WHERE id = :id"
            ),
            {"id": credential_id},
        )
    with engine.begin() as connection:
        reason = connection.execute(
            text("SELECT revoked_reason FROM delegated_credentials WHERE id = :id"),
            {"id": credential_id},
        ).scalar_one()

    assert rewritten.value.orig.sqlstate == "23514"
    assert reason == "revoked_by_holder"


def test_a_no_op_update_cannot_reopen_a_sealed_grant(minted):
    """A tuple rewritten to its own values still carries this transaction's xmin."""
    _, engine, _, _, credential_id = minted

    with pytest.raises(DBAPIError) as widened, engine.begin() as connection:
        connection.execute(
            text("UPDATE delegated_credentials SET name = name WHERE id = :id"),
            {"id": credential_id},
        )
        connection.execute(
            text(
                "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                " VALUES (:id, 'artifacts:draft')"
            ),
            {"id": credential_id},
        )
    with engine.begin() as connection:
        scopes = connection.execute(
            text(
                "SELECT scope FROM delegated_credential_scopes WHERE credential_id = :id"
            ),
            {"id": credential_id},
        ).scalars().all()

    assert widened.value.orig.sqlstate == "23514"
    assert scopes == ["data:read"]


def test_a_revoking_transaction_cannot_widen_the_grant_it_closes(minted):
    _, engine, _, _, credential_id = minted

    with pytest.raises(DBAPIError) as widened, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET revoked_at = CURRENT_TIMESTAMP, revoked_reason = 'revoked_by_holder'"
                " WHERE id = :id"
            ),
            {"id": credential_id},
        )
        connection.execute(
            text(
                "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                " VALUES (:id, 'artifacts:draft')"
            ),
            {"id": credential_id},
        )
    with engine.begin() as connection:
        state = connection.execute(
            text("SELECT revoked_at FROM delegated_credentials WHERE id = :id"),
            {"id": credential_id},
        ).scalar_one()

    assert widened.value.orig.sqlstate == "23514"
    assert state is None
    assert _grant_values(engine, credential_id) == ["data:read"]


@pytest.mark.parametrize(
    ("table", "columns", "values"),
    [
        ("delegated_credential_scopes", "credential_id, scope", ":credential_id, 'artifacts:read'"),
        (
            "delegated_credential_runs",
            "credential_id, run_id, workspace_id",
            ":credential_id, :run_id, :workspace_id",
        ),
    ],
)
def test_a_grant_table_refuses_a_row_added_after_issue(minted, table, columns, values):
    _, engine, workspace_id, _, credential_id = minted
    with engine.begin() as connection:
        run_id = connection.execute(
            text(
                "INSERT INTO runs (workspace_id, name) VALUES (:workspace_id, 'Later run')"
                " RETURNING id"
            ),
            {"workspace_id": workspace_id},
        ).scalar_one()

    with pytest.raises(DBAPIError) as widened, engine.begin() as connection:
        connection.execute(
            text(f"INSERT INTO {table} ({columns}) VALUES ({values})"),
            {"credential_id": credential_id, "run_id": run_id, "workspace_id": workspace_id},
        )

    assert widened.value.orig.sqlstate == "23514"
    if table == "delegated_credential_scopes":
        assert _grant_values(engine, credential_id) == ["data:read"]
    else:
        assert _grant_values(engine, credential_id, table, "run_id") == []


def test_a_scope_row_cannot_be_repointed_after_issue(minted):
    _, engine, _, _, credential_id = minted

    with pytest.raises(DBAPIError) as repointed, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credential_scopes SET scope = 'artifacts:draft'"
                " WHERE credential_id = :id"
            ),
            {"id": credential_id},
        )

    assert repointed.value.orig.sqlstate == "23514"
    assert _grant_values(engine, credential_id) == ["data:read"]


def test_a_grant_row_is_accepted_in_the_transaction_that_issues_it(minted):
    _, engine, workspace_id, user_id, _ = minted
    credential_id = uuid4()

    with engine.begin() as connection:
        _mint(connection, workspace_id, user_id, credential_id=credential_id)
        connection.execute(
            text(
                "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                " VALUES (:credential_id, 'data:read')"
            ),
            {"credential_id": credential_id},
        )
        scopes = connection.execute(
            text(
                "SELECT count(*) FROM delegated_credential_scopes WHERE credential_id = :id"
            ),
            {"id": credential_id},
        ).scalar_one()

    assert scopes == 1
