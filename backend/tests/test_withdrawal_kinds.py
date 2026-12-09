"""Withdrawal declarations from commands and lab sheets, read into a reactor balance."""

from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.kernel.wire import REPLAYED_HEADER
from app.models.domain import Run, Sample
from app.services.balance.kernel.balance import species_balance
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.record import MeasuredVolume, ReactorRecord, Series, VolumeReading
from app.services.balance.run_facts.terms import sample_withdrawals
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, document
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _previewed,
    _promote,
    _staged,
)
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration

LAYOUT = document(
    ["Hours", "Sample", "Broth", "Draw", "Temperature"],
    [
        HOURS,
        SAMPLE_CODE,
        {"role": "sample_volume", "unit": "L"},
        {"role": "withdrawal_kind", "labels": {" Takeoff ": "partial_harvest"}},
        analyte("temperature", "C"),
    ],
    target="samples",
    units="none",
)
SHEET = b"Hours,Sample,Broth,Draw,Temperature\n2,S-1,0.060,,32\n3,S-2,0.500, TAKEOFF ,32\n"


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}


def _post_sample(client, headers, run_id, hours, volume, kind=None):
    with SessionLocal() as db:
        revision = db.get_one(Run, UUID(run_id)).data_revision
    response = client.post(
        f"/api/runs/{run_id}/samples",
        json={
            "sample_code": f"S-{hours}",
            "sample_time_hours": hours,
            "volume_ml": volume,
            "withdrawal_kind": kind,
        },
        headers=keyed({**headers, "If-Match": f'"run:{run_id}:{revision}"'}),
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]


