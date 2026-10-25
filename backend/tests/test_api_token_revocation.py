"""Revoking an API token through its route, on PostgreSQL."""

from __future__ import annotations

import threading
from time import monotonic
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.delegated_credentials import (
    LOCK_TIMEOUT_MS,
    InvalidDelegatedCredential,
    load_live_credential,
)
from app.core.digests import sha256_hex
from app.main import app
from app.models.domain import AuditLog, DelegatedCredential
from tests.database_synchronization import wait_for_blocked_session
from tests.delegated_fixtures import (
    ADMIN,
    HUMAN,
    SANDBOX,
    SCIENTIST,
    _bearer,
    _mint,
    _sign_in,
    delegated as delegated,
)

pytestmark = pytest.mark.integration


def _revoke(client, token_id, **headers):
    return client.post(f"/api/api-tokens/{token_id}/revoke", headers={**HUMAN, **headers})


def _revocations(engine, token_id) -> list[AuditLog]:
    with Session(engine) as db:
        return list(
            db.scalars(
                select(AuditLog).where(
                    AuditLog.target_type == "delegated_credential",
                    AuditLog.action == "update",
                    AuditLog.target_id == str(token_id),
                )
            )
        )


def _stored(engine, token_id) -> DelegatedCredential:
    with Session(engine) as db:
        return db.get(DelegatedCredential, UUID(str(token_id)))


def test_revocation_revokes_once_and_writes_one_audit_row(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]

    first = _revoke(client, token_id)
    credential = _stored(engine, token_id)
    audited = _revocations(engine, token_id)
    second = _revoke(client, token_id)

    assert first.status_code == 200, first.text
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
    assert second.json()["revoked_at"] == first.json()["revoked_at"]
    assert len(_revocations(engine, token_id)) == 1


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


def test_a_malformed_token_id_is_refused_privately(delegated):
    client, _ = delegated

    refused = _revoke(client, "not-a-uuid")

    assert refused.status_code == 422
    assert refused.json()["detail"] == {"code": "invalid_credential_request"}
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


def test_a_revocation_behind_a_held_credential_row_gives_up(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    ceiling = LOCK_TIMEOUT_MS / 1000

    with Session(engine) as reader:
        assert str(load_live_credential(reader, secret).id) == token_id
        started = monotonic()
        refused = _revoke(client, token_id)
        elapsed = monotonic() - started
        reader.rollback()

    assert refused.status_code == 503, refused.text
    assert refused.json()["detail"] == {"code": "delegated_authority_busy"}
    assert refused.headers["Retry-After"] == "1"
    assert refused.headers["Cache-Control"] == "private, no-store"
    assert ceiling <= elapsed < ceiling * 2
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200
    assert _revocations(engine, token_id) == []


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
