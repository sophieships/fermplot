import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.kernel.refusals import Refusal
from app.models.domain import AssayResult, AuditAction, AuditLog, Run, RunEvent, TargetType, Vessel
from app.schemas.runs import RunComparisonRequest
from app.services import excel, excel_selection, measurement_channels
from app.services.excel import ExcelData
from app.services.excel_selection import collect_excel
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import author_response, compute_responses
from tests.artifact_fixtures import series_study as series_study
from tests.response_fixtures import _experiment_with_runs, _put_responses, _spec
from tests.run_export_fixtures import export_run as export_run
from tests.treatment_comparison_fixtures import TITER_VALUES
from tests.treatment_comparison_fixtures import grouped_study as grouped_study
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, create_run
from tests.unit_resolution_support import ingest_auth as ingest_auth

pytestmark = pytest.mark.integration


def _workbook(fixture, selection=None, *, omit_scale=None):
    with closing(sqlite3.connect("")) as spool:
        data = ExcelData(spool, "test")
        collect_excel(
            data, fixture.db, fixture.actor, selection or [fixture.run.id], omit_scale=omit_scale
        )
        path = data.save()
        try:
            return load_workbook(path)
        finally:
            path.unlink()


def test_run_workbook_preserves_unavailable_and_repeated_readings(export_run):
    export_run.run.name = "=SUM(A1:A2)"
    export_run.channel([0, 1, 1], [3.5, -4, 6])
    export_run.channel([2], [11], code="ph", reason="reported_unit_missing")
    export_run.assay(export_run.sample(sample_time_hours=1, sample_code="@tube"), value_numeric=4.2)
    book = _workbook(export_run)
    assert book["Summary"]["A2"].data_type == "s"
    assert book["Summary"]["A2"].value == "=SUM(A1:A2)"
    assert book["Summary"]["F2"].value.isoformat() == "2026-08-16T09:00:00"
    assert all(sheet.freeze_panes == "A2" for sheet in book)
    headers, *rows = book["Online wide"].values
    od = next(i for i, h in enumerate(headers) if "od_600" in h)
    assert [(r[1], r[3], r[od]) for r in rows] == [
        (0, 1, 3.5),
        (1, 1, -4),
        (1, 2, 6),
        (2, 1, None),
    ]
    assert book["Online tidy"]["J5"].value == "reported_unit_missing"
    assert book["Offline tidy"]["I2"].value == "@tube"
    assert book["Offline wide"]["F2"].value == 4.2


def test_series_stay_in_their_own_columns_in_runs_and_comparisons(export_run):
    export_run.channel([0, 2], [10, 7], column="Probe A")
    export_run.channel([0, 1, 2], [12, 11, 9], column="Probe B")
    comparison = RunComparisonRequest(
        series_representation="acquisition-v2",
        event_anchor_kind=None,
        run_ids=[str(export_run.run.id)],
    )
    for selection in (None, comparison):
        book = _workbook(export_run, selection)
        headers, *rows = book["Online wide"].values
        assert len(set(headers[4:])) == 2
        assert all("AU" in label for label in headers[4:])
        assert any("Probe A" in label for label in headers[4:])
        assert any("Probe B" in label for label in headers[4:])
        assert {tuple(column) for column in list(zip(*rows, strict=True))[4:]} == {
            (10, None, 7),
            (12, 11, 9),
        }


