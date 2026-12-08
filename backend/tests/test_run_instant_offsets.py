"""Run event and phase commands require offsets on absolute timestamps."""

from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.kernel.wire import REPLAYED_HEADER
from app.models.domain import RunEvent
from tests.unit_resolution_support import authorize_ingest_api_key, create_run, keyed

pytestmark = [pytest.mark.core, pytest.mark.integration]


@pytest.fixture
def headers(requires_postgres, monkeypatch):
    api_key = "run-instants-core"
    authorize_ingest_api_key(monkeypatch, api_key)
    return {"X-Api-Key": api_key}


@pytest.mark.parametrize(
    "zone_fields", [{}, {"timezone": "America/Los_Angeles"}], ids=["no-zone", "iana-zone"]
)
def test_creating_an_event_requires_a_timestamp_offset(client, headers, zone_fields):
    run_id = create_run("event timestamp")
    path = f"/api/runs/{run_id}/events"

    refused = client.post(
        path,
        json={"event_type": "induction", "event_ts_utc": "2026-03-08T04:00:00", **zone_fields},
        headers=keyed(headers),
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", "event_ts_utc"]
    assert client.get(path, headers=headers).json()["events"] == []


def test_an_event_retry_with_a_sent_default_or_another_offset_replays(client, headers):
    run_id = create_run("retried event")
    path = f"/api/runs/{run_id}/events"
    same_command = keyed(headers)
    sent = {
        "event_type": "induction",
        "event_ts_utc": "2026-03-08T04:00:00-08:00",
        "timezone": "America/Los_Angeles",
    }

    first = client.post(path, json=sent, headers=same_command)
    assert first.status_code == 201, first.text

    for retry in (
        {**sent, "time_source": "manual"},
        {**sent, "event_ts_utc": "2026-03-08T12:00:00Z"},
    ):
        replay = client.post(path, json=retry, headers=same_command)
        assert replay.status_code == 201, replay.text
        assert replay.headers[REPLAYED_HEADER] == "true"
        assert replay.json()["receipt_id"] == first.json()["receipt_id"]

    changed = client.post(path, json={**sent, "event_type": "feed"}, headers=same_command)
    assert changed.status_code == 409, changed.text
    assert changed.json()["detail"]["code"] == "idempotency_key_mismatch"
    (event,) = client.get(path, headers=headers).json()["events"]
    assert event["event_type"] == "induction"
    assert event["event_ts_utc"] == "2026-03-08T12:00:00Z"
    with SessionLocal() as db:
        assert db.get_one(RunEvent, UUID(event["id"])).timezone == "America/Los_Angeles"


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("field", ["start_ts_utc", "end_ts_utc"])
def test_writing_a_phase_requires_timestamp_offsets(client, headers, method, field):
    run_id = create_run("phase timestamp")
    path = f"/api/runs/{run_id}/phases"
    body = {"phase_type": "production", "start_time_hours": 0}
    if method == "PUT":
        created = client.post(path, json=body, headers=keyed(headers))
        assert created.status_code == 201, created.text
        path = f"{path}/{created.json()['result']['id']}"

    refused = client.request(
        method,
        path,
        json={**body, field: "2026-03-08T04:00:00"},
        headers=keyed(headers),
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", field]