def test_withdrawal_kinds_and_correction(client, headers):
    run_id = create_run("Withdrawal declarations")
    default = _post_sample(client, headers, run_id, 0, 10)
    for hour, kind in enumerate(("analytical_sample", "partial_harvest", "final_harvest"), 1):
        created = _post_sample(client, headers, run_id, hour, 10, kind)
        response = client.get(f"/api/samples/{created['id']}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["withdrawal_kind"] == kind
        assert response.json()["kind_origin"]["kind"] == "person"
    sample_id = default["id"]
    with SessionLocal() as db:
        assert db.get_one(Sample, UUID(sample_id)).kind_origin == {
            "kind": "default_rule",
            "rule_id": "withdrawal_kind_default",
            "version": 1,
        }
    path = f"/api/samples/{sample_id}/corrections"
    body = {"reason": "Reviewed collection log", "withdrawal_kind": "partial_harvest"}
    missing = client.post(path, json=body, headers=keyed(headers))
    assert missing.status_code == 428, missing.text
    stale = client.post(
        path, json=body, headers=keyed({**headers, "If-Match": f'"run:{run_id}:1"'})
    )
    assert stale.status_code == 412, stale.text
    key = keyed({**headers, "If-Match": f'"run:{run_id}:4"'})
    changed = client.post(path, json=body, headers=key)
    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["data_revision"] == "5"
    assert client.post(path, json=body, headers=key).headers[REPLAYED_HEADER] == "true"
    sample = client.get(f"/api/samples/{sample_id}", headers=headers).json()
    assert sample["withdrawal_kind"] == "partial_harvest"
    assert sample["kind_origin"]["kind"] == "person"
    assert sample["kind_origin"]["actor"]
    assert datetime.fromisoformat(sample["kind_origin"]["at"]).tzinfo is not None
    with SessionLocal() as db:
        assert db.get_one(Run, UUID(run_id)).data_revision == 5
        assert db.get_one(Sample, UUID(sample_id)).withdrawal_kind == "partial_harvest"


def test_saved_samples_profile_previews_and_ingests_withdrawals(profiling, client):
    headers = profiling.session()
    staged = _staged(client, headers, "draws.csv", SHEET)
    profile_id, revision_id = _approved_revision(client, headers, staged, LAYOUT)
    saved = client.get(
        f"/api/source-profiles/{profile_id}/revisions/{revision_id}", headers=headers
    )
    assert saved.status_code == 200, saved.text
    revision = saved.json()
    preview = _previewed(client, headers, staged, revision["layout"], "UTC")
    assert preview["refusal"] is None
    assert preview["preview_digest"] == revision["preview_digest"]
    assert preview["series"][0]["record_count"] == 2
    run_id = create_run("Profiled withdrawals")
    response = _promote(
        client, headers, staged, run_id, file_kind="assay", source_profile_revision_id=revision_id
    )
    assert response.status_code == 202, response.text
    _ingest()
    rows = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    assert [
        (row["volume_ml"], row["withdrawal_kind"], row["kind_origin"]["kind"]) for row in rows
    ] == [
        (60.0, "analytical_sample", "default_rule"),
        (500.0, "partial_harvest", "person"),
    ]


def test_unknown_withdrawal_kind_names_its_row_and_value(profiling, client):
    headers = profiling.session()
    staged = _staged(client, headers, "draws.csv", SHEET.replace(b"TAKEOFF", b"mystery"))
    refusal = _previewed(client, headers, staged, LAYOUT, "UTC")["refusal"]
    assert refusal["code"] == "unknown_withdrawal_kind"
    assert refusal["context"]["row"] == 3
    assert refusal["context"]["value"] == " mystery "
    assert "mystery" in refusal["message"]
    assert "recognized withdrawal kind" in refusal["message"]


def test_plain_csv_can_declare_the_kind_of_an_existing_defaulted_sample(client, headers):
    run_id = create_run("Plain CSV withdrawals")
    sample = _post_sample(client, headers, run_id, 2, 100)
    result = ingest(
        client,
        headers["Authorization"],
        "draws.csv",
        "sample_code,sample_time_hours,withdrawal_kind,analyte,value,unit\n"
        "S-2,2, FINAL HARVEST ,glucose,4.2,g/L\n",
        run_id,
        file_kind="assay",
    )
    assert result["status"] == "completed"
    row = client.get(f"/api/samples/{sample['id']}", headers=headers).json()
    assert row["withdrawal_kind"] == "final_harvest"
    assert row["kind_origin"]["kind"] == "person"


def test_balance_withdrawals_and_sample_share(client, headers):
    run_id = create_run("Withdrawal balance")
    _post_sample(client, headers, run_id, 1, 60)
    _post_sample(client, headers, run_id, 2, 55, "analytical_sample")
    _post_sample(client, headers, run_id, 3, 500, "partial_harvest")
    _post_sample(client, headers, run_id, 4, 500, "final_harvest")
    with SessionLocal() as db:
        rows = db.scalars(select(Sample).where(Sample.run_id == UUID(run_id))).all()
        built = sample_withdrawals(rows, has_sampled_volume=False)
    assert built.withdrawals == ((1, 0.060), (2, 0.055))
    assert built.harvested == ((3, 0.500), (4, 0.500))
    record = ReactorRecord(
        volume=MeasuredVolume(Series([0, 5], [1.100, 1.100]), VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={"product": Series([0, 4, 5], [10, 10, 10])},
        withdrawals=built.withdrawals,
        harvested=built.harvested,
        final_harvest_hours=built.final_harvest_hours,
    )
    result = species_balance(record, "product", 0, 5, max_bracket_gap_hours=5)
    assert isinstance(result, SpeciesBalance)
    assert result.end_hours == 4
    assert result.withdrawn_g == pytest.approx(6.15)
    (warning,) = result.sample_share_warnings
    assert warning.time_hours == 1
    assert warning.share == pytest.approx(0.05454545)


@pytest.mark.parametrize(
    "assignment, value, constraint",
    [
        ("withdrawal_kind = :value", "partial_harvest", "ck_samples_kind_origin"),
        ("kind_origin = CAST(:value AS jsonb)", '{"kind":"person"}', "ck_samples_kind_origin"),
        (
            "storage_condition = CAST(:value AS jsonb)",
            '{"origin":"lab_preset"}',
            "chk_samples_storage_condition",
        ),
        (
            "storage_condition = CAST(:value AS jsonb)",
            '{"temperature_c":4}',
            "chk_samples_storage_condition",
        ),
        (
            "storage_condition = CAST(:value AS jsonb)",
            '{"label":"cold","temperature_c":4,"origin":"measured"}',
            "chk_samples_storage_condition",
        ),
    ],
)
def test_the_database_rejects_invalid_withdrawal_and_storage_fields(
    client, headers, assignment, value, constraint
):
    run_id = create_run("Sample constraints")
    created = _post_sample(client, headers, run_id, 2, 60)
    sample_id = UUID(created["id"])
    with pytest.raises(IntegrityError, match=constraint), SessionLocal.begin() as db:
        db.execute(
            text(f"UPDATE samples SET {assignment} WHERE id = :id"),
            {"id": sample_id, "value": value},
        )
