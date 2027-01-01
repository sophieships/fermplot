"""Retract one input to a physical sample without losing another input or human work."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.domain import DataSource, ProcessPhase, Run, Sample
from app.services.endpoint_readings import readings
from app.services.source_removal import put_back, refresh_frame, take_out
from tests.migration_fixtures import _alembic
from tests.run_export_fixtures import _archive
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration


@pytest.fixture
def lab(client, requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run = create_run("Sample origin")

    def add(csv, kind="assay"):
        job = ingest(client, auth, "readings.csv", csv, run, file_kind=kind)
        assert job["status"] == "completed", job
        return job["data_source_id"]

    return run, auth, add


def _switch(key, operation):
    with SessionLocal() as db:
        source = db.get_one(DataSource, key)
        run = db.get_one(Run, source.run_id)
        changes = operation(db, source)
        refresh_frame(db, run)
        db.commit()
        return changes


def test_restoring_an_untimed_source_preserves_the_other_files_sample_time(lab):
    run, _, add = lab
    plate = add("well,Reader (RFU)\nA1,47\n")
    add("sample_code,analyte,value,unit,sample_time_hours\nA1,glucose,2,g/L,3\n")

    _switch(plate, take_out)
    with SessionLocal() as db:
        assert list(readings(db, run)) == []
        assert db.query(Sample).one().sample_time_hours == 3
    _switch(plate, put_back)
    with SessionLocal() as db:
        (reading,) = readings(db, run)
        assert (reading.sample_code, reading.name, reading.value, reading.unit) == (
            "A1",
            "Reader",
            47,
            "RFU",
        )
        assert db.query(Sample).one().sample_time_hours == 3


def test_only_live_files_supply_volume_and_corrections_survive_any_restore_order(lab, client):
    run, auth, add = lab
    header = "sample_code,analyte,value,unit,sample_time_hours,sample_volume_ml\n"
    a = add(header + "S1,glucose,1,g/L,1,\n")
    b = add(header + "S1,glucose,2,g/L,1,50\n")
    assert _switch(b, take_out) == (1, ["volume_ml"])
    with SessionLocal() as db:
        assert db.query(Sample).one().volume_ml is None
    c = add(header + "S1,glucose,3,g/L,1,45\n")
    _switch(a, take_out)
    headers = {"Authorization": auth}
    sample = client.get(f"/api/runs/{run}/samples", headers=headers).json()["samples"][0]
    response = client.post(
        f"/api/samples/{sample['id']}/corrections",
        headers=keyed(headers),
        json={"volume_ml": 44, "reason": "Weighed again"},
    )
    assert response.status_code == 200, response.text
    _switch(c, take_out)
    for source in [a, c, b]:
        _switch(source, put_back)
        with SessionLocal() as db:
            restored = db.query(Sample).one()
            assert restored.volume_ml == 44 and restored.correction_history


@pytest.mark.parametrize("hold", [True, False])
def test_timestamp_hours_without_an_origin_are_only_the_supplied_ones(lab, hold):
    _, _, add = lab
    times = add("Timestamp,pH\n2026-07-01T07:00:00Z,6.8\n", "timeseries")
    assay = add(
        "sample_code,analyte,value,unit,sample_time_hours,sample_timestamp\n"
        "S1,glucose,1,g/L,,2026-07-01T08:00:00Z\n"
        "S2,glucose,1,g/L,1.5,2026-07-01T09:00:00Z\n"
    )
    if hold:
        _switch(assay, take_out)
    _switch(times, take_out)
    if hold:
        _switch(assay, put_back)
    with SessionLocal() as db:
        assert {s.sample_code: s.sample_time_hours for s in db.query(Sample)} == {
            "S1": None,
            "S2": 1.5,
        }

    _switch(times, put_back)
    with SessionLocal() as db:
        assert {s.sample_code: s.sample_time_hours for s in db.query(Sample)} == {"S1": 1, "S2": 2}


def test_export_keeps_quality_action_until_all_targets_leave(lab, client):
    run, auth, add = lab
    files = [add(f"Timestamp,pH\n2026-07-0{day}T07:00:00Z,6.8\n", "timeseries") for day in (1, 2)]
    headers = {"Authorization": auth}
    points = [{"data_source_id": key, "column_name": "pH", "row_index": 0} for key in files]
    response = client.post(
        "/api/curation/measurements/mark-invalid",
        headers=keyed(headers),
        json={"points": points, "reason": "Drift", "change_reason": "data_curation"},
    )
    assert response.status_code == 200, response.text
    for key, expected in zip(files, [["Drift"], []], strict=True):
        _switch(key, take_out)
        exported = client.get(f"/api/runs/{run}/export", headers=headers)
        assert exported.status_code == 200, exported.text
        _, archive = _archive([exported.content])
        actions = json.loads(archive.read("curation_actions.json"))
        assert [action["reason"] for action in actions] == expected


def test_corrected_upload_restores_phase_bounds(lab, client):
    run, auth, add = lab
    csv = "Timestamp,pH\n2026-07-01T07:00:00Z,6.8\n2026-07-01T08:00:00Z,6.9\n"
    key = add(csv, "timeseries")
    headers = {"Authorization": auth}
    path = f"/api/runs/{run}/phases"
    response = client.post(
        path,
        headers=keyed(headers),
        json={
            "phase_type": "growth",
            "start_ts_utc": "2026-07-01T07:30:00Z",
            "end_ts_utc": "2026-07-01T08:00:00Z",
        },
    )
    assert response.status_code == 201, response.text

    def bounds():
        (row,) = client.get(path, headers=headers).json()["phases"]
        return row["start_time_hours"], row["end_time_hours"]

    assert bounds() == (0.5, 1)
    _switch(key, take_out)
    assert bounds() == (None, None)
    add(csv.replace("6.9", "7.0"), "timeseries")
    assert bounds() == (0.5, 1)


def test_refresh_preserves_supplied_hours_and_clears_only_derived_hours(lab, client):
    run, auth, add = lab
    headers = {"Authorization": auth}
    relative = add("Time (h),pH\n0,7\n1,7.2\n", "timeseries")
    stamp = "2026-07-01T10:30:00Z"
    for code, hours in (("typed", 3.5), ("clock", None)):
        response = client.post(
            f"/api/runs/{run}/samples",
            headers=keyed(headers),
            json={"sample_code": code, "sample_ts_utc": stamp, "sample_time_hours": hours},
        )
        assert response.is_success, response.text
    response = client.post(
        f"/api/runs/{run}/phases",
        headers=keyed(headers),
        json={
            "phase_type": "growth",
            "start_ts_utc": stamp,
            "start_time_hours": 3.5,
            "end_ts_utc": "2026-07-01T12:00:00Z",
        },
    )
    assert response.is_success, response.text

    def times():
        with SessionLocal() as db:
            phase = db.query(ProcessPhase).one()
            return (
                {s.sample_code: s.sample_time_hours for s in db.query(Sample)},
                phase.start_time_hours,
                phase.end_time_hours,
            )

    _switch(relative, take_out)
    assert times() == ({"typed": 3.5, "clock": None}, 3.5, None)
    _switch(relative, put_back)
    with SessionLocal() as db:
        phase_id = db.query(ProcessPhase).one().id
    edited = client.put(
        f"/api/runs/{run}/phases/{phase_id}",
        headers=keyed(headers),
        json={"start_ts_utc": None, "change_reason": "correction"},
    )
    assert edited.is_success, edited.text
    absolute = add("Timestamp,pH\n2026-07-01T07:00:00Z,7\n", "timeseries")
    assert times() == ({"typed": 3.5, "clock": 3.5}, 3.5, 5.0)
    _switch(absolute, take_out)
    assert times() == ({"typed": 3.5, "clock": None}, 3.5, None)


def test_moving_a_clocked_phase_does_not_restore_the_previous_instants_hours(lab, client):
    run, auth, add = lab
    source = add("Timestamp,pH\n2026-07-01T07:00:00Z,7\n", "timeseries")
    path = f"/api/runs/{run}/phases"
    created = client.post(
        path,
        headers=keyed({"Authorization": auth}),
        json={
            "phase_type": "growth",
            "start_ts_utc": "2026-07-01T10:00:00Z",
            "start_time_hours": 3,
        },
    )
    assert created.is_success, created.text
    edited = client.put(
        f"{path}/{created.json()['result']['id']}",
        headers=keyed({"Authorization": auth}),
        json={"start_ts_utc": "2026-07-01T11:00:00Z", "change_reason": "correction"},
    )
    assert edited.is_success, edited.text
    _switch(source, take_out)
    with SessionLocal() as db:
        phase = db.query(ProcessPhase).one()
        assert phase.start_time_hours is None
        assert phase.start_ts_utc == datetime(2026, 7, 1, 11, tzinfo=UTC)


def test_upgrade_restores_a_corrected_sample_withdrawn_before_the_upgrade(
    lab, client, guarded_database
):
    _, auth, add = lab
    source = add(
        "sample_code,analyte,value,unit,sample_timestamp\nS1,glucose,2,g/L,2026-07-01T08:00:00Z\n"
    )
    with SessionLocal() as db:
        sample_id = db.query(Sample).one().id
    correction = client.post(
        f"/api/samples/{sample_id}/corrections",
        headers=keyed({"Authorization": auth}),
        json={
            "sample_time_hours": 4.5,
            "sample_ts_utc": "2026-07-01T08:30:00Z",
            "reason": "Logbook",
        },
    )
    assert correction.is_success, correction.text
    _switch(source, take_out)
    with SessionLocal() as db:
        db.execute(
            text("""
            UPDATE removed_source_rows SET payload = payload - 'manual_time_hours'
            WHERE data_source_id = :source AND kind = 'samples'
        """),
            {"source": source},
        )
        db.commit()
    for action, version in [("downgrade", "process_units_20261231"), ("upgrade", "head")]:
        result = _alembic(guarded_database, action, version)
        assert result.returncode == 0, result.stderr
    _switch(source, put_back)
    with SessionLocal() as db:
        sample = db.get_one(Sample, sample_id)
        assert sample.sample_time_hours == 4.5
