"""Revocations, terminal curation actions, decided access requests and link generations hold in SQL."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refusal as refusal
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = [pytest.mark.core, pytest.mark.integration]

_SESSION = text(
    "INSERT INTO user_sessions (id, user_id, current_token_id, revoked_at, revoked_reason)"
    " VALUES (:id, :user, 'jti', :revoked_at, :reason) RETURNING id"
)
_ACTION = text(
    "INSERT INTO curation_actions (workspace_id, action_type, status, actor, reversed_action_id)"
    " VALUES (:workspace, :type, :status, 'test', :reversed) RETURNING id"
)
_REQUEST = text(
    "INSERT INTO access_requests (email, display_name, status, decided_at)"
    " VALUES (:email, 'Requester', :status, :decided_at) RETURNING id"
)
REVERSE = (
    "UPDATE curation_actions SET status = 'reversed', reversed_by_action_id = :reverser"
    " WHERE id = :id"
)


def _action(engine, workspace, status="applied", type_="mark_invalid", reversed_=None):
    with engine.begin() as connection:
        return connection.execute(
            _ACTION,
            {"workspace": workspace, "type": type_, "status": status, "reversed": reversed_},
        ).scalar_one()


@pytest.fixture
def stored(migrated_engine):
    """Seed one row in each state the guards distinguish and return their ids."""
    with migrated_engine.begin() as connection:

        def one(statement, **parameters):
            return connection.execute(statement, parameters).scalar_one()

        user = one(
            text(
                "INSERT INTO users (email, display_name) VALUES ('s@example.com', 'S') RETURNING id"
            )
        )
        workspace = one(
            text("INSERT INTO workspaces (slug, name) VALUES ('guards', 'Guards') RETURNING id")
        )
        now = connection.scalar(text("SELECT now()"))
        live, revoked = (
            one(_SESSION, id=uuid4(), user=user, revoked_at=at, reason=reason)
            for at, reason in ((None, None), (now, "logout"))
        )
        requests = {
            status: one(_REQUEST, email=f"{status}@example.com", status=status, decided_at=at)
            for status, at in (("pending", None), ("approved", now), ("declined", now))
        }
    reversed_action = _action(migrated_engine, workspace)
    reverser = _action(
        migrated_engine, workspace, type_="reverse_action", reversed_=reversed_action
    )
    _committed(migrated_engine, (REVERSE, {"id": reversed_action, "reverser": reverser}))
    return SimpleNamespace(
        engine=migrated_engine,
        user=user,
        workspace=workspace,
        live=live,
        revoked=revoked,
        applied=_action(migrated_engine, workspace),
        failed=_action(migrated_engine, workspace, "failed"),
        remap=_action(migrated_engine, workspace, type_="remap_metric"),
        reversed=reversed_action,
        reverser=reverser,
        requests=requests,
    )


def _committed(engine, *statements):
    with engine.begin() as connection:
        for statement, parameters in statements:
            assert connection.execute(text(statement), parameters).rowcount == 1


@pytest.mark.parametrize(
    "change",
    [
        "revoked_at = NULL, revoked_reason = NULL",
        "revoked_reason = 'reuse_detected'",
        "revoked_at = revoked_at + interval '1 second'",
    ],
)
def test_a_revoked_session_keeps_its_revocation(stored, change):
    statement = f"UPDATE user_sessions SET {change} WHERE id = :id"
    assert refusal(stored.engine, statement, {"id": stored.revoked}) == (
        "23514",
        f"user session {stored.revoked} is revoked",
    )
    _committed(
        stored.engine,
        (
            "UPDATE user_sessions SET revoked_at = now(), revoked_reason = 'logout' WHERE id = :id",
            {"id": stored.live},
        ),
        (
            "UPDATE user_sessions SET created_at = created_at - interval '1 day' WHERE id = :id",
            {"id": stored.revoked},
        ),
    )


@pytest.mark.parametrize("column", ["link_generation", "reset_generation"])
def test_an_account_link_generation_never_moves_back(stored, column):
    _committed(
        stored.engine,
        (f"UPDATE users SET {column} = {column} + 2 WHERE id = :id", {"id": stored.user}),
    )
    assert refusal(
        stored.engine,
        f"UPDATE users SET {column} = {column} - 1 WHERE id = :id",
        {"id": stored.user},
    ) == ("23514", f"user {stored.user} link generations cannot move back")


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("reversed", "applied"),
        ("reversed", "failed"),
        ("failed", "applied"),
        ("failed", "reversed"),
        ("applied", "failed"),
        ("applied", "superseded"),
        ("failed", "superseded"),
    ],
)
def test_a_curation_action_leaves_applied_only_for_reversed(stored, source, target):
    action = getattr(stored, source)
    reverser = "reversed_by_action_id" if target == "reversed" else "NULL"
    statement = (
        f"UPDATE curation_actions SET status = '{target}', reversed_by_action_id = {reverser}"
        " WHERE id = :id"
    )
    assert refusal(stored.engine, statement, {"id": action}) == (
        "23514",
        f"curation action {action} cannot move from {source} to {target}",
    )


def test_a_reversed_action_keeps_its_reverser(stored):
    other = _action(stored.engine, stored.workspace, "failed", "reverse_action", stored.reversed)
    for reverser in (None, other):
        assert refusal(
            stored.engine,
            "UPDATE curation_actions SET reversed_by_action_id = :reverser WHERE id = :id",
            {"id": stored.reversed, "reverser": reverser},
        ) == ("23514", f"curation action {stored.reversed} keeps its reverser")
    assert refusal(
        stored.engine, "DELETE FROM curation_actions WHERE id = :id", {"id": stored.reverser}
    ) == ("23514", f"curation action {stored.reversed} keeps its reverser")


def test_the_writers_reversals_and_the_demo_reset_still_commit(stored):
    reversers = {
        action: _action(stored.engine, stored.workspace, type_="reverse_action", reversed_=action)
        for action in (stored.applied, stored.remap)
    }
    _committed(
        stored.engine, (REVERSE, {"id": stored.applied, "reverser": reversers[stored.applied]})
    )
    _committed(
        stored.engine,
        ("UPDATE curation_actions SET status = 'reversed' WHERE id = :id", {"id": stored.remap}),
        (
            "UPDATE curation_actions SET reversed_by_action_id = :reverser WHERE id = :id",
            {"id": stored.remap, "reverser": reversers[stored.remap]},
        ),
    )
    with stored.engine.begin() as connection:
        assert connection.execute(text("DELETE FROM curation_actions")).rowcount == 7


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("approved", "pending"),
        ("approved", "declined"),
        ("declined", "pending"),
        ("declined", "approved"),
        ("approved", "withdrawn"),
        ("pending", "withdrawn"),
    ],
)
def test_an_access_request_leaves_pending_only_for_a_decision(stored, source, target):
    request = stored.requests[source]
    assert refusal(
        stored.engine,
        "UPDATE access_requests SET status = :target WHERE id = :id",
        {"id": request, "target": target},
    ) == ("23514", f"access request {request} cannot move from {source} to {target}")


def test_a_pending_request_is_declined(stored):
    _committed(
        stored.engine,
        (
            "UPDATE access_requests SET status = 'declined', decided_at = now() WHERE id = :id",
            {"id": stored.requests["pending"]},
        ),
    )


def test_a_pending_request_is_decided_and_its_approval_completed(stored):
    pending = stored.requests["pending"]
    _committed(
        stored.engine,
        (
            "UPDATE access_requests SET status = 'approved', decided_at = now() WHERE id = :id",
            {"id": pending},
        ),
        (
            "UPDATE access_requests SET invite_expires_at = now(), user_id = :user WHERE id = :id",
            {"id": pending, "user": stored.user},
        ),
        ("DELETE FROM users WHERE id = :user", {"user": stored.user}),
    )
    with stored.engine.connect() as connection:
        assert connection.execute(
            text("SELECT status, user_id FROM access_requests WHERE id = :id"), {"id": pending}
        ).one() == ("approved", None)


def test_only_one_pending_access_request_per_normalized_email(stored):
    def request(email, status="pending"):
        return {"email": email, "status": status, "decided_at": None}

    _committed(stored.engine, (_REQUEST.text, request("Ada@Example.com")))
    with stored.engine.begin() as connection:
        connection.execute(
            _REQUEST,
            {
                **request("ada@example.com", "approved"),
                "decided_at": connection.scalar(text("SELECT now()")),
            },
        )
    assert refusal(stored.engine, _REQUEST.text, request(" ada@example.com "))[0] == "23505"


def test_new_accounts_start_at_generation_zero(stored):
    with stored.engine.connect() as connection:
        assert connection.execute(
            text("SELECT link_generation, reset_generation FROM users WHERE id = :id"),
            {"id": stored.user},
        ).one() == (0, 0)
