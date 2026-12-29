"""Exports read under a layout profile, through the upload route, the worker and run data (#2030)."""

from __future__ import annotations

import json
import math
from datetime import datetime
from uuid import UUID

import pytest

from app.core.layout_profile.grammar import canonical_json, parse_profile
from app.db.database import SessionLocal
from app.models.domain import (
    AcquisitionSourceSegment,
    DataSource,
    MeasurementChannel,
    MetricMapping,
)
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import (
    CONTROLLER_GERMAN,
    HOURS,
    LONG_VESSELS,
    PREAMBLE_UNITS_ROW,
    document,
    labelled,
    stress_bytes,
    timestamp,
    value,
)
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    mapping_for,
    prepare_ingest_env,
    run_data_admission,
)
from tests.workbook_fixtures import ELAPSED, one_sheet, sheet_profile

pytestmark = pytest.mark.integration

GERMAN = "controller_semicolon_german.csv"
PREAMBLE = "preamble_units_row.csv"
LONG = "long_vessels_select.csv"
TEMP = "Temp (°C)"


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units({"temperature": "C", "ph": "pH", "do": "%"})
    return auth


def _upload(client, auth, run_id, data, layout, *, filename="export.csv", **form):
    fields = {"run_id": run_id, "timezone": "UTC", **form}
    if layout is not None:
        fields["layout_profile"] = layout if isinstance(layout, str) else json.dumps(layout)
    return client.post(
        "/api/upload",
        data=fields,
        files={"file": (filename, data, "text/csv")},
        headers=keyed({"Authorization": auth}),
    )


def _job(client, auth, job_id) -> dict:
    response = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return response.json()


def _run_worker(*, refusal: str | None = None) -> None:
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refusal is None:
            assert worker.run_once() is not None
        else:
            with pytest.raises(Exception, match=refusal):
                worker.run_once()


def _import(client, auth, run_id, name, layout, **form) -> dict:
    response = _upload(client, auth, run_id, stress_bytes(name), layout, **form)
    assert response.status_code == 202, response.text
    _run_worker()
    detail = _job(client, auth, response.json()["job_id"])
    assert detail["status"] == "completed", detail
    return detail


def _records(job_id: str) -> list[tuple]:
    with SessionLocal() as db:
        channels = (
            db.query(MeasurementChannel, MetricMapping.unit_symbol_raw)
            .join(
                MetricMapping,
                (MetricMapping.data_source_id == MeasurementChannel.data_source_id)
                & (MetricMapping.column_name == MeasurementChannel.column_name),
            )
            .filter(MeasurementChannel.ingestion_job_id == UUID(job_id))
            .all()
        )
        rows = []
        for channel, unit_raw in channels:
            timestamps = channel.ts_utc or [None] * channel.point_count
            for row_idx, val, ts in zip(channel.row_index, channel.value, timestamps, strict=True):
                rows.append(
                    (
                        row_idx,
                        channel.column_name,
                        None if math.isnan(val) else val,
                        unit_raw,
                        None if ts is None else ts.isoformat(),
                    )
                )
        return sorted(rows)


def _run_data(client, auth, run_id) -> dict:
    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2"},
        headers={"Authorization": auth},
    )
    assert response.status_code == 200, response.text
    return {
        variable["variable_name"]: (
            variable["unit"],
            [round(time, 6) for time in variable["times"]],
            variable["values"],
        )
        for variable in response.json()["variables"]
    }


def _descriptors(detail: dict) -> dict[str, dict]:
    with SessionLocal() as db:
        segments = (
            db.query(AcquisitionSourceSegment)
            .filter(AcquisitionSourceSegment.data_source_id == UUID(detail["data_source_id"]))
            .all()
        )
        return {
            segment.channel_key: segment.segment_metadata["channel_descriptor"]
            for segment in segments
        }


def _sources(run_id: str) -> list[DataSource]:
    with SessionLocal() as db:
        return db.query(DataSource).filter(DataSource.run_id == UUID(run_id)).all()