def test_excel_equipment_columns_use_the_saved_run_window_in_both_downloads(export_run):
    vessel = Vessel(
        workspace_id=export_run.run.workspace_id,
        name="Bench vessel",
        total_volume_l=3,
        tank_diameter_m=0.13,
        impeller_type="rushton_turbine",
        impeller_count=2,
        impeller_diameter_m=0.06,
        power_number=5,
        power_number_origin="vendor_sheet",
        power_number_reference="Vendor sheet, p. 2",
        baffle_count=4,
        sparger_type="ring",
    )
    export_run.add(vessel)
    export_run.run.vessel_id = vessel.id
    export_run.channel([0, 1, 4, 5], [400, 800, 800, 0], code="agitation", unit="RPM")
    assert "Equipment start (h)" not in next(_workbook(export_run)["Summary"].values)
    export_run.run.scale_window = {
        "start_hours": 0,
        "end_hours": 4,
        "volume_l": 2,
        "viscosity_cp": 3,
    }
    export_run.db.flush()
    comparison = RunComparisonRequest(
        series_representation="acquisition-v2",
        event_anchor_kind=None,
        run_ids=[str(export_run.run.id)],
    )
    for selection in (None, comparison):
        book = _workbook(export_run, selection, omit_scale=["tip_speed"])
        header, values = book["Summary"].values
        row = dict(zip(header, values, strict=True))
        assert "Tip speed (m/s)" not in row
        assert row["Equipment end (h)"] == 4
        assert row["Reynolds number"] == pytest.approx(15000)
        assert "Water density 1,000 kg/m³" in row["Equipment assumptions"]
        assert (
            "Independent impellers × 2 · Np 5 · Vendor sheet, p. 2" in row["Equipment assumptions"]
        )
        assert row["Ungassed power per volume (W/m³)"] == pytest.approx(8208)
        assert row["Gas flow per volume (vvm)"] == "Airflow missing"
        assert "8,000" in row["Equipment warning"]


def test_censoring_and_bad_readings_are_not_presented_as_measurements(export_run):
    export_run.assay(
        export_run.sample(sample_time_hours=1), value_numeric=0.5, censoring="left", method="HPLC"
    )
    export_run.channel([0], [23], quality="bad")
    book = _workbook(export_run)
    assert list(book["Offline tidy"].values)[1][-4:-1] == (0.5, "g/L", "left")
    assert "HPLC" in book["Offline wide"]["F1"].value
    assert book["Offline wide"]["F2"].value == "<0.5"
    assert list(book["Online tidy"].values)[1][6:8] == (23, "bad")
    assert book["Online wide"].max_row == 1
    assert ("Online wide · bad readings omitted", 1) in [r[:2] for r in book["About"].values]


def test_clock_only_samples_are_not_aligned_on_missing_hours(export_run):
    for year in (1899, 2026):
        sample = export_run.sample(
            sample_code=str(year), sample_ts_utc=datetime(year, 1, 1, tzinfo=UTC)
        )
        export_run.assay(sample, value_numeric=year)
    export_run.add(
        RunEvent(run_id=export_run.run.id, event_type="feed", event_ts_raw="after lunch")
    )
    book = _workbook(export_run)
    assert book["Events"]["F2"].value == "after lunch"
    _, first, last = book["Offline wide"].values
    assert first[2] == "1899-01-01T00:00:00+00:00"
    assert last[2].isoformat() == "2026-01-01T00:00:00"
    assert first[5:] == (1899, None)
    assert last[5:] == (None, 2026)


def test_every_reading_survives_sheet_continuation(export_run, monkeypatch):
    export_run.channel(range(7), [1, 2, 0, 4, 5, 6, 7])
    monkeypatch.setattr(excel, "MAX_ROWS", 4)
    book = _workbook(export_run)
    for title, index in [("Online tidy", 6), ("Online wide", 4)]:
        sheets = [book[name] for name in (title, f"{title} 2", f"{title} 3")]
        assert [row[index] for sheet in sheets for row in list(sheet.values)[1:]] == [
            1,
            2,
            0,
            4,
            5,
            6,
            7,
        ]
    assert "Online tidy 2" in book["About"]["B2"].value


def test_wide_only_keeps_every_aligned_value_with_its_column(export_run, monkeypatch):
    monkeypatch.setattr(excel_selection, "MAX_TIDY_ONLINE", 3)
    export_run.channel([0, 0.5, 1], [3, 0, -2], column="Probe A")
    export_run.channel([0, 0.5, 1], [4, 7, 6], column="Probe B", quality="suspect")
    headers, *rows = _workbook(export_run)["Online wide"].values
    a, b = [
        next(i for i, label in enumerate(headers) if probe in label)
        for probe in ("Probe A", "Probe B")
    ]
    assert [(row[1], row[3], row[a], row[b]) for row in rows] == [
        (0, 1, 3, 4),
        (0.5, 1, 0, 7),
        (1, 1, -2, 6),
    ]


