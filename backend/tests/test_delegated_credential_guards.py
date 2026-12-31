"""Database enforcement of credential, grant and stored authority rules."""

from uuid import uuid4

import pytest
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.digests import short_fingerprint
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.models.domain import DelegatedScope
from tests.migration_fixtures import (
    _refusal,
    _refused,
    postgres_error,
)
from tests.migration_fixtures import (
    migrated_engine as migrated_engine,
)

pytestmark = pytest.mark.integration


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
    INSERT INTO audit_logs (actor, action, target_type, target_id)
    VALUES ('Synthetic operator', 'create', 'delegated_credential', :target_id)
    """
)


def _seed_credential(connection):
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
    return workspace_id, user_id, _mint(connection, workspace_id, user_id)


def _mint(connection, workspace_id, user_id, *, credential_id=None, scope="data:read"):
    credential_id = credential_id or uuid4()
    digest = uuid4().hex + uuid4().hex
    connection.execute(
        _INSERT_CREDENTIAL,
        {
            "id": credential_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "secret_hash": digest,
            "fingerprint": short_fingerprint(digest.encode()),
        },
    )
    connection.execute(_INSERT_AUDIT, {"target_id": str(credential_id)})
    connection.execute(
        text(
            "INSERT INTO delegated_credential_scopes (credential_id, scope)"
            " VALUES (:credential_id, :scope)"
        ),
        {"credential_id": credential_id, "scope": scope},
    )
    return credential_id


def _credential_state(engine, credential_id):
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT * FROM delegated_credentials WHERE id = :id"),
                {"id": credential_id},
            )
            .mappings()
            .one()
        )


def _grant_values(engine, credential_id, table="delegated_credential_scopes", column="scope"):
    with engine.connect() as connection:
        return (
            connection.execute(
                text(f"SELECT {column} FROM {table} WHERE credential_id = :id"),
                {"id": credential_id},
            )
            .scalars()
            .all()
        )


@pytest.fixture
def minted(migrated_engine):
    with migrated_engine.begin() as connection:
        credential = _seed_credential(connection)
    return migrated_engine, *credential


def test_direct_sql_refuses_a_fingerprint_that_is_not_its_own_digest(minted):
    engine, workspace_id, user_id, _ = minted
    digest = uuid4().hex + uuid4().hex
    row = {
        "id": uuid4(),
        "workspace_id": workspace_id,
        "user_id": user_id,
        "secret_hash": digest,
        "fingerprint": short_fingerprint(digest.encode()),
    }

    # Positive control: the derived fingerprint is accepted.
    with engine.begin() as connection:
        connection.execute(_INSERT_CREDENTIAL, row)

    with engine.begin() as connection, pytest.raises(DBAPIError) as mislabelled:
        connection.execute(_INSERT_CREDENTIAL, {**row, "id": uuid4(), "fingerprint": digest[:16]})
    not_a_digest = "not a digest".ljust(64, "z")
    with engine.begin() as connection, pytest.raises(DBAPIError) as unhashed:
        connection.execute(
            _INSERT_CREDENTIAL,
            {
                **row,
                "id": uuid4(),
                "secret_hash": not_a_digest,
                "fingerprint": short_fingerprint(not_a_digest.encode()),
            },
        )

    assert postgres_error(mislabelled.value).sqlstate == "23514"
    assert postgres_error(unhashed.value).sqlstate == "23514"
    assert (
        postgres_error(mislabelled.value).diag.constraint_name
        == "chk_delegated_credentials_fingerprint"
    )
    assert (
        postgres_error(unhashed.value).diag.constraint_name
        == "chk_delegated_credentials_secret_hash"
    )


def test_an_issued_credential_takes_no_edit_but_its_own_revocation(minted):
    engine, _, _, credential_id = minted

    issued = _credential_state(engine, credential_id)

    with pytest.raises(DBAPIError) as renamed, engine.begin() as connection:
        connection.execute(
            text("UPDATE delegated_credentials SET name = 'widened' WHERE id = :id"),
            {"id": credential_id},
        )
    with pytest.raises(DBAPIError) as raised, engine.begin() as connection:
        connection.execute(
            text("UPDATE delegated_credentials SET role_ceiling = 'scientist' WHERE id = :id"),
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

    assert postgres_error(renamed.value).sqlstate == "23514"
    assert postgres_error(raised.value).sqlstate == "23514"
    assert postgres_error(extended.value).sqlstate == "23514"
    assert revoked_at is not None


def test_a_revocation_cannot_be_undone(minted):
    engine, _, _, credential_id = minted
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

    assert postgres_error(restored.value).sqlstate == "23514"
    assert _credential_state(engine, credential_id) == revoked


def test_a_revoked_credential_takes_no_further_write(minted):
    engine, _, _, credential_id = minted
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
                "UPDATE delegated_credentials SET revoked_reason = 'revoked_by_workspace_admin' WHERE id = :id"
            ),
            {"id": credential_id},
        )
    with engine.begin() as connection:
        reason = connection.execute(
            text("SELECT revoked_reason FROM delegated_credentials WHERE id = :id"),
            {"id": credential_id},
        ).scalar_one()

    assert postgres_error(rewritten.value).sqlstate == "23514"
    assert reason == "revoked_by_holder"


def test_a_no_op_update_cannot_reopen_a_sealed_grant(minted):
    """A rewrite would give the credential the current transaction's issuing identity."""
    engine, _, _, credential_id = minted

    for statement, reason in (
        ("UPDATE delegated_credentials SET name = name WHERE id = :id", "accepts no update"),
        (
            "UPDATE delegated_credential_scopes SET scope = scope WHERE credential_id = :id",
            "was issued in an earlier transaction",
        ),
    ):
        state, message = _refusal(engine, statement, {"id": credential_id})
        assert state == "23514"
        assert reason in message
    assert _grant_values(engine, credential_id) == ["data:read"]


