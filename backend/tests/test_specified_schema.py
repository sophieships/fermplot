"""Strict, position-independent spreadsheet uploads through review, promotion and ingestion."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.channel_eligibility_fixtures import channel_point_reasons
from tests.channel_rules_fixtures import source_state
from tests.unit_resolution_support import create_run, keyed, mapping_for, run_data_admission
from tests.upload_fixtures import _ingest, _promote, _staged
from tests.upload_fixtures import previewing as previewing
from tests.workbook_fixtures import Sheet, one_sheet, workbook

pytestmark = pytest.mark.integration


def _review(client, headers, staged, **choices):
    response = client.post(
        f"/api/source-files/{staged}/specified-schema",
        json={"timezone": "UTC", **choices},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _admitted(run, digest, count):
    with SessionLocal() as db:
        run_id = UUID(run)
        stored = channel_point_reasons(db, run_id, unit_evidence_fingerprints(db))
        assert list(stored.values()) == [None] * count
        channels = db.scalars(select(MeasurementChannel).where(MeasurementChannel.run_id == run_id))
        for channel in channels:
            assert channel.unit_evidence is not None
            assert channel.unit_evidence["specified_schema_digest"] == digest


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("script.csv", "\ufeff Time [min] ,Temperature [°C],ph [pH]\n30,24,6.5\n".encode()),
        ("sheet.xlsx", one_sheet([["ph [pH]", "Temperature [°C]", "Time [min]"], [6.5, 24, 30]])),
    ],
)
def test_review_binds_by_header_and_unit_and_a_promotion_replays(client, previewing, name, data):
    staged = _staged(client, previewing, name, data)
    checked = _review(client, previewing, staged)
    assert checked["problem"] is None, checked
    preview = checked["preview"]
    assert preview["refusal"] is None, preview
    assert {s["channel"]: s["first"]["time_hours"] for s in preview["series"]} == {
        "Temperature [°C]": 0.5,
        "ph [pH]": 0.5,
    }
    run_id, key = create_run("Scripted run"), str(uuid4())
    fields = {"specified_schema": json.dumps(checked["upload"]), "key": key}
    sent = _promote(client, previewing, staged, run_id, **fields)
    assert sent.status_code == 202, sent.text
    retry = _promote(client, previewing, staged, run_id, **fields)
    assert retry.json()["job_id"] == sent.json()["job_id"]
    _ingest()
    stored = source_state(sent.json()["job_id"])
    assert stored["job"][0] == "completed", stored
    assert stored["channels"] == {"Temperature [°C]": 1, "ph [pH]": 1}
    _admitted(run_id, checked["upload"]["preview_digest"], 2)
    assert run_data_admission(client, previewing["Authorization"], run_id) == (
        {"temperature": [24], "ph": [6.5]},
        [],
    )
    assert stored["mappings"] == {
        "Temperature [°C]": ("profile", "temperature", "C", False, None),
        "ph [pH]": ("profile", "ph", "pH", False, None),
    }


@pytest.mark.parametrize("wrong", ["Temprature [°C]", "Temperature [°c]"])
def test_a_typo_needs_confirmation_and_cannot_change_after_review(client, previewing, wrong):
    data = f"{wrong},Timestamp\n23,2026-01-01T00:00:00Z\n".encode()
    staged = _staged(client, previewing, "script.csv", data)
    suggestion = "Temperature [°C]"
    check = _review(client, previewing, staged)
    assert check["columns"] == [{"header": wrong, "matched": False, "suggestion": suggestion}]
    assert check["preview"] is None and check["upload"] is None
    approved = _review(client, previewing, staged, corrections={wrong: suggestion})
    upload = approved["upload"]
    assert upload, approved
    run = create_run("Confirmed corrections")
    rejected = _promote(
        client, previewing, staged, run, specified_schema=json.dumps({**upload, "corrections": {}})
    )
    assert rejected.status_code == 409, rejected.text
    sent = _promote(client, previewing, staged, run, specified_schema=json.dumps(upload))
    assert sent.status_code == 202, sent.text
    _ingest()
    stored = source_state(sent.json()["job_id"])
    assert stored["mappings"][wrong][:3] == ("profile", "temperature", "C")
    assert stored["channels"] == {wrong: 1}
    _admitted(run, upload["preview_digest"], 1)
    assert mapping_for(run, wrong).unit_symbol_raw == "°C"
    with SessionLocal() as db:
        channel = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.data_source_id == stored["source_id"]
            )
        ).one()
        assert channel.column_name == wrong
        assert channel.value == [23.0]
    reprocess = client.post(
        f"/api/ingestions/{stored['source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(previewing),
    )
    assert reprocess.status_code in {200, 202}, reprocess.text
    _ingest()
    _admitted(run, upload["preview_digest"], 1)
    assert run_data_admission(client, previewing["Authorization"], run) == (
        {"temperature": [23]},
        [],
    )


def test_workbook_requires_a_sheet_and_never_guesses_through_a_bad_unit(client, previewing):
    data = workbook(
        {
            "Bad": Sheet([["Time [h]", "Temperature [mg/L]"], [0, 7]]),
            "Good": Sheet([["Temperature [°C]", "Time [h]"], [22, 0]]),
        }
    )
    staged = _staged(client, previewing, "sheets.xlsx", data)
    first = _review(client, previewing, staged)
    assert first["sheets"] == ["Bad", "Good"]
    assert first["sheet"] is None and first["upload"] is None
    bad = _review(client, previewing, staged, sheet="Bad")
    assert bad["columns"][0]["suggestion"] is None and bad["upload"] is None
    good = _review(client, previewing, staged, sheet="Good")
    assert good["upload"]["sheet"] == "Good"


def test_clock_suggestion_preserves_the_stated_scale_and_requires_acceptance(client, previewing):
    data = "Temperature [°C],Tiem [min]\n22,30\n".encode()
    staged = _staged(client, previewing, "script.csv", data)
    review = _review(client, previewing, staged)
    assert review["columns"] == [
        {"header": "Tiem [min]", "matched": False, "suggestion": "Time [min]"}
    ]
    assert review["upload"] is None
    reviewed = _review(client, previewing, staged, corrections={"Tiem [min]": "Time [min]"})
    assert reviewed["preview"]["series"][0]["first"]["time_hours"] == 0.5


@pytest.mark.parametrize("bad", ["Time [h],Time [d]", "Tiem [s],Tme [h]", "Time [ms],ph [pH]"])
def test_an_ambiguous_or_unsupported_clock_has_no_guess(client, previewing, bad):
    data = f"{bad},Temperature [°C]\n1,2,22\n".encode()
    staged = _staged(client, previewing, "script.csv", data)
    review = _review(client, previewing, staged)
    assert review["upload"] is None and review["columns"] == []
    assert "exactly one" in review["problem"]


def test_a_catalog_change_after_promotion_keeps_the_receipt_but_stops_ingestion(client, previewing):
    staged = _staged(client, previewing, "readings.csv", b"Time [h],temperature [C]\n1,25\n")
    checked = _review(client, previewing, staged)
    fields = {"specified_schema": json.dumps(checked["upload"]), "key": str(uuid4())}
    run = create_run("Catalog change")
    submitted = _promote(client, previewing, staged, run, **fields)
    assert submitted.status_code == 202, submitted.text
    with SessionLocal.begin() as db:
        db.execute(
            update(MeasurementType)
            .where(MeasurementType.code == "temperature")
            .values(description="Measured broth temperature")
        )
    retry = _promote(client, previewing, staged, run, **fields)
    assert retry.json()["job_id"] == submitted.json()["job_id"]
    _ingest(refusal="catalog has changed")
    stored = source_state(submitted.json()["job_id"])
    assert stored["job"][:2] == ("dead_letter", "source_profile_rules_stale")
    assert not stored["channels"]
    job = client.get(f"/api/ingestions/{submitted.json()['job_id']}", headers=previewing).json()
    assert job["safe_error_message"] == (
        "A metric or unit changed after you reviewed this file. Choose Specified schema, "
        "review the file again, and upload it to a new run."
    )
    again = _staged(client, previewing, "readings.csv", b"Time [h],temperature [C]\n1,25\n")
    fresh = _review(client, previewing, again)["upload"]
    recovered = create_run("Reviewed against the new catalog")
    accepted = _promote(client, previewing, again, recovered, specified_schema=json.dumps(fresh))
    assert accepted.status_code == 202, accepted.text
    _ingest()
    _admitted(recovered, fresh["preview_digest"], 1)