def test_a_semicolon_export_reads_its_decimal_commas_and_its_declared_german_dates(
    ingest_env, client
):
    run_id = create_run("profiled-german")

    detail = _import(
        client, ingest_env, run_id, GERMAN, CONTROLLER_GERMAN, timezone="Europe/Berlin"
    )

    instant = "2026-11-01T12:{}+00:00"
    assert _records(detail["id"]) == [
        (1, "DO (%)", 50.5, "%", instant.format("00:00")),
        (1, TEMP, 37.0, "°C", instant.format("00:00")),
        (1, "pH", 7.02, None, instant.format("00:00")),
        (2, "DO (%)", 49.8, "%", instant.format("00:30")),
        (2, TEMP, 37.1, "°C", instant.format("00:30")),
        (2, "pH", 7.01, None, instant.format("00:30")),
        (3, "DO (%)", 48.9, "%", instant.format("01:00")),
        (3, TEMP, 37.2, "°C", instant.format("01:00")),
    ]
    assert _run_data(client, ingest_env, run_id) == {
        "temperature": ("C", [0.0, 0.008333, 0.016667], [37.0, 37.1, 37.2]),
        "do": ("%", [0.0, 0.008333, 0.016667], [50.5, 49.8, 48.9]),
    }
    assert run_data_admission(client, ingest_env, run_id)[1] == [("ph", "reported_unit_missing", 2)]
    (source,) = _sources(run_id)
    assert (source.parser_version, source.timestamp_policy, source.interpretation_timezone) == (
        "fermplot_table_v2",
        "declared_format_v1",
        "Europe/Berlin",
    )
    assert source.interpretation_options == canonical_json(
        parse_profile(json.dumps(CONTROLLER_GERMAN))
    )


def test_a_preamble_and_a_units_row_are_skipped_and_the_units_read_from_their_row(
    ingest_env, client
):
    run_id = create_run("profiled-preamble")

    detail = _import(client, ingest_env, run_id, PREAMBLE, PREAMBLE_UNITS_ROW)

    assert _records(detail["id"]) == [
        (6, "DO", 50.0, "%", None),
        (6, "Temperature", 37.0, "°C", None),
        (7, "DO", None, "%", None),
        (7, "Temperature", 37.2, "°C", None),
        (8, "DO", 48.0, "%", None),
        (8, "Temperature", 37.4, "°C", None),
    ]
    assert _run_data(client, ingest_env, run_id) == {
        "temperature": ("C", [0.0, 0.5, 1.0], [37.0, 37.2, 37.4]),
        "do": ("%", [0.0, 1.0], [50.0, 48.0]),
    }
    assert (
        mapping_for(run_id, "DO").unit_symbol_raw,
        mapping_for(run_id, "DO").unit_resolution,
    ) == (
        "%",
        "resolved",
    )
    assert (
        detail["step_details"]["parse"]["total_rows"],
        detail["step_details"]["parse"]["rows_parsed"],
    ) == (
        9,
        6,
    )


def test_a_long_table_read_with_select_keeps_only_the_selected_vessel(ingest_env, client):
    run_id = create_run("profiled-long")

    detail = _import(client, ingest_env, run_id, LONG, LONG_VESSELS)

    assert _records(detail["id"]) == [
        (3, "Temp", 36.5, "°C", "2026-11-01T12:00:00+00:00"),
        (4, "DO", 55.0, "%", "2026-11-01T12:00:00+00:00"),
        (7, "Temp", 36.6, "°C", "2026-11-01T12:01:00+00:00"),
        (8, "DO", 54.0, "%", "2026-11-01T12:01:00+00:00"),
    ]
    assert _run_data(client, ingest_env, run_id) == {
        "temperature": ("C", [0.0, 0.016667], [36.5, 36.6]),
        "do": ("%", [0.0, 0.016667], [55.0, 54.0]),
    }
    assert _descriptors(detail) == {
        "Temp": {"header": "Value", "tag": "Temp", "unit": "°C"},
        "DO": {"header": "Value", "tag": "DO", "unit": "%"},
    }


