"""Inspecting a staged file, and previewing it under a layout profile, with no write (#2036)."""

import json
from datetime import timedelta
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import LayoutProfile, canonical_json, parse_profile
from app.db.database import engine
from app.models.base import Base
from app.models.domain import IngestionJob, MeasurementType, Unit
from app.services import source_file_preview
from tests.layout_profile_fixtures import (
    CONTROLLER_GERMAN,
    HOURS,
    SAMPLE_CODE,
    STRESS_ANSWERS,
    analyte,
    document,
    stress_bytes,
    value,
)
from tests.unit_resolution_support import adopt_default_units, create_run, prepare_ingest_env
from tests.upload_fixtures import _ingest, _promote, _stage, _upload_capacity
from tests.workbook_fixtures import one_sheet, sheet_profile

pytestmark = pytest.mark.integration

GERMAN = parse_profile(json.dumps(CONTROLLER_GERMAN))
VESSEL = ["Time (h)", "Temp (°C)", "pH"]
VESSEL_PROFILE = sheet_profile(VESSEL, [HOURS, value(), value()])
VESSEL_ROWS = [[hour, round(36.5 + hour / 20, 2), round(7.2 - hour / 100, 2)] for hour in range(40)]
CASES = {
    "csv": ("export.csv", stress_bytes("controller_semicolon_german.csv"), GERMAN, "Europe/Berlin"),
    "xlsx": ("Run 7.xlsx", one_sheet([VESSEL, *VESSEL_ROWS]), VESSEL_PROFILE, "UTC"),
}
REFUSED = {
    "csv": (
        "export.csv",
        stress_bytes("controller_semicolon_german.csv").replace(b"37,1", b"37.1"),
        GERMAN,
        "Europe/Berlin",
        "Row 3, column 'Temp (°C)': '37.1' is not a number.",
    ),
    "xlsx": (
        "Run 7.xlsx",
        one_sheet([VESSEL, *VESSEL_ROWS[:35], [35, 38.25, "seven"], *VESSEL_ROWS[36:]]),
        VESSEL_PROFILE,
        "UTC",
        "Cell 'Vessel 1'!C37, column 'pH': 'seven' is not a number.",
    ),
}
UNMATCHED = ["Time (h)", "Qzx widget", "Vrk gauge"]
BLANK = ["Time (h)", "Temp (°C)"]
EMPTY = {
    "long table of no metric": (
        "long.csv",
        stress_bytes("long_distinct_times.csv"),
        STRESS_ANSWERS["long_distinct_times.csv"][0],
        "no_columns_matched_metric_catalog",
    ),
    "wide table of no metric": (
        "unmatched.csv",
        b"Time (h),Qzx widget,Vrk gauge\n0,1,2\n1,2,3\n",
        parse_profile(json.dumps(document(UNMATCHED, [HOURS, value(), value()]))),
        "no_columns_matched_metric_catalog",
    ),
    "no reading": (
        "blank.csv",
        "Time (h),Temp (°C)\n0,-\n1,-\n".encode(),
        parse_profile(json.dumps(document(BLANK, [HOURS, value()], missing=("-",)))),
        "no_rows_parsed",
    ),
}


@pytest.fixture
def previewing(requires_postgres, monkeypatch, tmp_path):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    adopt_default_units({"temperature": "C", "ph": "pH", "do": "%"})
    _upload_capacity(engine, tmp_path)
    return headers


def _staged(client, headers, filename, content) -> str:
    response = _stage(client, headers, content=content, filename=filename)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _preview(client, headers, staged_id, profile: LayoutProfile | dict, timezone):
    document = profile if isinstance(profile, dict) else json.loads(canonical_json(profile))
    return client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": document, "timezone": timezone},
        headers=headers,
    )


def _previewed(client, headers, staged_id, profile, timezone) -> dict:
    response = _preview(client, headers, staged_id, profile, timezone)
    assert response.status_code == 200, response.text
    return response.json()


def _promoted(client, headers, staged_id, profile, timezone, run_id) -> str:
    response = _promote(
        client,
        headers,
        staged_id,
        run_id,
        layout_profile=canonical_json(profile),
        timezone=timezone,
    )
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def _reading(reading: dict) -> tuple:
    return round(reading["time_hours"], 6), reading["value"]


def _shown(preview: dict) -> tuple[dict, dict]:
    series = {s["binding"]["metric"]["code"]: s for s in preview["series"]}
    counts = {code: s["record_count"] for code, s in series.items()}
    return counts, {
        code: (s["binding"]["unit"]["symbol"], _reading(s["first"]), _reading(s["last"]))
        for code, s in series.items()
    }


