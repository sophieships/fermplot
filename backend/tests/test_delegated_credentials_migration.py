"""Delegated credential upgrade, reversal and the rows the database itself refuses."""

from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.digests import short_fingerprint
from tests.migration_fixtures import (
    _alembic,
    _refused,
    alembic_config,
    prepared_target,
)
from tests.migration_fixtures import (
    migrated_engine as migrated_engine,
)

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
            "fingerprint": short_fingerprint(digest.encode()),
        },
    )
    connection.execute(_INSERT_AUDIT, {"target_id": str(credential_id)})
    connection.execute(
        text(
            "INSERT INTO delegated_credential_scopes (credential_id, scope)"
            " VALUES (:credential_id, 'data:read')"
        ),
        {"credential_id": credential_id},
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


@pytest.fixture
def historical_credential(guarded_database):
    target = prepared_target(guarded_database, "delegated", REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            credential = _seed_credential(connection)
        yield target, engine, *credential
    finally:
        engine.dispose()


def test_a_minted_credential_does_not_block_the_downgrade(historical_credential):
    target, engine, _, _, credential_id = historical_credential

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

    assert mislabelled.value.orig.sqlstate == "23514"
    assert unhashed.value.orig.sqlstate == "23514"
    assert mislabelled.value.orig.diag.constraint_name == "chk_delegated_credentials_fingerprint"
    assert unhashed.value.orig.diag.constraint_name == "chk_delegated_credentials_secret_hash"


def test_the_narrowed_vocabulary_still_refuses_a_new_delegated_audit_row(historical_credential):
    target, engine, _, _, _ = historical_credential
    assert _alembic(target, "downgrade", PREVIOUS_REVISION).returncode == 0

    with pytest.raises(DBAPIError) as refused, engine.begin() as connection:
        connection.execute(_INSERT_AUDIT, {"target_id": str(uuid4())})

    assert refused.value.orig.sqlstate == "23514"
    assert refused.value.orig.diag.constraint_name == "audit_logs_target_type_check"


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

    assert renamed.value.orig.sqlstate == "23514"
    assert raised.value.orig.sqlstate == "23514"
    assert extended.value.orig.sqlstate == "23514"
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

    assert restored.value.orig.sqlstate == "23514"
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
            text("UPDATE delegated_credentials SET revoked_reason = 'rotated' WHERE id = :id"),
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
    """A rewrite would give the credential the current transaction's issuing identity."""
    engine, _, _, credential_id = minted

    with engine.connect() as connection, pytest.raises(DBAPIError) as refused:
        connection.execute(
            text("UPDATE delegated_credentials SET name = name WHERE id = :id"),
            {"id": credential_id},
        )
    with engine.begin() as connection:
        scopes = (
            connection.execute(
                text("SELECT scope FROM delegated_credential_scopes WHERE credential_id = :id"),
                {"id": credential_id},
            )
            .scalars()
            .all()
        )

    assert refused.value.orig.sqlstate == "23514"
    assert "accepts no update" in refused.value.orig.diag.message_primary
    assert scopes == ["data:read"]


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

    assert widened.value.orig.sqlstate == "23514"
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

    assert repointed.value.orig.sqlstate == "23514"
    assert _grant_values(engine, credential_id) == ["data:read"]


def test_a_grant_row_is_accepted_in_the_transaction_that_issues_it(minted):
    engine, workspace_id, user_id, _ = minted
    credential_id = uuid4()

    with engine.begin() as connection:
        _mint(connection, workspace_id, user_id, credential_id=credential_id)
        scopes = connection.execute(
            text("SELECT count(*) FROM delegated_credential_scopes WHERE credential_id = :id"),
            {"id": credential_id},
        ).scalar_one()

    assert scopes == 1


_INSERT_RECEIPT = (
    "INSERT INTO command_receipts (id, workspace_id, principal_id, principal_type, operation,"
    " idempotency_key, request_hash, status_code, result_kind, result_id, delegated_credential_id)"
    " VALUES (:id, :workspace_id, :principal_id, :principal_type, 'boards.create', :key,"
    " :digest, 201, 'board', :id, :credential_id)"
)
_GRANT_DRAFT = (
    "INSERT INTO delegated_credential_scopes (credential_id, scope)"
    " VALUES (:credential_id, 'experiments:draft')"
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


def _study_draft_revisions(target) -> tuple[str, str]:
    """Return the study-draft revision and its parent, found by file name."""
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script
        for script in scripts.walk_revisions()
        if script.path.endswith("_delegated_study_draft.py")
    ]
    return script.revision, script.down_revision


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


def test_the_study_draft_downgrade_removes_the_grant_and_the_receipt_reference(guarded_database):
    target = prepared_target(guarded_database, "study_draft", "head")
    _, previous = _study_draft_revisions(target)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace_id, user_id, credential_id = _seed_credential(connection)
            connection.execute(text(_GRANT_DRAFT), {"credential_id": credential_id})
            receipt = _receipt(workspace_id, user_id, credential_id)
            connection.execute(text(_INSERT_RECEIPT), receipt)

        down = _alembic(target, "downgrade", previous)
        assert down.returncode == 0, down.stderr
        assert _grant_values(engine, credential_id) == ["data:read"]
        with engine.connect() as connection:
            kept = connection.execute(
                text("SELECT to_jsonb(r) FROM command_receipts r WHERE id = :id"),
                {"id": receipt["id"]},
            ).scalar_one()
        assert "delegated_credential_id" not in kept
        with engine.connect() as connection:
            _, _, later = _seed_credential(connection)
            with pytest.raises(DBAPIError) as refused:
                connection.execute(text(_GRANT_DRAFT), {"credential_id": later})
        assert refused.value.orig.sqlstate == "23514"

        up = _alembic(target, "upgrade", "head")
        assert up.returncode == 0, up.stderr
        with engine.begin() as connection:
            _, _, later = _seed_credential(connection)
            connection.execute(text(_GRANT_DRAFT), {"credential_id": later})
        assert sorted(_grant_values(engine, later)) == ["data:read", "experiments:draft"]
        check = _alembic(target, "check")
        assert check.returncode == 0, check.stdout + check.stderr
    finally:
        engine.dispose()
