"""Revision session_revocation_20261107_01 pairs a family's revocation time with its reason."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "single_reversal_20261107_01"
REVISION = "session_revocation_20261107_01"
CHECK = "chk_user_sessions_revocation_coherent"

_INSERT_SESSION = (
    "INSERT INTO user_sessions (id, user_id, current_token_id, revoked_at, revoked_reason) "
    "VALUES (:id, :user_id, :token, {revoked_at}, :reason)"
)


def _insert_session(connection, user_id, *, revoked_at: str, reason: str | None):
    session_id = uuid4()
    connection.execute(
        text(_INSERT_SESSION.format(revoked_at=revoked_at)),
        {"id": session_id, "user_id": user_id, "token": uuid4().hex, "reason": reason},
    )
    return session_id


def test_unpaired_families_are_closed_and_the_pairing_holds(guarded_database):
    target = prepared_target(guarded_database, "session_revocation", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            user_id = connection.execute(
                text(
                    "INSERT INTO users (email, display_name) "
                    "VALUES ('pair@example.com', 'Pair') RETURNING id"
                )
            ).scalar_one()
            rows = {
                "live": _insert_session(connection, user_id, revoked_at="NULL", reason=None),
                "revoked": _insert_session(
                    connection, user_id, revoked_at="now()", reason="logout"
                ),
                "reason_only": _insert_session(
                    connection, user_id, revoked_at="NULL", reason="logout"
                ),
                "time_only": _insert_session(connection, user_id, revoked_at="now()", reason=None),
            }

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.connect() as connection:
            stored = {
                row.id: (row.revoked, row.revoked_reason)
                for row in connection.execute(
                    text(
                        "SELECT id, revoked_at IS NOT NULL AS revoked, revoked_reason FROM user_sessions"
                    )
                )
            }
        assert {name: stored[session_id] for name, session_id in rows.items()} == {
            "live": (False, None),
            "revoked": (True, "logout"),
            "reason_only": (True, "logout"),
            "time_only": (True, "unrecorded"),
        }
        for revoked_at, reason in (("NULL", "logout"), ("now()", None)):
            statement = _INSERT_SESSION.format(revoked_at=revoked_at)
            parameters = {"id": uuid4(), "user_id": user_id, "token": uuid4().hex, "reason": reason}
            assert _refused(engine, statement, parameters) == ("23514", CHECK)

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
    finally:
        engine.dispose()
