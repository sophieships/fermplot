"""Listing delegated credentials: bounded, live first, and only the caller's own."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.digests import short_fingerprint
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import DelegatedCredential
from tests.delegated_fixtures import (
    ADMIN,
    HUMAN,
    SCIENTIST,
    _bearer,
    _mint,
    _sign_in,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("history_status", ["revoked", "expired"])
def test_the_credential_listing_is_bounded_and_keeps_every_live_credential(
    delegated, history_status
):
    client, engine = delegated
    live_secret, live = _mint(client)
    with Session(engine) as db:
        issued = datetime.now(UTC) - timedelta(days=30)
        db.add_all(
            DelegatedCredential(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                user_id=DEVELOPER_USER_ID,
                name=f"retired {index}",
                secret_hash=f"{index:064x}",
                fingerprint=short_fingerprint(f"{index:064x}".encode()),
                role_ceiling="viewer",
                resource_mode="workspace",
                issued_at=issued,
                expires_at=issued + timedelta(days=1),
                revoked_at=issued + timedelta(hours=1) if history_status == "revoked" else None,
                revoked_reason="revoked_by_holder" if history_status == "revoked" else None,
            )
            for index in range(120)
        )
        db.commit()

    listed = client.get("/api/api-tokens", headers=HUMAN)

    credentials = listed.json()["credentials"]
    assert len(credentials) == 100
    assert credentials[0]["id"] == live["credential"]["id"]
    assert credentials[0]["status"] == "active"
    assert {row["status"] for row in credentials[1:]} == {history_status}
    assert client.get("/api/runs", headers=_bearer(live_secret)).status_code == 200


def test_a_listing_shows_only_the_callers_own_credentials(delegated):
    client, _ = delegated
    _, mine = _mint(client)
    _sign_in(client, ADMIN)
    client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "another holder",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )
    _sign_in(client, SCIENTIST)

    listed = client.get("/api/api-tokens", headers=HUMAN)

    assert [row["id"] for row in listed.json()["credentials"]] == [mine["credential"]["id"]]
    assert listed.headers["Cache-Control"] == "private, no-store"
