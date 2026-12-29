"""Tests for curation correction API endpoints."""

from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import CurationAction, Run
from app.schemas.curation import EditValueRequest, PointAddress
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)


@pytest.fixture
def curation_client(api_client, principal_factory):
    actor = principal_factory("scientist", display_name="curator")
    return api_client(principal=actor, authorization=actor, lifespan=False)


def test_edit_value_endpoint_requires_a_numeric_value(curation_client):
    response = curation_client.post(
        "/api/curation/measurements/edit-value",
        json={
            "point": {"data_source_id": str(uuid4()), "column_name": "OD 600", "row_index": 0},
            "measurement_type_id": str(uuid4()),
            "unit": None,
            "reason": "Ambiguous correction",
            "value_text": "one",
        },
        headers=keyed({}),
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "/api/curation/actions/00000000-0000-0000-0000-00000000000c/reverse",
        "/api/curation/metric-mappings/00000000-0000-0000-0000-00000000000d/remap",
    ],
)
def test_remap_and_reverse_require_an_idempotency_key(curation_client, path):
    response = curation_client.post(
        path, json={"reason": "Undo", "measurement_type_code": "glucose"}
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "idempotency_key_required",
        "message": "Send an Idempotency-Key header with this request.",
    }


def test_curation_routes_require_auth(client):
    response = client.post(
        "/api/curation/measurements/mark-suspect",
        json={
            "points": [{"data_source_id": str(uuid4()), "column_name": "OD 600", "row_index": 0}],
            "reason": "Review",
        },
    )

    assert response.status_code == 401


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_edit_value_request_rejects_non_finite_value(bad):
    """A curated value edit writes into the same column ingestion fills (#649)."""
    with pytest.raises(ValidationError, match="finite"):
        EditValueRequest(
            point=PointAddress(data_source_id=uuid4(), column_name="OD 600", row_index=0),
            measurement_type_id=uuid4(),
            unit=None,
            reason="calibration drift",
            value_numeric=bad,
            change_reason="correction",
        )


@pytest.mark.integration
def test_a_curation_write_replays_its_key_and_refuses_a_missing_or_reused_one(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Curation idempotency")
    ingest(client, auth, "curation-idempotency.csv", "Time (h),Glucose (g/L)\n0,13.0\n", run_id)
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    stored = listing.json()["measurements"][0]
    point = {key: stored[key] for key in ("data_source_id", "column_name", "row_index")}
    body = {"points": [point], "reason": "Probe drift", "change_reason": "data_curation"}
    route = "/api/curation/measurements/mark-suspect"
    key = f"curation-{uuid4()}"

    unkeyed = client.post(route, json=body, headers=headers)
    first = client.post(route, json=body, headers=keyed(headers, key))
    replay = client.post(route, json=body, headers=keyed(headers, key))
    reused = client.post(route, json={**body, "reason": "Other"}, headers=keyed(headers, key))

    assert unkeyed.status_code == 422, unkeyed.text
    assert unkeyed.json()["detail"] == {
        "code": "idempotency_key_required",
        "message": "Send an Idempotency-Key header with this request.",
    }
    assert first.status_code == 200, first.text
    assert REPLAYED_HEADER not in first.headers
    assert replay.status_code == 200, replay.text
    assert replay.headers[REPLAYED_HEADER] == "true"
    assert replay.headers[RECEIPT_ID_HEADER] == first.headers[RECEIPT_ID_HEADER]
    assert replay.json() == first.json()
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "idempotency_key_mismatch"
    with SessionLocal() as db:
        actions = db.query(CurationAction).filter(
            CurationAction.audit_target_metadata.contains({"run_ids": [run_id]})
        )
        assert [action.id for action in actions] == [UUID(first.json()["id"])]
        assert db.get_one(Run, UUID(run_id)).data_revision == int(
            first.json()["run_data_revisions"][0]["data_revision"]
        )