def test_a_revoking_transaction_cannot_widen_the_grant_it_closes(minted):
    engine, _, _, credential_id = minted

    with engine.connect() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credentials"
                " SET revoked_at = CURRENT_TIMESTAMP, revoked_reason = 'revoked_by_holder'"
                " WHERE id = :id"
            ),
            {"id": credential_id},
        )
        with pytest.raises(DBAPIError) as widened:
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

    assert postgres_error(widened.value).sqlstate == "23514"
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
    engine, workspace_id, _, credential_id = minted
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

    assert postgres_error(widened.value).sqlstate == "23514"
    if table == "delegated_credential_scopes":
        assert _grant_values(engine, credential_id) == ["data:read"]
    else:
        assert _grant_values(engine, credential_id, table, "run_id") == []


def test_a_scope_row_cannot_be_repointed_after_issue(minted):
    engine, _, _, credential_id = minted

    with pytest.raises(DBAPIError) as repointed, engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE delegated_credential_scopes SET scope = 'artifacts:draft'"
                " WHERE credential_id = :id"
            ),
            {"id": credential_id},
        )

    assert postgres_error(repointed.value).sqlstate == "23514"
    assert _grant_values(engine, credential_id) == ["data:read"]


def test_a_grant_row_is_accepted_in_the_transaction_that_issues_it(minted):
    engine, workspace_id, user_id, _ = minted
    credential_id = uuid4()

    with engine.begin() as connection:
        _mint(connection, workspace_id, user_id, credential_id=credential_id)

    assert _grant_values(engine, credential_id) == ["data:read"]


_INSERT_RECEIPT = (
    "INSERT INTO command_receipts (id, workspace_id, principal_id, principal_type, operation,"
    " idempotency_key, request_hash, status_code, result_kind, result_id, delegated_credential_id)"
    " VALUES (:id, :workspace_id, :principal_id, :principal_type, 'boards.create', :key,"
    " :digest, 201, 'board', :id, :credential_id)"
)