def test_wide_only_keeps_a_repeat_across_channel_chunks(export_run, monkeypatch):
    monkeypatch.setattr(excel_selection, "MAX_TIDY_ONLINE", 2)
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", 2)
    export_run.channel([0, 1, 1, 2], [12, 13, 15, 19])
    _, *rows = _workbook(export_run)["Online wide"].values
    assert [(row[1], row[3], row[4]) for row in rows] == [
        (0, 1, 12),
        (1, 1, 13),
        (1, 2, 15),
        (2, 1, 19),
    ]


def test_downsampled_comparison_identifies_original_count(export_run):
    export_run.channel(range(25), range(25))
    request = RunComparisonRequest(
        series_representation="acquisition-v2",
        event_anchor_kind=None,
        run_ids=[str(export_run.run.id)],
        max_points_per_series=10,
    )
    book = _workbook(export_run, request)
    rows = list(book["Online tidy"].values)[1:]
    assert 0 < len(rows) <= 10
    assert (rows[-1][2], rows[-1][6], *rows[-1][12:14]) == ("AU", 24, "downsampled", 25)


def test_reading_limit_counts_both_online_and_offline(export_run, monkeypatch):
    export_run.channel([0, 1])
    export_run.assay(export_run.sample(sample_time_hours=2), value_numeric=4)
    monkeypatch.setattr(excel_selection, "MAX_READINGS", 2)
    with pytest.raises(Refusal, match="2 readings.*CSV"):
        _workbook(export_run)


def test_workbook_selection_requires_every_run(client, ingest_auth):
    ids = [create_run("+One"), create_run("-Two")]
    headers = {"Authorization": ingest_auth}
    url = "/api/runs/export.xlsx"
    assert client.post(url, json=[*ids, str(uuid4())], headers=headers).status_code == 404
    for selection in [ids, {"series_representation": "acquisition-v2", "run_ids": ids}]:
        response = client.post(
            url, params={"omit_scale": ["tip_speed", "vvm"]}, json=selection, headers=headers
        )
        assert response.status_code == 200, response.text
        book = load_workbook(BytesIO(response.content))
        assert [row[0] for row in list(book["Summary"].values)[1:]] == ["+One", "-Two"]
    with SessionLocal() as db:
        records = db.scalars(
            select(AuditLog).where(
                AuditLog.workspace_id == INGEST_WORKSPACE_ID,
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.WORKSPACE,
            )
        )
        assert sorted(
            row.after_json["filename"]
            for row in records
            if row.after_json is not None
            and row.after_json.get("run_ids") == ids
            and row.after_json.get("omit_scale") == ["tip_speed", "vvm"]
        ) == ["fermplot-comparison.xlsx", "fermplot-runs.xlsx"]


def test_text_assay_is_preserved(export_run):
    export_run.assay(export_run.sample(sample_time_hours=2), value_text="Negative", resolved=False)
    book = _workbook(export_run)
    assert list(book["Offline tidy"].values)[1][-1] == "Negative"
    assert book["Offline wide"]["F2"].value == "Negative"


def _comparison_book(study, **options):
    response = study.client.post(
        "/api/runs/export.xlsx",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": list(map(str, study.run_ids)),
            "event_anchor_kind": None,
            **options,
        },
    )
    assert response.status_code == 200, response.text
    return load_workbook(BytesIO(response.content))


def test_absolute_comparison_includes_both_clocks(series_study):
    book = _comparison_book(series_study, alignment="absolute")
    row = list(book["Online tidy"].values)[3]
    assert (row[2], row[4], row[6], row[11].isoformat()) == (
        "g/L-report",
        1,
        3,
        "2026-01-01T01:00:00",
    )


@pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True)
def test_treatment_membership_and_curve_source(grouped_study):
    with Session(grouped_study.engine) as db:
        for result in db.scalars(
            select(AssayResult).where(AssayResult.run_id.in_(grouped_study.run_ids[:2]))
        ):
            result.method = "HPLC" if result.run_id == grouped_study.run_ids[0] else "Kit"
        db.commit()
    book = _comparison_book(
        grouped_study,
        group_by="treatment",
        at_times=[{"metric_code": "synthetic_artifact_titer", "requested_hours": 1}],
    )
    headers, *summary = book["Summary"].values
    groups = [row[headers.index("Treatment")] for row in summary]
    assert groups[0] == groups[1] != groups[2] == groups[3]
    assert book["Online tidy"]["O2"].value == groups[0]
    assert book["Offline tidy"]["O2"].value == groups[0]
    headings, *curves = book["Treatments"].values
    assert {row[1] for row in curves} == {"timeseries", "assay"}
    assert headings[4:7] == ("Method", "Basis", "Metric version")
    assert {
        (row[4], row[9])
        for row in curves
        if row[2] == "glucose" and row[7] == 0 and row[9] is not None
    } == {("HPLC", 10), ("Kit", 12)}
    assert all(
        any(row[0] == f"At time · {group} · mean" for row in book["About"].values)
        for group in set(groups)
    )


def test_one_response_value_and_status_across_freshness_states(series_study, tmp_path):
    study = series_study
    author_response(study, tmp_path)
    compute_responses(study, tmp_path, study.run_ids[:1])
    response = study.client.get(
        f"/api/experiments/{study.experiment_id}/export?representation=matrix&format=xlsx"
    )
    assert response.status_code == 200, response.text
    book = load_workbook(BytesIO(response.content))
    headers, *rows = book["Summary"].values
    assert [h for h in headers if h.startswith("Response")] == [
        "Response · Mean (g/L-report)",
        "Response · Mean (g/L-report) · status",
    ]
    assert {row[-2] for row in rows} == {None, 3}
    assert "uncomputed" in {row[-1] for row in rows}
    assert any(row[1] == "sample_mean:v1" for row in book["About"].values)


def test_one_run_from_large_experiment(series_study):
    with Session(series_study.engine) as db:
        run = db.get_one(Run, series_study.run_ids[0])
        assert run.experiment_id == series_study.experiment_id
        db.add_all(
            Run(
                workspace_id=run.workspace_id,
                experiment_id=run.experiment_id,
                name=f"Other {i}",
                status="completed",
            )
            for i in range(500)
        )
        db.commit()
    response = series_study.client.post(
        "/api/runs/export.xlsx", json=[str(series_study.run_ids[0])]
    )
    assert response.status_code == 200, response.text
    assert load_workbook(BytesIO(response.content))["Summary"].max_row == 2


def test_source_relative_files_have_distinct_time_axes(export_run):
    export_run.run.origin_ts_utc = None
    export_run.run.origin_kind = None
    for column in ("A", "B"):
        export_run.channel([0], column=column, coordinate_frame="source_relative")
    book = _workbook(export_run)
    _, a, b = book["Online wide"].values
    assert a[0].startswith("Source relative") and a[0] != b[0]
    assert a[1] == b[1] == 0


def test_long_event_note_continues_on_about(export_run):
    export_run.add(RunEvent(run_id=export_run.run.id, event_type="feed", description="x" * 40000))
    book = _workbook(export_run)
    assert "About" in book["Events"]["D2"].value
    assert (
        sum(
            row[1].count("x")
            for row in book["About"].values
            if row[0] == "Events row 2 · Description"
        )
        == 40000
    )