def _stored(client, headers, run_id) -> tuple[dict, dict]:
    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v1"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    variables = response.json()["variables"]
    counts = {v["variable_name"]: len(v["values"]) for v in variables}
    counts |= {e["variable_name"]: e["count"] for e in response.json()["eligibility_exclusions"]}
    readings = {
        v["variable_name"]: (
            v["unit"],
            (round(v["times"][0], 6), v["values"][0]),
            (round(v["times"][-1], 6), v["values"][-1]),
        )
        for v in variables
    }
    return counts, readings


def _row_counts() -> dict[str, int]:
    with Session(engine) as db:
        return {
            table.name: db.scalar(select(func.count()).select_from(table))
            for table in Base.metadata.sorted_tables
        }


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_preview_shows_the_series_the_ingestion_of_its_promotion_stores(
    previewing, client, case
):
    filename, content, profile, timezone = CASES[case]
    staged_id = _staged(client, previewing, filename, content)

    preview = _previewed(client, previewing, staged_id, profile, timezone)
    run_id = create_run(f"previewed {case}")
    _promoted(client, previewing, staged_id, profile, timezone, run_id)
    _ingest()

    assert preview["refusal"] is None
    shown_counts, shown_readings = _shown(preview)
    stored_counts, stored_readings = _stored(client, previewing, run_id)
    assert shown_counts == stored_counts
    assert {code: shown_readings[code] for code in stored_readings} == stored_readings
    accounting = preview["accounting"]
    assert accounting["rows_read"] == max(stored_counts.values())
    assert (accounting["header_row"], accounting["rows_excluded"]) == (1, 0)


def test_a_preview_reads_the_german_export_on_its_own_axis_as_written(previewing, client):
    filename, content, profile, timezone = CASES["csv"]
    staged_id = _staged(client, previewing, filename, content)

    preview = _previewed(client, previewing, staged_id, profile, timezone)

    temperature = next(s for s in preview["series"] if s["channel"] == "Temp (°C)")
    assert [s["channel"] for s in preview["series"]] == ["DO (%)", "Temp (°C)", "pH"]
    assert (temperature["unit_symbol"], temperature["record_count"]) == ("°C", 3)
    assert temperature["first"] == {
        "row": 2,
        "time_hours": 0.0,
        "ts_utc": "2026-11-01T12:00:00Z",
        "value": 37.0,
        "value_raw": "37,0",
    }
    assert (temperature["last"]["row"], temperature["last"]["value_raw"]) == (4, "37,2")
    assert temperature["binding"]["method"] == "exact"
    assert temperature["binding"]["unit_resolution"] == "resolved"
    ph = next(s for s in preview["series"] if s["channel"] == "pH")
    assert (ph["binding"]["unit_resolution"], ph["binding"]["unit"]["symbol"]) == (
        "absent_default",
        "pH",
    )


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_a_file_the_worker_refuses_is_refused_by_the_preview_at_the_same_cell(
    previewing, client, case
):
    filename, content, profile, timezone, message = REFUSED[case]
    staged_id = _staged(client, previewing, filename, content)

    preview = _previewed(client, previewing, staged_id, profile, timezone)
    run_id = create_run(f"refused {case}")
    job_id = _promoted(client, previewing, staged_id, profile, timezone, run_id)
    _ingest(refusal="is not a number")

    with Session(engine) as db:
        detail = dict(db.get(IngestionJob, UUID(job_id)).error_detail)
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    code = detail.pop("code")
    del detail["step"], detail["message"], detail["worker_failure"]
    assert (preview["series"], preview["accounting"]) == ([], None)
    assert preview["refusal"] == {"code": code, "message": message, "context": detail}
    assert (job["error_code"], job["safe_error_message"]) == ("value_not_numeric", message)


@pytest.mark.parametrize("case", sorted(EMPTY))
def test_a_file_ingestion_reads_or_normalises_nothing_of_is_refused_by_the_preview_alike(
    previewing, client, case
):
    filename, content, profile, code = EMPTY[case]
    staged_id = _staged(client, previewing, filename, content)

    preview = _previewed(client, previewing, staged_id, profile, "UTC")
    run_id = create_run(f"empty {case}")
    job_id = _promoted(client, previewing, staged_id, profile, "UTC", run_id)
    _ingest()

    with Session(engine) as db:
        detail = dict(db.get(IngestionJob, UUID(job_id)).error_detail)
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    assert (detail.pop("step"), detail.pop("code")) == (
        "parse" if code == "no_rows_parsed" else "normalize",
        code,
    )
    del detail["message"], detail["worker_failure"]
    assert (job["error_code"], preview["series"]) == (code, [])
    assert preview["refusal"] == {
        "code": code,
        "message": job["safe_error_message"],
        "context": detail,
    }


