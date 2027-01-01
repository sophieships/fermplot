"""Inspecting a staged file, and previewing it under a layout profile, with no write (#2036)."""

import json
from datetime import timedelta
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.layout_profile import answer, propose
from app.core.layout_profile.grammar import parse_profile
from app.db.database import engine
from app.models.base import Base
from app.models.domain import IngestionJob
from app.services import source_file_preview
from tests.layout_profile_fixtures import (
    CONTROLLER_GERMAN,
    HOURS,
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
    "display scale and repeat": (
        "display.csv",
        "Time (h),Temp (°C) 2,pH x10\n0,37,6.8\n1,38,7.1\n".encode(),
        parse_profile(
            json.dumps(document(["Time (h)", "Temp (°C) 2", "pH x10"], [HOURS, value(), value()]))
        ),
        "UTC",
    ),
    "multi_batch": (
        "long.csv",
        b"Time (h),pH\n" + b"".join(f"{i / 60},7.1\n".encode() for i in range(5000)),
        parse_profile(json.dumps(document(["Time (h)", "pH"], [HOURS, value()]))),
        "UTC",
    ),
    "csv": ("export.csv", stress_bytes("controller_semicolon_german.csv"), GERMAN, "Europe/Berlin"),
    "xlsx": ("Run 7.xlsx", one_sheet([VESSEL, *VESSEL_ROWS]), VESSEL_PROFILE, "UTC"),
}
PARTIAL = (
    "Run 7.xlsx",
    one_sheet([VESSEL, *VESSEL_ROWS[:35], [35, 38.25, "seven"], *VESSEL_ROWS[36:]]),
    VESSEL_PROFILE,
    "UTC",
)
UNMATCHED = ["Time (h)", "Qzx widget", "Vrk gauge"]
BLANK = ["Time (h)", "Temp (°C)"]
EMPTY = {
    "wide table of no metric": (
        "unmatched.csv",
        b"Time (h),Qzx widget,Vrk gauge\n0,1,2\n1,2,3\n",
        parse_profile(json.dumps(document(UNMATCHED, [HOURS, value(), value()]))),
        None,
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


def _assert_german_series_as_written(series: list[dict]) -> None:
    assert [s["channel"] for s in series] == ["DO (%)", "Temp (°C)", "pH"]
    _, temperature, ph = series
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
    assert (ph["binding"]["unit_resolution"], ph["binding"]["unit"]["symbol"]) == (
        "absent_default",
        "pH",
    )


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
    if case == "display scale and repeat":
        assert shown_readings == {
            "temperature": ("C", (0.0, 37), (1.0, 38)),
            "ph": ("pH", (0.0, 6.8), (1.0, 7.1)),
        }
    if case == "csv":
        _assert_german_series_as_written(preview["series"])


def test_preview_leaves_numbered_probes_for_review_without_a_default_unit(previewing, client):
    headers = ["Time (h)", "pH 1", "pH 2"]
    data = one_sheet([headers, [0, 6.8, 7.1], [1, 6.9, 7.2]])
    layout = sheet_profile(headers, [HOURS, value(), value()])
    staged = _staged(client, previewing, "probes.xlsx", data)
    preview = _previewed(client, previewing, staged, layout, "UTC")
    assert preview["refusal"] is None
    assert [row["channel"] for row in preview["series"]] == headers[1:]
    for row in preview["series"]:
        binding = row["binding"]
        assert binding["metric"] is None and binding["candidates"] == ["ph"]
        assert binding["unit"] is None and binding["unit_resolution"] == "absent"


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
    assert (fuzzy["metric"], fuzzy["candidates"]) == (None, ["glucose"])

    inspection = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)
    assert inspection.status_code == 200, inspection.text
    suggested = {
        row["channel"]: [candidate["metric"]["code"] for candidate in row["candidates"]]
        for row in inspection.json()["channels"]
    }
    assert "sampled_volume" not in suggested[per_sample]
    assert suggested[cumulative_alias][0] == "sampled_volume"
    assert suggested[fuzzy_glucose][0] == "glucose"


def test_partial_preview_is_published_with_the_run_and_export(previewing, client):
    filename, content, profile, timezone = PARTIAL
    staged_id = _staged(client, previewing, filename, content)
    preview = _previewed(client, previewing, staged_id, profile, timezone)
    (group,) = preview["accounting"]["omissions"]
    assert (group["sheet"], group["code"], group["count"]) == ("Vessel 1", "value_not_numeric", 1)
    (item,) = group["items"]
    assert (item["cell"], item["text"]) == ("'Vessel 1'!C37", "seven")
    run_id = create_run("partial")
    _promoted(client, previewing, staged_id, profile, timezone, run_id)
    _ingest()
    counts, _ = _stored(client, previewing, run_id)
    assert counts == {"temperature": 40, "ph": 40}
    params = {"series_representation": "acquisition-v2"}
    data = client.get(f"/api/runs/{run_id}/data", headers=previewing, params=params).json()
    assert ("import_gap", 1) in [(w["code"], w["count"]) for w in data["warnings"]]
    compare = client.post(
        "/api/runs/compare", headers=previewing, json={**params, "run_ids": [run_id]}
    )
    assert compare.status_code == 200, compare.text
    assert [entry["variable_name"] for entry in compare.json()["series"]] == ["temperature"]
    skipped = next(w for w in compare.json()["warnings"] if w["code"] == "non_numeric_skipped")
    assert (skipped["detail"]["run_id"], skipped["detail"]["variable_name"]) == (run_id, "ph")
    sources = client.get(f"/api/runs/{run_id}/data-sources", headers=previewing).json()
    assert sources["data_sources"][0]["omissions"] == [group]
    bundle = client.get(f"/api/runs/{run_id}/export?include=timeseries", headers=previewing)
    assert bundle.status_code == 200, bundle.text
    with ZipFile(BytesIO(bundle.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["import_omissions"][0]["omissions"] == [group]


@pytest.mark.reference
def test_a_missing_time_cannot_silently_lower_a_maximum(previewing, client):
    data = one_sheet([VESSEL, [0, 36, 7], [None, 45, 8], [2, 37, 7]])
    staged = _staged(client, previewing, "gap.xlsx", data)
    run_id = create_run("missing peak")
    _promoted(client, previewing, staged, VESSEL_PROFILE, "UTC", run_id)
    _ingest()
    response = client.get(
        "/api/runs/summary",
        headers=previewing,
        params={"ids": run_id, "columns": "metric:temperature:max"},
    )
    assert response.status_code == 200, response.text
    (metric,) = response.json()["runs"][0]["metrics"]
    assert (metric["value"], metric["unavailable_reason"]) == (None, "import_gap")


@pytest.mark.parametrize("case", sorted(EMPTY))
def test_preview_and_ingestion_agree_when_no_column_matches(previewing, client, case):
    filename, content, profile, code = EMPTY[case]
    staged_id = _staged(client, previewing, filename, content)

    preview = _previewed(client, previewing, staged_id, profile, "UTC")
    run_id = create_run(f"empty {case}")
    job_id = _promoted(client, previewing, staged_id, profile, "UTC", run_id)
    _ingest()
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    if not code:
        assert preview["refusal"] is None
        assert [item["withheld"] for item in preview["series"]] == ["mapping_unconfirmed"] * 2
        assert job["status"] == "completed"
        return
    with Session(engine) as db:
        error_detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        assert error_detail is not None
        detail = dict(error_detail)
    assert (detail.pop("step"), detail.pop("code")) == ("parse", code)
    del detail["message"], detail["worker_failure"]
    unbound = [series["binding"]["metric"] for series in preview["series"]]
    assert (job["error_code"], unbound) == (code, [None] * len(unbound))
    assert not unbound
    assert preview["refusal"] == {
        "code": code,
        "message": job["safe_error_message"],
        "context": detail,
    }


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
def test_a_file_over_a_preview_bound_is_refused_the_preview(previewing, client, monkeypatch, case):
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

    refused = "preview_bound_exceeded"
    assert _past_bound(over_bytes) == (413, refused, "bytes", len(content) - 1, len(content))
    assert _past_bound(over_records) == (413, refused, "records", records - 1, records)
    assert at_bounds.status_code == 200, at_bounds.text
    assert at_bounds.json() == shown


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


def test_inspecting_and_previewing_write_only_queue_state(previewing, client):
    filename, content, profile, timezone = CASES["csv"]
    staged_id = _staged(client, previewing, filename, content)
    refused = _staged(client, previewing, *PARTIAL[:2])
    before = _row_counts()

    inspection = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)
    _previewed(client, previewing, staged_id, profile, timezone)
    _previewed(client, previewing, refused, *PARTIAL[2:4])

    assert inspection.status_code == 200, inspection.text
    before["scientific_workspace_control"] += 1
    before["jobs"] += 3
    before["source_preview_jobs"] += 3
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


def test_empty_channel_keeps_a_summary_and_pages_the_same_evidence_after_import(previewing, client):
    data = one_sheet([VESSEL, *[[hour, 37, "---"] for hour in range(55)]])
    staged = _staged(client, previewing, "blank.xlsx", data)
    preview = _previewed(client, previewing, staged, VESSEL_PROFILE, "UTC")
    assert preview["accounting"]["missing_channels"] == ["pH"]
    (group,) = preview["accounting"]["omissions"]
    assert group["common"] == [{"channel": "pH", "text": "---", "count": 55}]
    assert len(group["items"]) == 50
    path = f"/api/source-files/{staged}/preview"
    body = {
        "layout_profile": VESSEL_PROFILE.model_dump(mode="json"),
        "timezone": "UTC",
        "omission_offset": 50,
    }
    page = client.post(path, headers=previewing, json=body)
    assert page.status_code == 200, page.text
    last = page.json()["accounting"]["omissions"][0]
    assert [r["row"] for r in last["items"]] == [52, 53, 54, 55, 56]
    again = client.post(path, headers={**previewing, "Prefer": "respond-async"}, json=body)
    assert again.status_code == 200
    assert again.json() == page.json()
    run_id = create_run("empty channel")
    _promoted(client, previewing, staged, VESSEL_PROFILE, "UTC", run_id)
    _ingest()
    sources = client.get(
        f"/api/runs/{run_id}/data-sources?omission_offset=50", headers=previewing
    ).json()
    assert sources["data_sources"][0]["omissions"] == [last]


def test_a_preview_counts_readings_across_batches_and_keeps_the_last_cell(previewing, client):
    data = b"Time (h),pH\n" + b"".join(f"{i},7.2\n".encode() for i in range(5000))
    staged = _staged(client, previewing, "controller.csv", data)
    layout = document(["Time (h)", "pH"], [HOURS, value()])

    shown = _previewed(client, previewing, staged, layout, "UTC")
    (series,) = shown["series"]
    assert series["record_count"] == 5000
    assert (series["first"]["row"], series["last"]["row"]) == (2, 5001)
    assert series["last"]["time_hours"] == 4999
    assert [cell["row"] for cell in shown["accounting"]["selected_sample"]] == [2, 2, 3, 3, 4, 4]


@pytest.mark.parametrize("second", [6.1, "n.d."])
def test_a_gap_in_another_source_prevents_a_misleading_nearest_value(previewing, client, second):
    run = create_run("competing temperatures")
    for name, values in [("one", [7, 7.1, 7.2]), ("two", [7, 8, second])]:
        hours = (0, 5, 10) if name == "one" else (0, None, 10)
        data = one_sheet(
            [VESSEL, *[[hour, value, 7] for hour, value in zip(hours, values, strict=True)]]
        )
        staged = _staged(client, previewing, name + ".xlsx", data)
        _promoted(client, previewing, staged, VESSEL_PROFILE, "UTC", run)
        _ingest()
    response = client.post(
        "/api/runs/compare",
        headers=previewing,
        json={
            "series_representation": "acquisition-v2",
            "run_ids": [run],
            "event_anchor_kind": None,
            "metrics": ["temperature"],
            "at_times": [{"metric_code": "temperature", "requested_hours": 10}],
        },
    )
    assert response.status_code == 200, response.text
    (clean,) = response.json()["series"]
    assert clean["summary"]["last"] == 7.2
    assert response.json()["at_time_results"][0]["value"] is None
    assert any(w["code"] == "import_gap" for w in response.json()["warnings"])


def test_tabbed_labview_with_header_and_disconnected_probe(previewing, client):
    data = b"LabVIEW Measurement\nSeparator\tTab\n***End_of_Header***\nX_Dimension\tTime\tTime\n***End_of_Header***\nX_Value\tpH\tTemp (C)\tComment\n0\t7\t37\tstart\n45\t-9999\t37.2\tprobe off\n"
    staged = _staged(client, previewing, "probe.lvm", data)
    layout = answer(propose(data), {})
    preview = _previewed(client, previewing, staged, layout, "UTC")
    ph = next(series for series in preview["series"] if series["channel"] == "pH")
    assert ph["last"]["time_hours"] == 0.0125
    assert ph["last"]["value"] is None
    assert preview["accounting"]["omissions"][0]["items"][-1]["text"] == "probe off"


def test_inspection_finds_vessels_beyond_the_display_sample(previewing, client):
    rows = [f"{hour},R1,7" for hour in range(2100)] + ["2100,R2,7.1"]
    data = ("Time (h),Vessel,pH\n" + "\n".join(rows)).encode()
    staged = _staged(client, previewing, "vessels.csv", data)
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=previewing).json()
    assert inspection["vessels"] == ["R1", "R2"]


def test_folder_csv_checks_the_last_reading_before_accepting_a_reader(previewing, client):
    headers = {**previewing, "Prefer": "return=representation"}
    for last, accepted in [("7.2", ["timeseries"]), ("broken", [])]:
        contents = f"Time (h),pH\n0,7.1\n1,{last}\n".encode()
        staged = _staged(client, previewing, "small.csv", contents)
        response = client.get(f"/api/source-files/{staged}/inspection", headers=headers)
        assert response.status_code == 200
        assert response.json().get("accepted_readers", []) == accepted