def test_a_vessel_selected_by_its_column_labels_is_the_only_one_stored(ingest_env, client):
    run_id = create_run("profiled-labels")
    data = b"Time (h),pH,DO (%),Time R2 (h),pH R2\n0,7.0,50,0,6.8\n1,7.1,49,x,abc\n"
    find = ["Time (h)", "pH", "DO (%)", "Time R2 (h)", "pH R2"]
    columns = [HOURS, labelled("R1"), labelled("R1"), HOURS, labelled("R2", 3)]
    layout = document(find, columns, series="R1")

    response = _upload(client, ingest_env, run_id, data, layout)
    assert response.status_code == 202, response.text
    _run_worker()
    detail = _job(client, ingest_env, response.json()["job_id"])

    assert detail["status"] == "completed", detail
    assert _records(detail["id"]) == [
        (1, "DO (%)", 50.0, "%", None),
        (1, "pH", 7.0, None, None),
        (2, "DO (%)", 49.0, "%", None),
        (2, "pH", 7.1, None, None),
    ]
    assert set(_descriptors(detail)) == {"pH", "DO (%)"}
    (source,) = _sources(run_id)
    assert source.interpretation_options == canonical_json(parse_profile(json.dumps(layout)))


def test_reprocess_reads_the_stored_profile_into_the_same_records(ingest_env, client):
    run_id = create_run("profiled-reprocess")
    first = _import(client, ingest_env, run_id, LONG, LONG_VESSELS)
    records, plotted = _records(first["id"]), _run_data(client, ingest_env, run_id)

    response = client.post(
        f"/api/ingestions/{first['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    _run_worker()

    again = _job(client, ingest_env, response.json()["id"])
    assert again["status"] == "completed", again
    assert again["id"] != first["id"]
    assert _records(again["id"]) == records
    assert _run_data(client, ingest_env, run_id) == plotted


def test_the_same_bytes_under_a_changed_profile_on_the_same_run_conflict(ingest_env, client):
    run_id = create_run("profiled-reinterpret")
    data = stress_bytes(GERMAN)
    first = _import(client, ingest_env, run_id, GERMAN, CONTROLLER_GERMAN, timezone="Europe/Berlin")
    changed = {**CONTROLLER_GERMAN, "number": {"decimal": ",", "missing": ["-"]}}

    same = _upload(client, ingest_env, run_id, data, CONTROLLER_GERMAN, timezone="Europe/Berlin")
    other = _upload(client, ingest_env, run_id, data, changed, timezone="Europe/Berlin")

    assert same.status_code == 200, same.text
    assert same.json()["is_duplicate"] is True
    assert other.status_code == 409, other.text
    assert other.json()["detail"]["code"] == "source_interpretation_conflict"
    assert other.json()["detail"]["data_source_id"] == first["data_source_id"]
    assert len(_sources(run_id)) == 1


def test_a_plain_upload_still_refuses_a_german_date_that_a_profile_declares(ingest_env, client):
    run_id = create_run("profiled-plain-german")
    data = stress_bytes("timestamp_german.csv")

    plain = _upload(client, ingest_env, run_id, data, None, timezone="Europe/Berlin")
    assert plain.status_code == 202, plain.text
    _run_worker(refusal="ambiguous")
    refused = _job(client, ingest_env, plain.json()["job_id"])
    declared = document(
        ["timestamp", "Temperature (°C)"],
        [{"role": "time", "time": {"kind": "timestamp", "format": "dd.mm.yyyy hh:mm:ss"}}, value()],
    )
    read = _import(
        client, ingest_env, run_id, "timestamp_german.csv", declared, timezone="Europe/Berlin"
    )

    assert (refused["status"], refused["error_code"]) == (
        "dead_letter",
        "timestamp_locale_ambiguous",
    )
    assert [record[4] for record in _records(read["id"])] == [
        "2026-11-01T12:00:00+00:00",
        "2026-11-01T13:00:00+00:00",
    ]


def test_a_refused_cell_reaches_the_job_as_one_permanent_failure_naming_it(ingest_env, client):
    run_id = create_run("profiled-refused")
    data = stress_bytes(GERMAN).replace(b"37,1", b"37.1")

    response = _upload(
        client, ingest_env, run_id, data, CONTROLLER_GERMAN, timezone="Europe/Berlin"
    )
    assert response.status_code == 202, response.text
    _run_worker(refusal="is not a number")

    detail = _job(client, ingest_env, response.json()["job_id"])
    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        "value_not_numeric",
    )
    assert detail["safe_error_message"] == "Row 3, column 'Temp (°C)': '37.1' is not a number."
    assert detail["job_attempt"] == 1
    assert _records(detail["id"]) == []


