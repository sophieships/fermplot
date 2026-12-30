"""API coverage for saving an event-aligned Compare view."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Artifact, Run, RunEvent
from tests.artifact_fixtures import (
    ORIGIN,
    _create,
    _created_artifact,
    _detail,
    _timeseries_spec,
    complete_materialization,
)
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.database_synchronization import wait_for_blocked_session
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


def _post_version(study, artifact_id, spec):
    return study.client.post(
        f"/api/artifacts/{artifact_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"spec": spec},
    )


def _saved_evidence(study, artifact_id):
    """Return the artifact's identity, every version and its head evidence."""
    detail = _detail(study, artifact_id)
    versions = study.client.get(f"/api/artifacts/{artifact_id}/versions")
    assert versions.status_code == 200, versions.text
    head = detail["head_materialization"]
    return (
        detail["artifact"]["record_revision"],
        detail["artifact"]["head_version_id"],
        versions.json()["items"],
        (head["id"], head["payload_hash"], head["payload"]),
    )


def test_compare_capture_prepares_inline_and_stale_pins_publish_nothing(series_study):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    spec = _capture_spec(study)
    _record_shift(study, study.run_ids[1], 2)

    stale = study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": spec},
    )

    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "compare_capture_inputs_changed"
    assert study.client.get("/api/artifacts").json()["items"] == []
    assert study.client.get("/api/artifact-materialization-requests").json()["items"] == []

    saved = study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": str(uuid4())},
        json={"spec": _capture_spec(study)},
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["result"]["kind"] == "artifact"
    assert study.client.get("/api/artifact-materialization-requests").json()["items"] == []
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


@pytest.mark.parametrize("operation", ["refresh", "versions"])
def test_compare_evidence_recaptures_current_anchors(series_study, operation):
    study = series_study
    first = _record_shift(study, study.run_ids[0], 1)
    spec = _capture_spec(study)
    artifact_id = _created_artifact(study, spec)
    before = _detail(study, artifact_id)
    old_capture = before["head_materialization"]["payload"]["compare_capture"]
    latest = _record_shift(study, study.run_ids[1], 2)

    del spec["compare_capture"]
    reply = study.client.post(
        f"/api/artifacts/{artifact_id}/{operation}",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"spec": spec} if operation == "versions" else None,
    )
    complete_materialization(study, reply)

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
    assert original.json()["payload"] == before["head_materialization"]["payload"]
    assert original.json()["payload_hash"] == before["head_materialization"]["payload_hash"]
    assert old_capture["event_alignment"]["anchors"][1]["status"] == "missing"


def test_a_stale_capture_pin_publishes_no_new_version(series_study):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    stale_spec = _capture_spec(study)
    artifact_id = _created_artifact(study, stale_spec)
    before = _saved_evidence(study, artifact_id)
    _record_shift(study, study.run_ids[1], 2)

    stale = _post_version(study, artifact_id, stale_spec)

    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "compare_capture_inputs_changed"
    assert _saved_evidence(study, artifact_id) == before

    current_spec = _capture_spec(study)
    saved = _post_version(study, artifact_id, current_spec)

    assert saved.status_code == 200, saved.text
    detail = _detail(study, artifact_id)
    assert detail["artifact"]["version_count"] == 2
    payload = detail["head_materialization"]["payload"]
    assert payload["compare_capture"] == current_spec["compare_capture"]


def _record_second_shift(study):
    _record_shift(study, study.run_ids[1], 2)


def _switch_active_plan(study):
    _activate_plan(study.engine, study.catalogue)


def _change_while_blocked(study, locked, change, command):
    """Apply ``change`` while ``command`` waits, already prepared, on the ``locked`` row."""
    model, identity = locked
    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(study.engine) as blocker:
            blocker.get_one(model, identity, with_for_update=True)
            pending = pool.submit(command)
            wait_for_blocked_session(blocker)
            change(study)
        return pending.result(timeout=30)


@pytest.mark.parametrize("change", [_record_second_shift, _switch_active_plan])
def test_a_capture_pin_outdated_after_preparation_publishes_no_new_version(series_study, change):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    spec = _capture_spec(study)
    artifact_id = _created_artifact(study, spec)
    before = _saved_evidence(study, artifact_id)

    refused = _change_while_blocked(
        study,
        (Artifact, artifact_id),
        change,
        lambda: _post_version(study, artifact_id, spec),
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "compare_capture_inputs_changed"
    assert _saved_evidence(study, artifact_id) == before


def test_a_plan_switch_after_preparation_publishes_no_pinned_artifact(series_study):
    study = series_study
    _record_shift(study, study.run_ids[0], 1)
    spec = _capture_spec(study)

    refused = _change_while_blocked(
        study, (Run, study.run_ids[0]), _switch_active_plan, lambda: _create(study, spec)
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "compare_capture_inputs_changed"
    assert study.client.get("/api/artifacts").json()["items"] == []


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
