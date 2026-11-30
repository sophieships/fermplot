"""Session time is decided on the database clock, and a family keeps its first revocation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.core.auth import ROTATION_GRACE, session_is_live
from app.core.tokens import TokenType, decode_token, refresh_ttl, session_ttl
from app.db.database import SessionLocal
from app.models.domain import SessionRevocationReason
from app.services.sessions import (
    purge_dead_sessions,
    revoke_all_sessions_for_user,
    revoke_session,
)
from tests.database_synchronization import wait_for_blocked_session
from tests.factories.credentials import (
    INVALID_REFRESH,
    account,
    assert_session_cookies,
    coded,
    families,
    refresh_with,
    sign_in,
)
from tests.factories.credentials import (
    credential_client as credential_client,
)
from tests.factories.credentials import (
    demo_account as demo_account,
)
from tests.factories.users import commit_session, session_reasons
from tests.factories.users import login_mode as login_mode

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _revoke_all(user_id, reason: str) -> int:
    with SessionLocal() as db:
        revoked = revoke_all_sessions_for_user(db, user_id, reason=reason)
        db.commit()
        return revoked


def _set_on_database_clock(db, family_id, column: str, ago: timedelta) -> None:
    db.execute(
        text(f"UPDATE user_sessions SET {column} = statement_timestamp() - :ago WHERE id = :id"),
        {"ago": ago, "id": family_id},
    )


def test_a_deactivation_after_a_sign_out_keeps_the_sign_out_reason(requires_postgres):
    user_id = account()
    signed_out = commit_session(user_id, revoked_reason=SessionRevocationReason.LOGOUT)
    live = commit_session(user_id)

    assert _revoke_all(user_id, SessionRevocationReason.DEACTIVATED) == 1

    assert session_reasons(user_id) == {
        signed_out: SessionRevocationReason.LOGOUT,
        live: SessionRevocationReason.DEACTIVATED,
    }


def test_a_deactivation_racing_a_sign_out_keeps_the_sign_out_reason(requires_postgres):
    user_id = account()
    family_id = commit_session(user_id)

    with SessionLocal() as signing_out, ThreadPoolExecutor(max_workers=1) as pool:
        assert revoke_session(
            signing_out, family_id, user_id=user_id, reason=SessionRevocationReason.LOGOUT
        )
        deactivating = pool.submit(_revoke_all, user_id, SessionRevocationReason.DEACTIVATED)
        wait_for_blocked_session(signing_out)
        signing_out.commit()
        assert deactivating.result(timeout=15) == 0

    assert session_reasons(user_id) == {family_id: SessionRevocationReason.LOGOUT}


@pytest.mark.parametrize(
    ("column", "bound"),
    [("created_at", session_ttl), ("last_rotated_at", lambda: refresh_ttl() + ROTATION_GRACE)],
)
def test_a_family_that_lapses_while_a_transaction_runs_is_not_live_after(
    requires_postgres, column, bound
):
    user_id = account()
    family_id = commit_session(user_id)

    with SessionLocal() as db:
        _set_on_database_clock(db, family_id, column, bound() - timedelta(seconds=1))
        db.execute(text("SELECT pg_sleep(1.2)"))

        assert not session_is_live(db, family_id, user_id, share_lock=True)


def _rotated_once(client, user_id):
    first = assert_session_cookies(sign_in(client))
    current = assert_session_cookies(refresh_with(client, first))
    [family] = families(user_id)
    return first, current, family.id


def test_a_replay_inside_the_grace_on_the_database_clock_answers_the_current_token(
    credential_client,
):
    user_id = account()
    first, current, family_id = _rotated_once(credential_client, user_id)
    with SessionLocal() as db:
        _set_on_database_clock(
            db, family_id, "last_rotated_at", ROTATION_GRACE - timedelta(seconds=5)
        )
        db.commit()

    answered = decode_token(
        assert_session_cookies(refresh_with(credential_client, first)), TokenType.REFRESH
    )

    assert answered.token_id == decode_token(current, TokenType.REFRESH).token_id
    assert session_reasons(user_id) == {family_id: None}


@pytest.mark.parametrize(
    ("age", "refreshes"), [(timedelta(hours=-1), True), (timedelta(minutes=1), False)]
)
def test_the_demo_cap_counts_from_the_database_clock(
    credential_client, demo_account, monkeypatch, age, refreshes
):
    monkeypatch.setenv("DEMO_SESSION_HOURS", "24")
    token = assert_session_cookies(credential_client.post("/api/auth/demo"))
    [family] = families(demo_account)
    with SessionLocal() as db:
        _set_on_database_clock(db, family.id, "created_at", timedelta(hours=24) + age)
        db.commit()

    response = refresh_with(credential_client, token)

    if refreshes:
        assert response.status_code == 200, response.text
    else:
        assert coded(response) == INVALID_REFRESH
        assert session_reasons(demo_account) == {family.id: "lifetime_exceeded"}


def test_the_purge_drops_a_demo_family_past_its_cap_on_the_database_clock(
    credential_client, demo_account, monkeypatch
):
    monkeypatch.setenv("DEMO_SESSION_HOURS", "24")
    assert_session_cookies(credential_client.post("/api/auth/demo"))
    [family] = families(demo_account)
    with SessionLocal() as db:
        _set_on_database_clock(db, family.id, "created_at", timedelta(hours=25))
        db.commit()

    with SessionLocal() as db:
        assert purge_dead_sessions(db) == 1
        db.commit()

    assert families(demo_account) == []