def test_a_nul_character_past_the_sniffed_prefix_fails_the_job_once(ingest_env, client):
    run_id = create_run("profiled-nul")
    data = b"preamble\n" * 300 + b"t,Temperature\nh,C\x00\n0,37\n"
    layout = document(["t", "Temperature"], [HOURS, value()], units="row_below_header")

    response = _upload(client, ingest_env, run_id, data, layout)
    assert response.status_code == 202, response.text
    _run_worker(refusal="NUL character")

    detail = _job(client, ingest_env, response.json()["job_id"])
    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        "csv_parse_invalid",
    )
    assert detail["safe_error_message"] == "Row 302, column 'Temperature' holds a NUL character."


def test_an_escaped_nul_in_a_workbook_cell_fails_the_job_once(ingest_env, client):
    data = one_sheet([["Time (h)", "pH"], [0, "_x0000_"]])

    response = _upload(
        client,
        ingest_env,
        create_run("workbook-nul"),
        data,
        canonical_json(ELAPSED),
        filename="export.xlsx",
    )
    assert response.status_code == 202, response.text
    _run_worker(refusal="NUL character")

    detail = _job(client, ingest_env, response.json()["job_id"])
    assert (detail["status"], detail["error_code"], detail["job_attempt"]) == (
        "dead_letter",
        "layout_workbook_invalid",
        1,
    )
    assert detail["safe_error_message"] == (
        "Cell 'Vessel 1'!B2 holds a NUL character, which no stored text can."
    )


TIDY_TAB = document(["Time (h)", "T"], [HOURS, value()], delimiter="tab", units="none")


@pytest.mark.parametrize(
    ("layout", "form", "status", "code"),
    [
        ('{"grammar_version": 1}', {}, 422, "layout_profile_invalid"),
        ("x" * (512 * 1024 + 1), {}, 422, "layout_profile_invalid"),
        (TIDY_TAB, {"file_kind": "assay"}, 422, "layout_profile_invalid"),
        (
            {**TIDY_TAB, "header": {"find": ["Time (h)", "T\x00"]}},
            {},
            422,
            "layout_profile_invalid",
        ),
        (
            {**TIDY_TAB, "number": {"decimal": ".", "missing": ["n/a\x00"]}},
            {},
            422,
            "layout_profile_invalid",
        ),
    ],
)
def test_a_profile_that_cannot_be_read_is_refused_before_anything_is_stored(
    ingest_env, client, layout, form, status, code
):
    run_id = create_run("profiled-admission")

    response = _upload(client, ingest_env, run_id, b"Time (h)\tT\n0\t1\n", layout, **form)

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert _sources(run_id) == []


def test_a_tab_separated_file_needs_a_profile(ingest_env, client):
    run_id = create_run("profiled-tsv")
    data = b"Time (h)\tT\n0\t1\n1\t2\n"

    plain = _upload(client, ingest_env, run_id, data, None, filename="export.tsv")
    profiled = _upload(client, ingest_env, run_id, data, TIDY_TAB, filename="export.tsv")

    assert plain.status_code == 422, plain.text
    assert plain.json()["detail"]["code"] == "upload_csv_extension_unsupported"
    assert profiled.status_code == 202, profiled.text
    limits = client.get("/api/upload/limits", headers={"Authorization": ingest_env}).json()
    assert limits["accepted_extensions"] == [".csv"]
    assert limits["layout_profile_extensions"] == [".csv", ".tsv", ".txt", ".xlsx"]
    assert "text/tab-separated-values" in limits["layout_profile_media_types"]
    assert limits["layout_profile_max_bytes"] == 512 * 1024


PREAMBLE_LINES = [["Batch report"], *([f"Setpoint {line}", line / 2] for line in range(1, 35))]
WORKBOOK_HEADER = [
    ["Timestamp", TEMP, "DO (%)", "Offgas (%)", None],
    [None, None, None, "O2", "CO2"],
]
WORKBOOK_FIND = ["Timestamp", TEMP, "DO (%)", "Offgas (%) / O2", "Offgas (%) / CO2"]
WALL = datetime.fromisoformat


