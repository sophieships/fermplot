"""Revoking an API token through its route, on PostgreSQL."""

from __future__ import annotations

import threading
from time import monotonic
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.api.endpoints import runs as runs_endpoint
from app.core.delegated_credentials import (
    LOCK_TIMEOUT_MS,
    InvalidDelegatedCredential,
    load_live_credential,
)
from app.core.digests import sha256_hex
from app.main import app
from app.models.domain import AuditLog, CommandReceipt
from tests.database_synchronization import wait_for_blocked_session
from tests.delegated_fixtures import (
    ADMIN,
    HUMAN,
    SANDBOX,
    SCIENTIST,
    _bearer,
    _mint,
    _revocations,
    _sign_in,
    _stored,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)

pytestmark = pytest.mark.integration


def _revoke(client, token_id, **headers):
    return client.post(f"/api/api-tokens/{token_id}/revoke", headers={**HUMAN, **headers})


def _receipts(engine) -> list[CommandReceipt]:
    with Session(engine) as db:
        return list(
            db.scalars(
                select(CommandReceipt).where(
                    CommandReceipt.operation == "delegated_credential.revoke"
                )
            )
        )


def _unrevoked(client, engine, secret, token_id) -> None:
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200
    assert _stored(engine, token_id).revoked_at is None
    assert _revocations(engine, token_id) == []
    assert _receipts(engine) == []


def test_revocation_revokes_once_and_writes_one_audit_row(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]

    first = _revoke(client, token_id)
    credential = _stored(engine, token_id)
    audited = _revocations(engine, token_id)
    second = _revoke(client, token_id)
    receipts = _receipts(engine)

    assert first.status_code == 200, first.text
    assert "Command-Replayed" not in first.headers
    assert first.json()["status"] == "revoked"
    assert first.json()["revoked_at"] is not None
    assert first.headers["Cache-Control"] == "private, no-store"
    assert credential.revoked_reason == "revoked_by_holder"
    assert len(audited) == 1
    assert audited[0].before_json["status"] == "active"
    assert audited[0].after_json["status"] == "revoked"
    recorded = f"{audited[0].before_json} {audited[0].after_json}"
    assert secret not in recorded
    assert secret[3:] not in recorded
    assert sha256_hex(secret.encode()) not in recorded
    assert second.status_code == 200, second.text
    assert second.json() == first.json()
    assert second.headers["Command-Replayed"] == "true"
    assert second.headers["Cache-Control"] == "private, no-store"
    assert len(_revocations(engine, token_id)) == 1
    assert [
        (str(row.id), row.idempotency_key, row.status_code, str(row.result_id)) for row in receipts
    ] == [(first.headers["Command-Receipt-ID"], token_id, 200, token_id)]
    assert second.headers["Command-Receipt-ID"] == first.headers["Command-Receipt-ID"]


def test_revocation_is_idempotent_and_immediately_denies_the_credential(delegated):
    client, _ = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200

    first = _revoke(client, token_id)
    second = _revoke(client, token_id)
    after = client.get("/api/runs", headers=_bearer(secret))

    assert first.status_code == 200
    assert first.json()["status"] == "revoked"
    assert second.status_code == 200
    assert second.json()["revoked_at"] == first.json()["revoked_at"]
    assert after.status_code == 401
    assert after.json()["detail"] == {"code": "invalid_token"}


def test_a_hidden_or_unknown_credential_is_not_found_and_unwritten(delegated):
    client, engine = delegated
    _, payload = _mint(client)
    foreign_id = payload["credential"]["id"]
    _sign_in(client, ADMIN)

    refusals = [_revoke(client, token_id) for token_id in (foreign_id, uuid4())]

    for refused in refusals:
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"] == {"code": "not_found"}
    assert _stored(engine, foreign_id).revoked_at is None
    with Session(engine) as db:
        audited = db.scalar(
            select(AuditLog.id).where(
                AuditLog.target_type == "delegated_credential", AuditLog.action == "update"
            )
        )
    assert audited is None
    assert _receipts(engine) == []


def test_a_malformed_token_id_is_refused_privately(delegated):
    client, _ = delegated

    refused = _revoke(client, "not-a-uuid")

    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "code": "invalid_credential_request",
        "message": "Check the request fields and try again.",
    }
    assert refused.headers["Cache-Control"] == "private, no-store"


