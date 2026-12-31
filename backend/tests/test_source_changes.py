"""File removal and restoration from the public import surface."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from app.db.database import SessionLocal
from app.models.domain import AssayResult, AuditLog, MeasurementChannel, Run, Sample
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership
from tests.run_export_fixtures import _archive
from tests.unit_resolution_support import (
    create_run,
    ingest,
    ingest_session,
    keyed,
    prepare_ingest_env,
    session_user,
    upload,
)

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