def test_a_workbook_under_a_preamble_and_a_merged_two_row_header_is_read_as_typed(
    ingest_env, client
):
    run_id = create_run("profiled-workbook")
    rows = [
        *PREAMBLE_LINES,
        *WORKBOOK_HEADER,
        [WALL("2026-03-29T01:00"), 37.0, 50.5, 20.9, 0.04],
        [WALL("2026-03-29T01:30"), 37.25, 49.75, 20.5, 0.4],
        [WALL("2026-03-29T03:00"), 37.5, 48.0, 19.75, 1.25],
    ]
    data = one_sheet(rows, merges=["A36:A37", "B36:B37", "C36:C37", "D36:E36"])
    layout = sheet_profile(WORKBOOK_FIND, [timestamp(), *[value()] * 4], header_rows=2)

    response = _upload(
        client,
        ingest_env,
        run_id,
        data,
        canonical_json(layout),
        filename="Run 7.xlsx",
        timezone="Europe/Berlin",
    )
    assert response.status_code == 202, response.text
    _run_worker()
    detail = _job(client, ingest_env, response.json()["job_id"])
    assert detail["status"] == "completed", detail

    instant = "2026-03-29T{}:00+00:00"
    readings = [
        (37, "00:00", [50.5, 37.0]),
        (38, "00:30", [49.75, 37.25]),
        (39, "01:00", [48.0, 37.5]),
    ]
    channels = [("DO (%)", "%"), (TEMP, "°C")]
    assert _records(detail["id"]) == [
        (row, name, number, unit, instant.format(clock))
        for row, clock, numbers in readings
        for (name, unit), number in zip(channels, numbers, strict=True)
    ]
    for offgas in ("Offgas (%) / O2", "Offgas (%) / CO2"):
        assert mapping_for(run_id, offgas).unit_symbol_raw == "%"
    assert _run_data(client, ingest_env, run_id) == {
        "do": ("%", [0.0, 0.5, 1.0], [50.5, 49.75, 48.0]),
        "temperature": ("C", [0.0, 0.5, 1.0], [37.0, 37.25, 37.5]),
    }
    assert _descriptors(detail)["Offgas (%) / CO2"] == {
        "header": "Offgas (%) / CO2",
        "tag": None,
        "unit": "%",
        "sheet": "Vessel 1",
        "column": "E",
    }
    (source,) = _sources(run_id)
    assert source.interpretation_options == canonical_json(layout)


TABLE = document(["Time (h)", "pH"], [HOURS, value()], units="none")
WORKBOOK = canonical_json(ELAPSED)


@pytest.mark.parametrize(
    ("filename", "layout", "code"),
    [
        ("export.xls", WORKBOOK, "layout_workbook_format_unsupported"),
        ("export.XLSM", None, "layout_workbook_format_unsupported"),
        ("export.xlsb", TABLE, "layout_workbook_format_unsupported"),
        ("export.xlsx", None, "layout_workbook_profile_required"),
        ("export.csv", WORKBOOK, "layout_container_mismatch"),
        ("export.xlsx", TABLE, "layout_container_mismatch"),
    ],
)
def test_a_workbook_name_its_profile_does_not_read_is_refused_before_anything_is_stored(
    ingest_env, client, filename, layout, code
):
    run_id = create_run("profiled-workbook-name")
    data = one_sheet([["Time (h)", "pH"], [0, 7.0]])

    response = _upload(client, ingest_env, run_id, data, layout, filename=filename)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code
    assert _sources(run_id) == []


def test_an_xlsx_name_over_bytes_that_are_not_a_zip_archive_is_refused(ingest_env, client):
    run_id = create_run("profiled-workbook-signature")

    response = _upload(
        client,
        ingest_env,
        run_id,
        b"Time (h),pH\n0,7\n",
        WORKBOOK,
        filename="export.xlsx",
    )

    assert response.status_code == 415, response.text
    assert _sources(run_id) == []
