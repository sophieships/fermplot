"""Inspecting a staged file, and previewing it under a layout profile, with no write (#2036)."""

import json
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import parse_profile
from app.db.database import engine
from app.models.base import Base
from app.models.domain import IngestionJob
from app.services import source_file_preview
from tests.layout_profile_fixtures import (
    CONTROLLER_GERMAN,
    HOURS,
    STRESS_ANSWERS,
    document,
    stress_bytes,
    value,
)
from tests.unit_resolution_support import create_run
from tests.upload_fixtures import (
    _ingest,
    _preview,
    _previewed,
    _promoted,
    _staged,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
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
        "Time (h),Temp (°C)\n0,\n1,\n".encode(),
        parse_profile(json.dumps(document(BLANK, [HOURS, value()]))),
        "no_rows_parsed",
    ),
}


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
        params={"series_representation": "acquisition-v2"},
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
def test_a_preview_shows_the_series_the_ingestion_of_its_promotion_stores(previewing, client, case):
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


@pytest.mark.core
def test_a_preview_requires_an_exact_header_match_for_a_cumulative_metric(previewing, client):
    per_sample = "Sample volume (ml)"
    cumulative_alias = "Sampled Volume (L)"
    fuzzy_glucose = "Glucosee (mg/L)"
    unknown = "Qzx widget (ml)"
    headers = ["Time (h)", per_sample, cumulative_alias, fuzzy_glucose, unknown]
    data = one_sheet([headers, [0, 4.3, 0.0043, 10, 1], [1, 4.2, 0.0085, 12, 2]])
    layout = sheet_profile(headers, [HOURS, value(), value(), value(), value()])
    staged_id = _staged(client, previewing, "Samples.xlsx", data)

    preview = _previewed(client, previewing, staged_id, layout, "UTC")

    assert preview["refusal"] is None
    series = {row["channel"]: row for row in preview["series"]}
    unbound = series[per_sample]["binding"]
    assert unbound == series[unknown]["binding"]
    assert (unbound["method"], unbound["metric"], unbound["candidates"]) == (
        "unresolved",
        None,
        None,
    )
    exact = series[cumulative_alias]["binding"]
    assert (exact["method"], exact["metric"]["code"]) == ("exact", "sampled_volume")
    fuzzy = series[fuzzy_glucose]["binding"]
    assert (fuzzy["method"], fuzzy["metric"]["code"]) == ("fuzzy", "glucose")
    assert series[fuzzy_glucose]["withheld"] == "mapping_unconfirmed"

    inspection = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)
    assert inspection.status_code == 200, inspection.text
    suggested = {
        row["channel"]: [candidate["metric"]["code"] for candidate in row["candidates"]]
        for row in inspection.json()["channels"]
    }
    assert "sampled_volume" not in suggested[per_sample]
    assert suggested[cumulative_alias][0] == "sampled_volume"
    assert suggested[fuzzy_glucose][0] == "glucose"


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
        detail = dict(db.get_one(IngestionJob, UUID(job_id)).error_detail)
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
        error_detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        assert error_detail is not None
        detail = dict(error_detail)
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    assert (detail.pop("step"), detail.pop("code")) == (
        "parse" if code == "no_rows_parsed" else "normalize",
        code,
    )
    del detail["message"], detail["worker_failure"]
    unbound = [series["binding"]["metric"] for series in preview["series"]]
    assert (job["error_code"], unbound) == (code, [None] * len(unbound))
    assert bool(unbound) == (code == "no_columns_matched_metric_catalog")
    assert preview["refusal"] == {
        "code": code,
        "message": job["safe_error_message"],
        "context": detail,
    }


@pytest.mark.core
def test_a_preview_of_only_missing_markers_shows_an_unavailable_series(previewing, client):
    profile = parse_profile(json.dumps(document(BLANK, [HOURS, value()], missing=("-",))))
    staged_id = _staged(client, previewing, "status.csv", "Time (h),Temp (°C)\n0,-\n1,-\n".encode())

    preview = _previewed(client, previewing, staged_id, profile, "UTC")
    run_id = create_run("marker-only preview")
    job_id = _promoted(client, previewing, staged_id, profile, "UTC", run_id)
    _ingest()

    assert preview["refusal"] is None
    (series,) = preview["series"]
    assert (series["channel"], series["record_count"]) == ("Temp (°C)", 2)
    assert [
        (r["time_hours"], r["value"], r["value_raw"]) for r in (series["first"], series["last"])
    ] == [
        (0.0, None, "-"),
        (1.0, None, "-"),
    ]
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    assert job["status"] == "completed"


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


def test_an_inspection_drafts_the_profile_and_suggests_metrics_it_never_applies(previewing, client):
    filename, content, _, _ = CASES["csv"]
    staged_id = _staged(client, previewing, filename, content)

    response = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refusal"] is None
    assert body["container"] == {
        "kind": "delimited",
        "encoding": "cp1252",
        "delimiter": "semicolon",
    }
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
        ("Run 7.zip", one_sheet([VESSEL, *VESSEL_ROWS]), "layout_container_mismatch"),
        ("notes.txt", b"just a sentence\nand another\n", "layout_not_tabular"),
    ],
    ids=["archive", "not_tabular"],
)
def test_an_inspection_of_a_file_the_proposer_cannot_draft_names_why(
    previewing, client, filename, content, code
):
    staged_id = _staged(client, previewing, filename, content)

    response = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["refusal"]["code"], body["proposal"], body["channels"]) == (code, None, [])


@pytest.mark.parametrize(
    ("profile", "code", "named"),
    [
        ({"grammar_version": 1}, "layout_profile_invalid", {}),
        (VESSEL_PROFILE, "layout_container_mismatch", {"container": "workbook"}),
    ],
    ids=["not_grammar", "container"],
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
