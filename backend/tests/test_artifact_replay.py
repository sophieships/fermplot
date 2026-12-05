"""Replay of committed artifact commands: the stored receipt, with nothing prepared again."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.domain import Artifact, ArtifactMaterialization
from app.services import artifacts as artifact_service
from tests.artifact_fixtures import _create, _created_artifact, _detail, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study

pytestmark = pytest.mark.integration


def test_semantic_dedup_and_transport_replay_are_separate(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]

    key = str(uuid4())
    first = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": key, "If-Match": series_study.etag(artifact_id)},
        json={"preparation": "inline"},
    )
    assert first.status_code == 200, first.text
    etag_after = series_study.etag(artifact_id)
    replay = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": key, "If-Match": first.request.headers["If-Match"]},
        json={"preparation": "inline"},
    )
    assert replay.status_code == 200
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == first.json()

    again = series_study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag_after},
        json={"preparation": "inline"},
    )
    assert again.status_code == 200, again.text
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    with Session(series_study.engine) as db:
        assert db.query(ArtifactMaterialization).filter_by(artifact_id=artifact_id).count() == 1


def test_a_committed_key_is_replayed_when_its_spec_no_longer_prepares(series_study, monkeypatch):
    spec = _timeseries_spec(series_study)
    create_key, refresh_key = str(uuid4()), str(uuid4())
    created = _create(series_study, spec, key=create_key)
    assert created.status_code == 201, created.text
    refresh = {
        "url": f"/api/artifacts/{created.json()['result']['id']}/refresh",
        "headers": {
            "Idempotency-Key": refresh_key,
            "If-Match": series_study.etag(created.json()["result"]["id"]),
        },
        "json": {"preparation": "inline"},
    }
    refreshed = series_study.client.post(**refresh)
    assert refreshed.status_code == 200, refreshed.text

    def too_large(actor, spec, *, expected_capture=None):
        raise HTTPException(413, detail={"code": "artifact_payload_too_large"})

    monkeypatch.setattr(artifact_service, "prepare", too_large)
    create_replay = _create(series_study, spec, key=create_key)
    refresh_replay = series_study.client.post(**refresh)
    fresh = _create(series_study, spec)

    assert (create_replay.status_code, create_replay.json()) == (201, created.json())
    assert (refresh_replay.status_code, refresh_replay.json()) == (200, refreshed.json())
    assert create_replay.headers["Command-Replayed"] == "true"
    assert refresh_replay.headers["Command-Replayed"] == "true"
    assert fresh.status_code == 413, fresh.text
    with Session(series_study.engine) as db:
        assert db.query(Artifact).count() == 1