def _past_bound(response) -> tuple:
    detail = response.json()["detail"]
    return response.status_code, detail["code"], detail["bound"], detail["limit"], detail["found"]


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_file_over_a_preview_bound_is_refused_the_preview_and_still_ingests(
    previewing, client, monkeypatch, case
):
    filename, content, profile, timezone = CASES[case]
    staged_id = _staged(client, previewing, filename, content)
    shown = _previewed(client, previewing, staged_id, profile, timezone)
    records = sum(series["record_count"] for series in shown["series"])

    def preview_within(size: int, count: int):
        monkeypatch.setitem(source_file_preview.PREVIEW_BYTES, profile.container.kind, size)
        monkeypatch.setattr(source_file_preview, "PREVIEW_RECORDS", count)
        return _preview(client, previewing, staged_id, profile, timezone)

    over_bytes = preview_within(len(content) - 1, records)
    over_records = preview_within(len(content), records - 1)
    at_bounds = preview_within(len(content), records)
    run_id = create_run(f"bounded {case}")
    _promoted(client, previewing, staged_id, profile, timezone, run_id)
    _ingest()

    refused = "preview_bound_exceeded"
    assert _past_bound(over_bytes) == (413, refused, "bytes", len(content) - 1, len(content))
    assert _past_bound(over_records) == (413, refused, "records", records - 1, records)
    assert at_bounds.status_code == 200, at_bounds.text
    assert at_bounds.json() == shown
    assert _stored(client, previewing, run_id)[0] == _shown(shown)[0]


def test_an_inspection_of_a_file_over_its_byte_bound_is_refused(previewing, client, monkeypatch):
    content = CASES["csv"][1]
    staged_id = _staged(client, previewing, "export.csv", content)
    url = f"/api/source-files/{staged_id}/inspection"

    monkeypatch.setitem(source_file_preview.PREVIEW_BYTES, "delimited", len(content) - 1)
    over = client.get(url, headers=previewing)
    monkeypatch.setitem(source_file_preview.PREVIEW_BYTES, "delimited", len(content))
    at_bound = client.get(url, headers=previewing)

    refused = "preview_bound_exceeded"
    assert _past_bound(over) == (413, refused, "bytes", len(content) - 1, len(content))
    assert (at_bound.status_code, at_bound.json()["refusal"]) == (200, None)


def test_the_preview_digest_follows_the_file_the_profile_the_zone_and_each_pinned_entry(
    previewing, client
):
    content = stress_bytes("controller_semicolon_german.csv")
    staged_id = _staged(client, previewing, "export.csv", content)

    def digest(staged=staged_id, profile=GERMAN, timezone="Europe/Berlin") -> str:
        return _previewed(client, previewing, staged, profile, timezone)["preview_digest"]

    def change(model, field, value, **match) -> None:
        with Session(engine) as db:
            row = db.query(model).filter_by(**match).one()
            setattr(row, field, value)
            db.commit()

    first = digest()
    assert digest() == first
    assert digest(_staged(client, previewing, "again.csv", content)) == first
    assert digest(_staged(client, previewing, "e.csv", content.replace(b"48,9", b"48,8"))) != first
    assert digest(profile={**CONTROLLER_GERMAN, "number": {"decimal": ",", "missing": ["-"]}}) != (
        first
    )
    assert digest(timezone="UTC") != first

    change(MeasurementType, "method", "unrelated", code="od_600")
    with Session(engine) as db:
        grams = db.query(Unit).filter_by(symbol="g/L").one()
        db.add(Unit(id=uuid4(), symbol="kg/L", name="kg/L", unit_type=grams.unit_type))
        db.commit()
    assert digest() == first

    change(MeasurementType, "method", "probe", code="temperature")
    pinned_metric = digest()
    assert pinned_metric != first

    with Session(engine) as db:
        percent = db.query(Unit).filter_by(symbol="%").one()
        tenth = Unit(id=uuid4(), symbol="‰", name="per mille", unit_type=percent.unit_type)
        tenth.base_unit_id = percent.id
        tenth.set_conversion_factor(Fraction(1, 10))
        db.add(tenth)
        db.commit()
    assert digest() not in {first, pinned_metric}


