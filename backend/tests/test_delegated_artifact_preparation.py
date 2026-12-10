"""Artifact preparation requests made with delegated credentials."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Job
from tests.delegated_fixtures import (
    DRAFT_SCOPES,
    HUMAN,
    _artifact_body,
    _bearer,
    _mint,
    _timeseries_spec,
)
from tests.delegated_fixtures import delegated as delegated

pytestmark = pytest.mark.integration


def test_a_draft_command_is_refused_to_a_credential_without_the_draft_scope(delegated):
    client, _ = delegated
    secret, _ = _mint(client, scopes=["artifacts:read"], role_ceiling="scientist")

    read = client.get("/api/artifacts", headers=_bearer(secret))
    drafted = client.post(
        "/api/artifacts",
        headers={**_bearer(secret), "Idempotency-Key": str(uuid4())},
        json=_artifact_body(),
    )

    assert read.status_code == 200
    assert drafted.status_code == 403
    assert drafted.json()["detail"] == {"code": "delegated_scope_denied"}


@pytest.mark.core
def test_the_same_series_prepares_inline_for_a_delegate_and_queues_for_a_session(
    delegated, monkeypatch
):
    client, engine = delegated
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    secret, _ = _mint(client, scopes=DRAFT_SCOPES, role_ceiling="scientist")
    body = {"spec": _timeseries_spec()}

    inline = client.post(
        "/api/artifacts",
        headers={**_bearer(secret), "Idempotency-Key": str(uuid4())},
        json=body,
    )
    assert inline.status_code == 201, inline.text
    assert inline.json()["result"]["kind"] == "artifact"
    artifact_id = inline.json()["result"]["id"]
    detail = client.get(f"/api/artifacts/{artifact_id}", headers=HUMAN).json()
    assert detail["head_materialization"]["payload"]["kind"] == "timeseries:v1"
    with Session(engine) as db:
        assert db.query(Job).filter_by(kind="artifact_materialization").count() == 0

    background = client.post(
        "/api/artifacts", headers={**HUMAN, "Idempotency-Key": str(uuid4())}, json=body
    )
    assert background.status_code == 202, background.text
    result = background.json()["result"]
    assert result["kind"] == "artifact_request"
    with Session(engine) as db:
        job = db.get_one(Job, UUID(result["id"]))
        assert (job.kind, job.state) == ("artifact_materialization", "queued")
    request = client.get(
        f"/api/artifact-materialization-requests/{result['id']}", headers=HUMAN
    ).json()
    pending = client.get(f"/api/artifacts/{request['artifact_id']}", headers=HUMAN).json()
    assert pending["head_version"]["spec"]["title"] == "Titre over time"
    assert pending["head_materialization"] is None
