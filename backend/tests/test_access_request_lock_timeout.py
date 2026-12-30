"""An access-request decision is bounded by the command budget and commits nothing when busy."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, text

from app.db.database import SessionLocal
from app.services.users import lock_identity_writes
from tests.factories.access_requests import (
    APPROVE,
    DECLINE,
    commit_access_request,
    decision_state,
)
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.platform_route_support import (
    BUSY,
    budget_spent_at_commit,
    refusal,
    wait_for_a_lock_waiter,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]


def _assert_busy_then_retryable(admin_client, response, decision, request_id, before):
    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert decision_state(request_id) == before
    assert admin_client.post(decision.format(request_id)).status_code == 200


def test_decision_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    admin_client, guarded_database, mail, monkeypatch
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    row = "SELECT 1 FROM access_requests WHERE id = :request_id FOR UPDATE"
    audit = "LOCK TABLE audit_logs IN SHARE MODE"
    owner = create_engine(guarded_database.migration_database_url)
    try:
        for index, (decision, held, audit_strict) in enumerate(
            (decision, *wait)
            for decision in (APPROVE, DECLINE)
            for wait in ((row, "true"), (audit, "true"), (audit, "false"))
        ):
            monkeypatch.setenv("ENV", "production" if audit_strict == "true" else "development")
            monkeypatch.setenv("AUDIT_STRICT", audit_strict)
            request_id = commit_access_request(email=f"applicant-{index}@example.com")
            before = decision_state(request_id)
            mail.reset_mock()
            with owner.connect() as blocker:
                blocker.execute(text(held), {"request_id": request_id} if held == row else {})
                response = admin_client.post(decision.format(request_id))
                blocker.rollback()

            _assert_busy_then_retryable(admin_client, response, decision, request_id, before)
            assert mail.call_count == (1 if decision == APPROVE else 0)
    finally:
        owner.dispose()


def test_decision_budget_expiry_returns_busy_and_rolls_back(admin_client, mail):
    for decision, email in ((APPROVE, "ada@example.com"), (DECLINE, "grace@example.com")):
        request_id = commit_access_request(email=email)
        before = decision_state(request_id)

        with budget_spent_at_commit():
            response = admin_client.post(decision.format(request_id))

        _assert_busy_then_retryable(admin_client, response, decision, request_id, before)


def test_approval_waits_behind_a_held_identity_lock(admin_client, mail):
    request_id = commit_access_request()
    before = decision_state(request_id)

    with SessionLocal() as holder, ThreadPoolExecutor(max_workers=1) as pool:
        lock_identity_writes(holder)
        pending = pool.submit(admin_client.post, APPROVE.format(request_id))
        wait_for_a_lock_waiter()
        assert decision_state(request_id) == before
        holder.rollback()
        response = pending.result(timeout=10)

    assert response.status_code == 200, response.text
    assert decision_state(request_id).request[0] == "approved"
    mail.assert_called_once()
