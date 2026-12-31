"""File removal and restoration from the public import surface."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.domain import (
    AssayResult,
    AuditLog,
    CurationAction,
    MeasurementChannel,
    MeasurementPointOverride,
    ProcessPhase,
    Run,
    Sample,
)
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership
from tests.run_export_fixtures import _archive
from tests.unit_resolution_support import (
    choose_mapping_and_reprocess,
    create_run,
    ingest,
    ingest_session,
    keyed,
    prepare_ingest_env,
    session_user,
    upload,
)
from tests.upload_fixtures import _approved_revision, _staged

pytestmark = [pytest.mark.integration, pytest.mark.core]
CSV = "Timestamp,pH\n2026-07-01T07:00:00Z,6.8\n2026-07-01T08:00:00Z,6.9\n"


@pytest.fixture
def scientist(requires_postgres, monkeypatch, tmp_path):
    prepare_ingest_env(monkeypatch, tmp_path)
    return {"Authorization": ingest_session("scientist")}


def _review(client, headers, path, action="remove", **fields):
    body = {"action": action, **fields}
    response = client.post(path + "/preview", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return {
        **body,
        "review": response.json()["review"],
        "change_reason": "correction",
    }, response.json()["impact"]


def _confirm(client, headers, path, body):
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response


def _import(client, headers, run_id, csv=CSV, kind="timeseries"):
    job = ingest(client, headers["Authorization"], "daily.csv", csv, run_id, file_kind=kind)
    assert job["status"] == "completed", job
    return f"/api/data-sources/{job['data_source_id']}/change"


def test_remove_rebases_remaining_channels_and_restores_original_generation(client, scientist):
    run_id = create_run("Time zero")
    csv = CSV.replace("pH", "Glucose (g/L)")
    path = _import(client, scientist, run_id, csv)
    notes = f"/api/notes/run/{run_id}"
    point = {"data_source_id": path.split("/")[3], "column_name": "Glucose (g/L)", "row_index": 0}
    assert client.post(
        notes, json={"text": "Check pump", "point": point}, headers=keyed(scientist)
    ).is_success
    stale, _ = _review(client, scientist, path)
    _import(client, scientist, run_id, csv.replace("07-01", "07-02"))
    assert client.post(path, headers=keyed(scientist), json=stale).status_code == 409
    body, impact = _review(client, scientist, path)
    assert impact["readings"] == 2 and impact["empty_metrics"] == []
    assert impact["pins"] == 1
    with SessionLocal() as db:
        assert db.query(MeasurementChannel).count() == 2
    headers = keyed(scientist)
    first = _confirm(client, headers, path, body)
    assert client.get(notes, headers=scientist).json()[0]["time_hours"] is None
    assert _confirm(client, headers, path, body).json() == first.json()
    assert client.post(path, headers=keyed(scientist), json=body).status_code == 409
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        assert run.origin_ts_utc is not None and run.origin_ts_utc.day == 2
        assert run.data_revision == int(impact["revision"]) + 1
        assert db.query(MeasurementChannel).one().time_hours == [0, 1]
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "data_source", AuditLog.target_id == path.split("/")[3])
            .one()
        )
        assert audit.change_reason == "correction" and audit.principal_id
    plot = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "max_points": 100},
        headers=scientist,
    )
    assert plot.status_code == 200, plot.text
    assert [series["values"] for series in plot.json()["variables"]] == [[6.8, 6.9]]
    exported = client.get(f"/api/runs/{run_id}/export?include=timeseries", headers=scientist)
    assert exported.status_code == 200, exported.text
    _, archive = _archive([exported.content])
    assert len(archive.read("timeseries.csv").splitlines()) == 3
    restore, _ = _review(client, scientist, path, "restore")
    _confirm(client, keyed(scientist), path, restore)
    with SessionLocal() as db:
        assert sorted(c.time_hours for c in db.query(MeasurementChannel)) == [[0, 1], [24, 25]]
    assert client.get(notes, headers=scientist).json()[0]["time_hours"] == 0


def test_restore_assay_preserves_id_and_shared_samples(client, scientist):
    run_id = create_run("Assays")
    header = "sample_code,analyte,value,unit,sample_time_hours,sample_volume_ml\n"
    shared = "S0,glucose,1.0,g/L,0,50\n"
    path = _import(
        client, scientist, run_id, header + shared + "S1,glucose,2.0,g/L,1,30\n", "assay"
    )
    _import(client, scientist, run_id, header + shared.replace("50", ""), "assay")
    with SessionLocal() as db:
        ids = {result.id for result in db.query(AssayResult)}
    body, impact = _review(client, scientist, path)
    assert (impact["samples"], impact["results"]) == (1, 2)
    assert (impact["cleared_samples"], impact["cleared_fields"]) == (1, ["volume_ml"])
    _confirm(client, keyed(scientist), path, body)
    with SessionLocal() as db:
        assert db.query(Sample).one().sample_code == "S0"
        assert db.query(Sample).one().volume_ml is None
        assert db.query(AssayResult).count() == 1
    restore, _ = _review(client, scientist, path, "restore")
    _confirm(client, keyed(scientist), path, restore)
    with SessionLocal() as db:
        assert {result.id for result in db.query(AssayResult)} == ids


def test_one_concurrent_removal_then_upload_identical_bytes(client, scientist):
    run_id = create_run("Retry")
    path = _import(client, scientist, run_id)
    body, impact = _review(client, scientist, path)
    assert impact["empty_metrics"] == ["ph"]
    other = {"Authorization": ingest_session("scientist")}
    with ThreadPoolExecutor(2) as pool:
        statuses = list(
            pool.map(
                lambda h: client.post(path, json=body, headers=keyed(h)).status_code,
                [scientist, other],
            )
        )
    assert sorted(statuses) == [200, 409]
    response = upload(client, scientist["Authorization"], "daily.csv", CSV, run_id)
    assert response.status_code == 202 and not response.json()["is_duplicate"]


def test_permission_hidden_source_and_archived_run(client, scientist):
    run_id = create_run("Permissions")
    path = _import(client, scientist, run_id)
    tech = {"Authorization": ingest_session("technician")}
    assert (
        client.post(path + "/preview", json={"action": "remove"}, headers=tech).status_code == 403
    )
    outsider = ingest_session("scientist")
    other = commit_workspace("second-lab", "Second lab")
    commit_membership(session_user(outsider), other, "scientist")
    assert (
        client.post(
            path + "/preview",
            json={"action": "remove"},
            headers={"Authorization": outsider, "X-Workspace-ID": str(other)},
        ).status_code
        == 404
    )
    admin = keyed({"Authorization": ingest_session()})
    assert client.request(
        "DELETE", f"/api/runs/{run_id}", headers=admin, params={"change_reason": "cleanup"}
    ).is_success
    assert (
        client.post(path + "/preview", json={"action": "remove"}, headers=scientist).status_code
        == 409
    )


def test_delegated_credential_cannot_change_a_source(delegated):
    client, _ = delegated
    token, _ = _mint(client, role_ceiling="scientist")
    path = f"/api/data-sources/{uuid4()}/change"
    for suffix in ("", "/preview"):
        assert (
            client.post(
                path + suffix,
                headers=keyed(_bearer(token)),
                json={"action": "remove", "change_reason": "cleanup", "review": "x"},
            ).status_code
            == 403
        )


def _seen_channel():
    with SessionLocal() as db:
        channel = db.query(MeasurementChannel).one()
        return {
            "measurement_type_id": str(channel.measurement_type_id),
            "unit": channel.unit_symbol,
        }


def _remap(client, scientist, run_id, path):
    choose_mapping_and_reprocess(
        client,
        scientist["Authorization"],
        run_id,
        "pH",
        path.split("/")[3],
        {"measurement_type_code": "od_600"},
    )
    with SessionLocal() as db:
        return db.query(MeasurementChannel).one().measurement_type_id


@pytest.mark.parametrize("action", ["replace", "keep_both"])
def test_compare_growing_export_before_committing(client, scientist, action):
    run_id = create_run("Daily")
    path = _import(client, scientist, run_id)
    metric = _remap(client, scientist, run_id, path)
    points = [
        {"data_source_id": path.split("/")[3], "column_name": "pH", "row_index": row}
        for row in (0, 1)
    ]
    seen = _seen_channel()
    for route, payload in (
        ("edit-value", {**seen, "point": points[0], "value_numeric": 6.7, "reason": "Check"}),
        ("deviation-note", {"points": [points[0]], "note": "Probe changed"}),
    ):
        _confirm(
            client,
            keyed(scientist),
            f"/api/curation/measurements/{route}",
            {**payload, "change_reason": "data_curation"},
        )
    corrected = client.post(
        "/api/curation/measurements/mark-invalid",
        headers=keyed(scientist),
        json={"points": points, "reason": "Drift", "change_reason": "data_curation"},
    )
    assert corrected.status_code == 200, corrected.text
    updated = CSV.replace("6.9", "7.0") + "2026-07-01T09:00:00Z,7.1\n"
    body = {
        "action": action,
        "staged_file_id": _staged(client, scientist, "new.csv", updated.encode()),
    }
    preview = client.post(path + "/preview", headers=scientist, json=body)
    assert preview.status_code == 200, preview.text
    diff = preview.json()["comparison"]
    assert (diff["same"], diff["added"], diff["missing"]) == (1, 1, 0)
    assert diff["changed_count"] == 1
    assert [(point["old"], point["new"]) for point in diff["changed"]] == [(6.9, 7)]
    with SessionLocal() as db:
        assert db.query(MeasurementChannel).one().point_count == 2
    assert len(diff["left_behind"]) == 1
    confirm = {**body, "review": preview.json()["review"], "change_reason": "correction"}
    headers = keyed(scientist)
    result = _confirm(client, headers, path, confirm)
    assert _confirm(client, headers, path, confirm).json() == result.json()
    with SessionLocal() as db:
        assert sorted(c.point_count for c in db.query(MeasurementChannel)) == (
            [3] if action == "replace" else [2, 3]
        )
        current = db.query(MeasurementChannel).filter(MeasurementChannel.point_count == 3).one()
        assert current.measurement_type_id == metric
        overrides = db.query(MeasurementPointOverride).filter_by(
            data_source_id=current.data_source_id
        )
        if action == "replace":
            assert {(point.row_index, point.value, point.quality) for point in overrides} == {
                (0, 6.7, None),
                (0, None, "bad"),
            }
            note = (
                db.query(CurationAction)
                .filter(
                    CurationAction.target_identity.contains(
                        [{"primary": {"data_source_id": str(current.data_source_id)}}]
                    ),
                    CurationAction.action_type == "add_deviation_note",
                )
                .one()
            )
            assert note.note == "Probe changed"
        else:
            assert overrides.count() == 0
    if action == "replace":
        restore, _ = _review(client, scientist, path, "restore")
        _confirm(client, keyed(scientist), path, restore)
        with SessionLocal() as db:
            assert str(db.query(MeasurementChannel).one().data_source_id) == path.split("/")[3]


@pytest.mark.parametrize("existing", [True, False])
def test_move_is_one_publication_for_each_run(client, scientist, existing):
    run_id = create_run("Wrong run")
    path = _import(client, scientist, run_id)
    metric = _remap(client, scientist, run_id, path)
    fields = (
        {"destination_id": create_run("Right run")} if existing else {"new_run_name": "Right run"}
    )
    body, impact = _review(client, scientist, path, "move", **fields)
    response = _confirm(client, keyed(scientist), path, body)
    with SessionLocal() as db:
        old = db.get_one(Run, run_id)
        new = db.get_one(Run, response.json()["result"]["id"])
        assert old.origin_ts_utc is None and old.data_revision == int(impact["revision"]) + 1
        assert old.status == "draft"
        assert new.name == "Right run" and new.data_revision == 1 and new.status == "completed"
        assert db.query(MeasurementChannel).one().run_id == new.id
        assert db.query(MeasurementChannel).one().measurement_type_id == metric
    restore, _ = _review(client, scientist, path, "restore")
    _confirm(client, keyed(scientist), path, restore)
    with SessionLocal() as db:
        assert str(db.query(MeasurementChannel).one().run_id) == run_id


def test_cannot_move_outside_workspace(client, scientist):
    path = _import(client, scientist, create_run("Private run"))
    other = commit_workspace("second-lab", "Second lab")
    with SessionLocal() as db:
        hidden = Run(name="Other workspace", workspace_id=other)
        db.add(hidden)
        db.flush()
        target = str(hidden.id)
        db.commit()
    response = client.post(
        path + "/preview",
        headers=scientist,
        json={"action": "move", "destination_id": target},
    )
    assert response.status_code == 404


def test_remapped_edit_stays_with_old_export(client, scientist):
    run = create_run("Remap")
    path = _import(client, scientist, run)
    seen = _seen_channel()
    point = {"data_source_id": path.split("/")[3], "column_name": "pH", "row_index": 0}
    _confirm(
        client,
        keyed(scientist),
        "/api/curation/measurements/edit-value",
        {
            **seen,
            "point": point,
            "value_numeric": 6.7,
            "reason": "Check",
            "change_reason": "data_curation",
        },
    )
    _remap(client, scientist, run, path)
    updated = _staged(client, scientist, "v2.csv", CSV.replace("6.9", "7.0").encode())
    body = {"action": "replace", "staged_file_id": updated}
    preview = client.post(path + "/preview", headers=scientist, json=body)
    assert preview.status_code == 200, preview.text
    (skipped,) = preview.json()["comparison"]["left_behind"]
    assert "pH" in skipped and "metric or unit changed" in skipped
    _confirm(
        client,
        keyed(scientist),
        path,
        {**body, "review": preview.json()["review"], "change_reason": "correction"},
    )
    with SessionLocal() as db:
        edit = db.query(CurationAction).filter_by(action_type="edit_value").one()
        assert edit.target_identity
        assert edit.target_identity[0]["primary"]["data_source_id"] == point["data_source_id"]
        assert not db.query(MeasurementPointOverride).count()


def test_folder_and_direct_upload_follow_replaced_bytes(client, scientist, source_preview_worker):
    run = create_run("Daily upload")
    csv = "Time (h),OD 600\n0,0.1\n1,0.2\n"
    path = _import(client, scientist, run, csv)
    admin = {"Authorization": ingest_session()}
    old = _staged(client, admin, "original.csv", csv.encode())
    _, revision = _approved_revision(client, admin, old)
    for version in ("3", "4"):
        updated = _staged(
            client, scientist, f"v{version}.csv", csv.replace("0.2", "0." + version).encode()
        )
        body, _ = _review(client, scientist, path, "replace", staged_file_id=updated)
        _confirm(client, keyed(scientist), path, body)
        with SessionLocal() as db:
            path = f"/api/data-sources/{db.query(MeasurementChannel).one().data_source_id}/change"
    refused = upload(client, scientist["Authorization"], "daily.csv", csv, run)
    assert refused.status_code == 409 and "v4.csv" in refused.text, refused.text
    staged = client.get(f"/api/source-files/{old}", headers=admin).json()
    assert staged["ingested_source"]["id"] == path.split("/")[3]
    plan = client.post(
        "/api/source-file-batches",
        headers=keyed(admin),
        json={
            "source_profile_revision_id": revision,
            "rows": [{"source_file_id": old, "run_id": run, "timezone": "UTC"}],
        },
    )
    assert plan.status_code == 201, plan.text
    batch = client.get(f"/api/source-file-batches/{plan.json()['result']['id']}", headers=admin)
    (item,) = batch.json()["files"]
    assert (item["status"], item["reason"]["code"]) == ("skipped", "duplicate_ingested")


@pytest.mark.parametrize("action", ["remove", "replace", "move"])
def test_undo_restores_clock_and_original_readings(client, scientist, action):
    run = create_run("Inoculated after recording began")
    csv = CSV.replace("Z", "")
    path = _import(client, scientist, run, csv)
    _import(
        client,
        scientist,
        run,
        "sample_code,analyte,value,unit,sample_time_hours,sample_timestamp\n"
        "S1,glucose,1,g/L,1.5,2026-07-01T09:00:00Z\n",
        "assay",
    )
    phase = client.post(
        f"/api/runs/{run}/phases",
        headers=keyed(scientist),
        json={
            "phase_type": "growth",
            "start_ts_utc": "2026-07-01T07:30:00Z",
            "end_ts_utc": "2026-07-01T08:00:00Z",
        },
    )
    assert phase.status_code == 201, phase.text

    def state():
        with SessionLocal() as db:
            sample = db.query(Sample).one()
            bounds = db.query(ProcessPhase).one()
            # Compare every stored channel field, including float bits, nulls and row identities.
            channels = db.scalars(
                text("""
                SELECT record_send(c) FROM measurement_channels c WHERE run_id = :run ORDER BY id
            """),
                {"run": run},
            ).all()
            return (
                sample.sample_time_hours,
                bounds.start_time_hours,
                bounds.end_time_hours,
                db.get_one(Run, run).origin_ts_utc,
                sample.id,
                sample.sample_ts_utc,
                channels,
            )

    before = state()
    assert before[:3] == (2, 0.5, 1)
    fields = {}
    if action == "replace":
        updated = csv.replace("6.8", "6.7", 1)
        fields["staged_file_id"] = _staged(client, scientist, "new.csv", updated.encode())
    if action == "move":
        fields["new_run_name"] = "Right vessel"
    body, _ = _review(client, scientist, path, action, **fields)
    _confirm(client, keyed(scientist), path, body)
    if action == "move":
        retry = upload(client, scientist["Authorization"], "daily.csv", csv, run)
        assert retry.status_code == 409 and "Right vessel" in retry.text, retry.text
    if action in ("remove", "move"):
        assert state()[:3] == (1.5, None, None)
    else:
        assert state()[:3] == before[:3]
    restore, _ = _review(client, scientist, path, "restore")
    _confirm(client, keyed(scientist), path, restore)
    assert state() == before
