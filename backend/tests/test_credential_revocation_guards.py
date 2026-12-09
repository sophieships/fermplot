"""Database constraints on session and delegated credential revocation."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.digests import short_fingerprint
from app.models.domain import CredentialRevocationReason, SessionRevocationReason
from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = [pytest.mark.integration, pytest.mark.core]

SESSION_CHECK = "chk_user_sessions_revoked_reason"
CREDENTIAL_CHECK = "chk_delegated_credentials_revoked_reason"
UNKNOWN = ["rotated", "Logout", "workspace_active", ""]

_INSERT_SESSION = (
    "INSERT INTO user_sessions (id, user_id, current_token_id, revoked_at, revoked_reason) "
    "VALUES (:id, :user_id, :token, now(), :reason)"
)
_INSERT_CREDENTIAL = (
    "INSERT INTO delegated_credentials (id, workspace_id, user_id, name, secret_hash,"
    " fingerprint, role_ceiling, resource_mode, expires_at, revoked_at, revoked_reason)"
    " SELECT :id, id, :user_id, 'Synthetic agent', :digest, :fingerprint, 'viewer',"
    " 'workspace', now() + interval '1 day', now(), :reason"
    " FROM workspaces ORDER BY slug LIMIT 1"
)


def _user(engine):
    with engine.begin() as connection:
        return connection.execute(
            text("INSERT INTO users (email, display_name) VALUES (:email, 'Revoked') RETURNING id"),
            {"email": f"{uuid4().hex}@example.com"},
        ).scalar_one()


def _session(user_id, reason):
    return {"id": uuid4(), "user_id": user_id, "token": uuid4().hex, "reason": reason}


def _credential(user_id, reason):
    digest = uuid4().hex + uuid4().hex
    return {
        "id": uuid4(),
        "user_id": user_id,
        "digest": digest,
        "fingerprint": short_fingerprint(digest.encode()),
        "reason": reason,
    }


def _reasons(engine, table):
    with engine.connect() as connection:
        return set(connection.execute(text(f"SELECT revoked_reason FROM {table}")).scalars())


@pytest.mark.parametrize("reason", UNKNOWN)
def test_the_database_refuses_an_unknown_session_reason(migrated_engine, reason):
    statement = _INSERT_SESSION
    assert _refused(migrated_engine, statement, _session(_user(migrated_engine), reason)) == (
        "23514",
        SESSION_CHECK,
    )


@pytest.mark.parametrize("reason", UNKNOWN)
def test_the_database_refuses_an_unknown_credential_reason(migrated_engine, reason):
    statement = _INSERT_CREDENTIAL
    assert _refused(migrated_engine, statement, _credential(_user(migrated_engine), reason)) == (
        "23514",
        CREDENTIAL_CHECK,
    )


def test_the_database_accepts_every_listed_reason(migrated_engine):
    user_id = _user(migrated_engine)
    with migrated_engine.begin() as connection:
        for reason in SessionRevocationReason:
            connection.execute(text(_INSERT_SESSION), _session(user_id, reason))
        for reason in CredentialRevocationReason:
            connection.execute(text(_INSERT_CREDENTIAL), _credential(user_id, reason))

    assert _reasons(migrated_engine, "user_sessions") >= set(SessionRevocationReason)
    assert _reasons(migrated_engine, "delegated_credentials") >= set(CredentialRevocationReason)


@pytest.mark.parametrize("stamp, reason", [("NULL", "logout"), ("now()", None)])
def test_a_session_revocation_requires_both_a_time_and_a_reason(migrated_engine, stamp, reason):
    user = _user(migrated_engine)
    statement = _INSERT_SESSION.replace("now()", stamp)
    assert _refused(migrated_engine, statement, _session(user, reason)) == (
        "23514",
        "chk_user_sessions_revocation_coherent",
    )