def test_derived_clock_does_not_anchor_elapsed_file(export_run):
    export_run.run.origin_kind = "derived"
    export_run.channel([1], [8], column="Clock")
    export_run.channel([1], [7], column="Elapsed", coordinate_frame="source_relative")
    comparison = RunComparisonRequest(
        series_representation="acquisition-v2",
        event_anchor_kind=None,
        run_ids=[str(export_run.run.id)],
    )
    for selection in (None, comparison):
        _, clock, elapsed = _workbook(export_run, selection)["Online wide"].values
        assert clock[0] == "Run relative" and elapsed[0].startswith("Source relative")
        assert clock[1] == elapsed[1] == 1
        assert {v for v in clock[4:] if v is not None} == {8}
        assert {v for v in elapsed[4:] if v is not None} == {7}


def test_different_samples_at_same_hour_are_not_paired(export_run):
    for code, method, value in [("A", "HPLC", 4), ("B", "Kit", 8)]:
        sample = export_run.sample(sample_code=code, sample_time_hours=1)
        export_run.assay(sample, value_numeric=value, method=method, repeat_ordinal=2)
    comparison = RunComparisonRequest(
        series_representation="acquisition-v2",
        event_anchor_kind=None,
        run_ids=[str(export_run.run.id)],
    )
    for selection in (None, comparison):
        book = _workbook(export_run, selection)
        _, *rows = book["Offline wide"].values
        assert {(row[4], tuple(v for v in row[5:] if v is not None)) for row in rows} == {
            ("A", (4,)),
            ("B", (8,)),
        }
        assert {(r[8], r[16]) for r in list(book["Offline tidy"].values)[1:]} == {
            ("A", 2),
            ("B", 2),
        }


@pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True)
def test_large_download_keeps_all_but_online_tidy_and_reports_the_omission(
    grouped_study, monkeypatch
):
    monkeypatch.setattr(excel_selection, "MAX_TIDY_ONLINE", 10)
    response = grouped_study.client.post(
        "/api/runs/export.xlsx", json=list(map(str, grouped_study.run_ids))
    )
    assert response.status_code == 200, response.text
    notice = response.headers["X-Export-Notice"]
    assert "Online tidy" in notice and "timeseries.csv" in notice
    book = load_workbook(BytesIO(response.content))
    assert ("Online tidy", notice) in [r[:2] for r in book["About"].values]
    assert "Online tidy" not in book.sheetnames
    assert book["Online wide"].max_row == 4
    assert book["Offline tidy"].max_row == 6
    assert book["Offline wide"].max_row == 5


def test_excel_audit_failure_removes_temporary_file(
    client, ingest_auth, rejecting_audit, tmp_path, monkeypatch
):
    run = create_run("Audit failure")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(DBAPIError, match="forced audit failure"):
        client.post("/api/runs/export.xlsx", json=[run], headers={"Authorization": ingest_auth})
    assert not list(tmp_path.glob("*.xlsx"))


def test_response_labels_and_run_names_are_unambiguous_across_experiments(artifact_study):
    study = artifact_study
    other, run_ids, _ = _experiment_with_runs(study.client, study.engine, runs=1)
    result = _put_responses(
        study.client,
        other,
        {
            "responses": [
                {
                    "label": "Mean",
                    "position": 1,
                    "is_primary": True,
                    "objective": "maximize",
                    "spec": _spec(study.catalogue, "max:v1"),
                }
            ]
        },
    )
    assert result.status_code == 200, result.text
    with Session(study.engine) as db:
        db.get_one(Run, run_ids[0]).name = "Artifact run 0"
        db.commit()
    response = study.client.post(
        "/api/runs/export.xlsx", json=[str(study.run_ids[0]), str(run_ids[0])]
    )
    assert response.status_code == 200, response.text
    book = load_workbook(BytesIO(response.content))
    headers, first, last = book["Summary"].values
    assert first[0] != last[0]
    assert any(str(study.experiment_id) in h and h.startswith("Response · Mean") for h in headers)
    assert any(str(other) in h and h.startswith("Response · Mean") for h in headers)
    assert any(first[0] in r[0] and "window" in r[0] for r in book["About"].values)