def test_inspecting_and_previewing_write_no_row(previewing, client):
    filename, content, profile, timezone = CASES["csv"]
    staged_id = _staged(client, previewing, filename, content)
    refused = _staged(client, previewing, *REFUSED["csv"][:2])
    before = _row_counts()

    inspection = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)
    _previewed(client, previewing, staged_id, profile, timezone)
    _previewed(client, previewing, refused, profile, timezone)

    assert inspection.status_code == 200, inspection.text
    assert _row_counts() == before


def test_an_inspection_drafts_the_profile_and_suggests_metrics_it_never_applies(
    previewing, client
):
    filename, content, _, _ = CASES["csv"]
    staged_id = _staged(client, previewing, filename, content)

    response = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refusal"] is None
    assert body["container"] == {"kind": "delimited", "encoding": "cp1252", "delimiter": "semicolon"}
    assert body["sample"][:2] == [
        {"row": 1, "cells": ["Datum", "Temp (°C)", "pH", "DO (%)"]},
        {"row": 2, "cells": ["01.11.2026 13:00:00", "37,0", "7,02", "50,5"]},
    ]
    assert body["proposal"]["fields"]["header.find"] == ["Datum", "Temp (°C)", "pH", "DO (%)"]
    channels = {channel["channel"]: channel for channel in body["channels"]}
    assert sorted(channels) == ["DO (%)", "Temp (°C)", "pH"]
    for channel in channels.values():
        scores = [candidate["score"] for candidate in channel["candidates"]]
        assert len(scores) == 5
        assert scores == sorted(scores, reverse=True)
    best = channels["pH"]["candidates"][0]
    assert (best["metric"]["code"], best["score"], best["canonical_unit"]["symbol"]) == (
        "ph",
        100.0,
        "pH",
    )
    assert channels["pH"]["candidates"][-1]["score"] < 90


@pytest.mark.parametrize(
    ("filename", "content", "code"),
    [
        ("Run 7.xlsx", one_sheet([VESSEL, *VESSEL_ROWS]), "layout_container_mismatch"),
        ("notes.txt", b"just a sentence\nand another\n", "layout_not_tabular"),
    ],
    ids=["workbook", "not_tabular"],
)
def test_an_inspection_of_a_file_the_proposer_cannot_draft_names_why(
    previewing, client, filename, content, code
):
    staged_id = _staged(client, previewing, filename, content)

    response = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["refusal"]["code"], body["proposal"], body["channels"]) == (code, None, [])


SAMPLES = document(
    ["Time (h)", "Sample", "Glucose"],
    [HOURS, SAMPLE_CODE, analyte("glucose", "g/L")],
    target="samples",
    units="none",
)


@pytest.mark.parametrize(
    ("profile", "code", "named"),
    [
        ({"grammar_version": 1}, "layout_profile_invalid", {}),
        (VESSEL_PROFILE, "layout_container_mismatch", {"container": "workbook"}),
        (SAMPLES, "layout_profile_invalid", {"target": "samples"}),
    ],
    ids=["not_grammar", "container", "samples"],
)
def test_a_preview_refuses_a_profile_the_upload_route_would_refuse(
    previewing, client, profile, code, named
):
    staged_id = _staged(client, previewing, *CASES["csv"][:2])

    response = _preview(client, previewing, staged_id, profile, "Europe/Berlin")

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == code
    assert {key: detail[key] for key in named} == named


def test_a_preview_refuses_a_profile_holding_text_utf8_cannot_encode(previewing, client):
    staged_id = _staged(client, previewing, *CASES["csv"][:2])
    header = {**CONTROLLER_GERMAN["header"], "find": ["Datum", "Temp \ud800", "pH", "DO (%)"]}
    body = {"layout_profile": {**CONTROLLER_GERMAN, "header": header}, "timezone": "UTC"}

    response = client.post(
        f"/api/source-files/{staged_id}/preview",
        content=json.dumps(body).encode(),
        headers={**previewing, "content-type": "application/json"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "layout_profile_invalid"


def test_an_expired_staged_file_is_not_found_to_inspect_or_preview(
    previewing, client, backdate_row
):
    staged_id = _staged(client, previewing, *CASES["csv"][:2])
    backdate_row(
        "staged_source_files", UUID(staged_id), timedelta(days=8), "created_at", "expires_at"
    )

    inspection = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)
    preview = _preview(client, previewing, staged_id, GERMAN, "Europe/Berlin")

    not_found = {"detail": {"code": "not_found"}}
    assert (inspection.status_code, inspection.json()) == (404, not_found)
    assert (preview.status_code, preview.json()) == (404, not_found)