def test_a_persona_without_a_session_may_not_revoke(delegated, monkeypatch):
    client, engine = delegated
    _, payload = _mint(client)
    token_id = payload["credential"]["id"]
    monkeypatch.setenv("AUTH_MODE", "disabled")

    refused = client.post(
        f"/api/api-tokens/{token_id}/revoke",
        headers={"X-Dev-Persona": "developer", "X-Workspace-ID": SANDBOX},
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "human_session_required"}
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert _stored(engine, token_id).revoked_at is None


def test_a_revocation_behind_a_held_credential_row_gives_up(delegated, monkeypatch):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "300")

    with Session(engine) as reader:
        assert str(load_live_credential(reader, secret).id) == token_id
        started = monotonic()
        refused = _revoke(client, token_id)
        elapsed = monotonic() - started
        reader.rollback()

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "command_busy"}
    assert refused.headers["Retry-After"] == "1"
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert 0.3 <= elapsed < LOCK_TIMEOUT_MS / 1000
    _unrevoked(client, engine, secret, token_id)


def test_revocation_projection_failure_rolls_back(delegated, monkeypatch):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    revoker = TestClient(app, raise_server_exceptions=False)
    _sign_in(revoker, SCIENTIST)

    def failing_summary(*_):
        raise RuntimeError("projection failed")

    with monkeypatch.context() as projection:
        projection.setattr("app.api.endpoints.api_tokens.summarize", failing_summary)
        failed = _revoke(revoker, token_id)

    assert failed.status_code == 500
    _unrevoked(client, engine, secret, token_id)
    assert _revoke(client, token_id).status_code == 200


@pytest.mark.parametrize(
    ("lock_ms", "budget_ms"), [("150", "1000"), ("5000", "400")], ids=["lock", "budget"]
)
def test_revocation_audit_contention_rolls_back_and_is_retryable(
    delegated, guarded_database, monkeypatch, lock_ms, budget_ms
):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with monkeypatch.context() as budget, owner.connect() as blocker:
            budget.setenv("COMMAND_LOCK_TIMEOUT_MS", lock_ms)
            budget.setenv("COMMAND_STATEMENT_TIMEOUT_MS", budget_ms)
            blocker.execute(text("LOCK TABLE audit_logs IN SHARE MODE"))
            busy = _revoke(client, token_id)
            blocker.rollback()
    finally:
        owner.dispose()

    assert busy.status_code == 409, busy.text
    assert busy.json()["detail"] == {"code": "command_busy"}
    assert busy.headers["Retry-After"] == "1"
    _unrevoked(client, engine, secret, token_id)
    retry = _revoke(client, token_id)
    assert retry.status_code == 200, retry.text
    assert len(_revocations(engine, token_id)) == 1
    assert len(_receipts(engine)) == 1


def test_revocation_waits_for_a_read_already_holding_the_credential(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    revoker = TestClient(app)
    _sign_in(revoker, SCIENTIST)
    answers = []
    revoked = threading.Event()

    def revoke() -> None:
        answers.append(_revoke(revoker, token_id))
        revoked.set()

    with Session(engine) as reader:
        assert str(load_live_credential(reader, secret).id) == token_id
        thread = threading.Thread(target=revoke)
        thread.start()
        wait_for_blocked_session(reader)
        blocked_while_read_holds_it = revoked.is_set()
        with Session(engine) as concurrent:
            still_live = load_live_credential(concurrent, secret).revoked_at
        reader.rollback()
    thread.join(timeout=10)

    assert blocked_while_read_holds_it is False
    assert still_live is None
    assert revoked.is_set()
    assert answers[0].status_code == 200, answers[0].text
    assert answers[0].json()["status"] == "revoked"
    with Session(engine) as db, pytest.raises(InvalidDelegatedCredential):
        load_live_credential(db, secret)
    after = client.get("/api/runs", headers=_bearer(secret))
    assert after.status_code == 401
    assert after.json()["detail"] == {"code": "invalid_token"}


def test_a_read_whose_credential_is_revoked_while_it_runs_withholds_its_body(
    delegated, monkeypatch
):
    client, _ = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    revoker = TestClient(app)
    _sign_in(revoker, SCIENTIST)
    summaries = runs_endpoint.run_summary_query
    answers = []

    def revoked_mid_read(db):
        answers.append(_revoke(revoker, token_id))
        return summaries(db)

    monkeypatch.setattr(runs_endpoint, "run_summary_query", revoked_mid_read)
    read = client.get("/api/runs", headers=_bearer(secret))

    assert [answer.status_code for answer in answers] == [200]
    assert read.status_code == 401
    assert read.json() == {"detail": {"code": "invalid_token"}}
    assert read.headers["Cache-Control"] == "private, no-store"
