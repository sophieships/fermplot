"""API coverage for saving an event-aligned Compare view."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import RunEvent
from tests.artifact_fixtures import (
    ORIGIN,
    _create,
    _created_artifact,
    _detail,
    _timeseries_spec,
    claim_materialization,
    materialize,
)
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.response_fixtures import _activate_plan

pytestmark = pytest.mark.integration


def _capture_spec(study, *, occurrence="first"):
    compare = study.client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": list(map(str, study.run_ids)),
            "event_anchor_kind": "temperature_shift",
            "occurrence": occurrence,
        },
    )
    assert compare.status_code == 200, compare.text
    displayed = compare.json()
    spec = _timeseries_spec(study, event_anchor_kind="temperature_shift", occurrence=occurrence)
    spec["compare_capture"] = {
        key: displayed[key] for key in ("input_revisions", "catalog_fingerprint", "event_alignment")
    }
    return spec


def _record_shift(study, run_id, hour):
    response = study.client.post(
        f"/api/runs/{run_id}/events",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "event_type": "temperature_shift",
            "event_ts_utc": (ORIGIN + timedelta(hours=hour)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def test_stale_compare_create_requested_async_refuses_without_leaving_an_artifact(series_study):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    spec = _capture_spec(study)
    _record_shift(study, study.run_ids[1], 2)

    stale = study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": spec, "preparation": "async"},
    )

    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "compare_capture_inputs_changed"
    assert study.client.get("/api/artifacts").json()["items"] == []
    assert study.client.get("/api/artifact-materialization-requests").json()["items"] == []

    saved = study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": _capture_spec(study), "preparation": "async"},
    )
    assert saved.status_code == 201, saved.text
    detail = _detail(study, saved.json()["result"]["id"])
    assert detail["head_materialization"]["payload"]["series"][1]["times"] == [-2.0, -1.0, 0.0]


def test_compare_capture_uses_the_active_plan_pin(series_study):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    old_spec = _capture_spec(study)

    _activate_plan(study.engine, study.catalogue, absent_unit="adopt_canonical")

    stale = _create(study, old_spec)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "compare_capture_inputs_changed"
    spec = _capture_spec(study)
    typed = study.client.post("/api/scientific-queries", json=spec["query"])
    assert typed.status_code == 200, typed.text
    assert typed.json()["catalog_fingerprint"] == spec["compare_capture"]["catalog_fingerprint"]
    artifact_id = _created_artifact(study, spec)
    payload = _detail(study, artifact_id)["head_materialization"]["payload"]
    assert payload["compare_capture"] == spec["compare_capture"]
    assert (
        payload["catalog_fingerprint"] == payload["series"][0]["descriptor"]["catalog_fingerprint"]
    )


@pytest.mark.parametrize("preparation", ["inline", "async"])
@pytest.mark.parametrize("operation", ["refresh", "versions"])
def test_compare_evidence_recaptures_current_anchors(series_study, operation, preparation):
    study = series_study
    first = _record_shift(study, study.run_ids[0], 1)
    spec = _capture_spec(study)
    artifact_id = _created_artifact(study, spec)
    before = _detail(study, artifact_id)
    old_capture = before["head_materialization"]["payload"]["compare_capture"]
    latest = _record_shift(study, study.run_ids[1], 2)

    reply = study.client.post(
        f"/api/artifacts/{artifact_id}/{operation}",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"preparation": preparation, **({"spec": spec} if operation == "versions" else {})},
    )
    assert reply.status_code == (202 if preparation == "async" else 200), reply.text
    if preparation == "async":
        claim = claim_materialization(study.engine)
        assert materialize(claim, study.engine) is None

    detail = _detail(study, artifact_id)
    head = detail["head_materialization"]
    assert detail["artifact"]["version_count"] == (2 if operation == "versions" else 1)
    assert head["id"] != before["head_materialization"]["id"]
    capture = head["payload"]["compare_capture"]
    assert [item["event_id"] for item in capture["event_alignment"]["anchors"]] == [first, latest]
    assert capture["event_alignment"]["anchors"][1]["event_ts_utc"] == "2026-01-01T02:00:00Z"
    assert (
        capture["input_revisions"][1]["data_revision"]
        != old_capture["input_revisions"][1]["data_revision"]
    )
    assert head["input_manifest"]["selection"]["compare_capture"] == capture
    original = study.client.get(
        f"/api/artifact-materializations/{before['head_materialization']['id']}"
    )
    assert (
        original.json()["payload"]["compare_capture"]["event_alignment"]["anchors"][1]["status"]
        == "missing"
    )


def test_compare_capture_freezes_each_anchor_and_refuses_changed_inputs(artifact_study):
    study = artifact_study
    anchored, untimed = study.run_ids
    first_id, untimed_id = uuid4(), uuid4()
    with Session(study.engine) as db:
        db.add_all(
            [
                RunEvent(
                    id=first_id,
                    run_id=anchored,
                    event_type="temperature_shift",
                    event_ts_utc=ORIGIN + timedelta(hours=1),
                ),
                RunEvent(id=untimed_id, run_id=untimed, event_type="temperature_shift"),
            ]
        )
        db.commit()

    spec = _capture_spec(study)
    artifact_id = _created_artifact(study, spec)
    payload = _detail(study, artifact_id)["head_materialization"]["payload"]
    assert payload["compare_capture"]["event_alignment"]["anchors"] == [
        {
            "run_id": str(anchored),
            "event_type": "temperature_shift",
            "status": "found",
            "event_id": str(first_id),
            "event_ts_utc": "2026-01-01T01:00:00Z",
            "label": "Temperature shift",
        },
        {
            "run_id": str(untimed),
            "event_type": "temperature_shift",
            "status": "missing_timestamp",
            "event_id": str(untimed_id),
            "event_ts_utc": None,
            "label": "Temperature shift",
        },
    ]
    assert [entry["times"] for entry in payload["series"]] == [[-1.0, 0.0, 1.0]]

    with Session(study.engine) as db:
        db.add(RunEvent(run_id=untimed, event_type="temperature_shift", event_ts_utc=ORIGIN))
        db.commit()

    stale = _create(study, spec)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "compare_capture_inputs_changed"


def test_saved_occurrence_and_legacy_label_keep_their_own_frames(series_study):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    second = _record_shift(study, study.run_ids[0], 2)
    legacy = _created_artifact(study, _timeseries_spec(study, event_anchor="temperature_shift"))
    kind = _created_artifact(study, _capture_spec(study, occurrence="second"))
    old_payload = _detail(study, legacy)["head_materialization"]["payload"]
    new_payload = _detail(study, kind)["head_materialization"]["payload"]
    assert old_payload["series"][0]["times"] == [-1.0, 0.0, 1.0]
    assert old_payload["compare_capture"]["event_alignment"]["rule"] == "earliest_timed_event"
    assert new_payload["series"][0]["times"] == [-2.0, -1.0, 0.0]
    assert new_payload["compare_capture"]["event_alignment"]["anchors"][0]["event_id"] == second
    assert new_payload["compare_capture"]["event_alignment"]["label"] == "Second temperature shift"
