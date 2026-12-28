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

DECISIONS = pytest.mark.parametrize("decision", [APPROVE, DECLINE], ids=["approve", "decline"])


def _assert_busy_then_retryable(admin_client, response, decision, request_id, before):
    assert refusal(response) == BUSY
    assert response.headers["Retry-After"] == "1"
    assert decision_state(request_id) == before
    assert admin_client.post(decision.format(request_id)).status_code == 200


@DECISIONS
@pytest.mark.parametrize(
    "held, audit_strict",
    [
        ("SELECT 1 FROM access_requests WHERE id = :request_id FOR UPDATE", "true"),
        ("LOCK TABLE audit_logs IN SHARE MODE", "true"),
        ("LOCK TABLE audit_logs IN SHARE MODE", "false"),
    ],
    ids=["request_row", "audit_append", "audit_append-not_strict"],
)
def test_decision_waiting_past_the_lock_timeout_is_busy_and_commits_nothing(
    admin_client, guarded_database, mail, monkeypatch, decision, held, audit_strict
):
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")
    if audit_strict == "false":
        monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", audit_strict)
    request_id = commit_access_request()
    before = decision_state(request_id)
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.connect() as blocker:
            blocker.execute(text(held), {"request_id": request_id})
            response = admin_client.post(decision.format(request_id))
            blocker.rollback()
    finally:
        owner.dispose()

    _assert_busy_then_retryable(admin_client, response, decision, request_id, before)
    assert mail.call_count == (1 if decision == APPROVE else 0)


@DECISIONS
def test_decision_budget_expiry_returns_busy_and_rolls_back(admin_client, mail, decision):
    request_id = commit_access_request()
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