def _receipt(workspace_id, user_id, credential_id, principal_type="user"):
    return {
        "id": uuid4(),
        "workspace_id": workspace_id,
        "principal_id": user_id,
        "principal_type": principal_type,
        "key": str(uuid4()),
        "digest": "0" * 64,
        "credential_id": credential_id,
    }


def test_a_receipt_names_only_a_user_credential_of_its_own_workspace(migrated_engine):
    with migrated_engine.begin() as connection:
        workspace_id, user_id, credential_id = _seed_credential(connection)
        other_workspace = connection.execute(
            text(
                "INSERT INTO workspaces (slug, name) VALUES ('elsewhere', 'Elsewhere') RETURNING id"
            )
        ).scalar_one()
        connection.execute(text(_INSERT_RECEIPT), _receipt(workspace_id, user_id, credential_id))

    assert _refused(
        migrated_engine, _INSERT_RECEIPT, _receipt(other_workspace, user_id, credential_id)
    ) == ("23503", "command_receipts_delegated_credential_id_fkey")
    assert _refused(migrated_engine, _INSERT_RECEIPT, _receipt(workspace_id, user_id, uuid4())) == (
        "23503",
        "command_receipts_delegated_credential_id_fkey",
    )
    assert _refused(
        migrated_engine,
        _INSERT_RECEIPT,
        _receipt(workspace_id, user_id, credential_id, principal_type="service"),
    ) == ("23514", "chk_command_receipts_delegated_principal")


def test_a_grant_stores_every_known_scope_and_no_other(minted):
    engine, workspace_id, user_id, _ = minted
    for scope in DelegatedScope:
        with engine.begin() as connection:
            credential_id = _mint(connection, workspace_id, user_id, scope=scope.value)
        assert _grant_values(engine, credential_id) == [scope.value]

    with pytest.raises(IntegrityError) as unknown, engine.begin() as connection:
        _mint(connection, workspace_id, user_id, scope="runs:write")
    assert postgres_error(unknown.value).diag.constraint_name == (
        "chk_delegated_credential_scopes_scope"
    )


def _stores(connection, table: str, accepted: str, kind: str, principal_type: str) -> bool:
    row = {
        "principal_id": str(uuid4()),
        "principal_type": principal_type,
        "credential_kind": kind,
    }
    query = f"SELECT {accepted} FROM jsonb_populate_record(NULL::{table}, :row)"
    return connection.scalar(text(query).bindparams(bindparam("row", row, type_=JSONB)))


def test_no_table_stores_a_shared_key_as_the_authority_of_a_record(migrated_engine):
    """Evaluates each stored constraint, so a new authority table is covered when it is added."""
    with migrated_engine.connect() as connection:
        tables = connection.scalars(
            text(
                "SELECT table_name FROM information_schema.columns"
                " WHERE table_schema = 'public' AND column_name = 'credential_kind'"
            )
        ).all()
        assert {"artifacts", "boards", "jobs", "report_publications"} <= set(tables)
        for table in tables:
            rules = connection.scalars(
                text(
                    "SELECT pg_get_expr(conbin, conrelid) FROM pg_constraint"
                    " WHERE contype = 'c' AND conrelid = to_regclass(:table)"
                    " AND pg_get_expr(conbin, conrelid) LIKE '%credential_kind%'"
                ),
                {"table": table},
            ).all()
            accepted = " AND ".join(f"({rule}) IS NOT FALSE" for rule in rules) or "true"

            assert _stores(connection, table, accepted, "development", "user"), table
            assert not _stores(connection, table, accepted, "api_key", "service"), table
            assert not _stores(connection, table, accepted, "api_key", "user"), table


def test_only_the_system_identity_is_a_system_principal(migrated_engine):
    kind = "chk_service_principals_kind"
    insert = "INSERT INTO service_principals (name, kind) VALUES ('Bench', 'system')"
    assert _refused(migrated_engine, insert) == ("23514", kind)
    demote = "UPDATE service_principals SET kind = 'integration' WHERE id = :id"
    assert _refused(migrated_engine, demote, {"id": SYSTEM_PRINCIPAL_ID}) == ("23514", kind)
