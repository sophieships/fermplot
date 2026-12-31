"""Retract one input to a physical sample without losing another input or human work."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import DataSource, Run, Sample
from app.services.source_removal import put_back, refresh_frame, take_out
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
        operation(db, source)
        refresh_frame(db, run)
        db.commit()


def test_only_live_files_supply_volume_and_corrections_survive_any_restore_order(lab, client):
    run, auth, add = lab
    header = "sample_code,analyte,value,unit,sample_time_hours,sample_volume_ml\n"
    a = add(header + "S1,glucose,1,g/L,1,\n")
    b = add(header + "S1,glucose,2,g/L,1,50\n")
    _switch(b, take_out)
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
        "S2,glucose,1,g/L,2,2026-07-01T09:00:00Z\n"
    )
    if hold:
        _switch(assay, take_out)
    _switch(times, take_out)
    if hold:
        _switch(assay, put_back)
    with SessionLocal() as db:
        assert {s.sample_code: s.sample_time_hours for s in db.query(Sample)} == {
            "S1": None,
            "S2": 2,
        }
