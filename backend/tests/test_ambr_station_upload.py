"""An ambr250 station ZIP through the upload route, the worker and the run-data read (#1290)."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from app.core.ambr.options import channel_token, plan_interpretation
from app.db.database import SessionLocal
from app.models.channels import CHANNEL_VALUE_CONDITION_CODES, MeasurementChannel
from app.models.domain import (
    AcquisitionSourceSegment,
    DataSource,
    IngestionJob,
)
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    curated_codes,
    keyed,
    mapping_for,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent / "fixtures" / "ambr"
STATION = "B01"
TEMPERATURE_KEY = "Temperature (°C)"
PH_KEY = "pH (pH)"
DO_KEY = "DO (% air sat.)"
O2_FLOW_KEY = "Total O₂ flow (mL/min)"
TEMPERATURE = "01/Temperature ( deg C) 723D3D8724C9547CED46278DE940191323BD8CAE.all.csv"
PH = "01/pH (pH) 2622D5774C5568A15FF2F5CFC4E07FD0D67ED78D.all.csv"
DO = "01/DO (% air sat.) A3989317B910D16E95FF83D48979CF4B0286F75A.all.csv"
O2_FLOW = "01/Total O2 flow (mL per min) 80C5564376117D552313A2202A5898A383B6034A.all.csv"
TEMPERATURE_ROW_5 = b"2020-10-05T21:09:25.9086121,23.7000007629395\r\n"
CANONICAL_UNITS = {"temperature": "C", "ph": "pH", "do": "%"}


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(CANONICAL_UNITS)
    return auth


def _token(member: str, key: str) -> str:
    return channel_token(member, STATION, key)


def _member(member: str) -> bytes:
    return (FIXTURES / member.removeprefix("01/")).read_bytes()


def _upload(client, auth, zip_path, run_id, *, options=None, timezone="UTC"):
    data = {"file_kind": "ambr250_station", "run_id": run_id}
    if timezone is not None:
        data["timezone"] = timezone
    if options is not None:
        data["ambr_options"] = json.dumps(options)
    return client.post(
        "/api/upload",
        data=data,
        files={"file": ("station.zip", Path(zip_path).read_bytes(), "application/zip")},
        headers=keyed({"Authorization": auth}),
    )


def _run_worker() -> None:
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


def _job(client, auth, job_id) -> dict:
    response = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return response.json()


def _import(client, auth, zip_path, run_id, *, options=None) -> dict:
    response = _upload(client, auth, zip_path, run_id, options=options)
    assert response.status_code == 202, response.text
    _run_worker()
    detail = _job(client, auth, response.json()["job_id"])
    assert detail["status"] == "completed", detail
    return detail


def _run_data(client, auth, run_id) -> dict:
    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "max_points": 10_000},
        headers={"Authorization": auth},
    )
    assert response.status_code == 200, response.text
    return {variable["variable_name"]: variable for variable in response.json()["variables"]}


def _channel(data_source_id: str, column_name: str) -> MeasurementChannel | None:
    with SessionLocal() as db:
        return (
            db.query(MeasurementChannel)
            .filter(
                MeasurementChannel.data_source_id == UUID(data_source_id),
                MeasurementChannel.column_name == column_name,
            )
            .one_or_none()
        )


def _value_conditions(channel: MeasurementChannel) -> list[str]:
    if channel.value_condition is None:
        return ["finite"] * channel.point_count
    return [CHANNEL_VALUE_CONDITION_CODES[code] for code in channel.value_condition]


def _sources(run_id: str) -> list[DataSource]:
    with SessionLocal() as db:
        return db.query(DataSource).filter(DataSource.run_id == UUID(run_id)).all()


def test_the_default_channels_import_and_temperature_plots_under_its_metric_name(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-default")

    detail = _import(client, ingest_env, ambr_station_zip(), run_id)

    temperature = mapping_for(run_id, _token(TEMPERATURE, TEMPERATURE_KEY))
    assert (temperature.unit_symbol_raw, temperature.unit_resolution) == ("°C", "resolved")
    assert {
        key: mapping_for(run_id, _token(member, key)).unit_resolution
        for member, key in ((PH, PH_KEY), (DO, DO_KEY))
    } == {PH_KEY: "resolved", DO_KEY: "explicit_unresolved"}
    assert curated_codes(run_id) == {"temperature", "ph"}

    plotted = _run_data(client, ingest_env, run_id)
    assert set(plotted) == {"temperature", "ph"}
    assert plotted["temperature"]["variable_display_name"] == "Temperature"
    assert plotted["temperature"]["original_point_count"] == 298

    temperature_channel = _channel(detail["data_source_id"], _token(TEMPERATURE, TEMPERATURE_KEY))
    assert temperature_channel is not None
    assert temperature_channel.row_index[0] == 0
    assert math.isnan(temperature_channel.value[0])
    assert _value_conditions(temperature_channel)[0] == "nan"
    ph_channel = _channel(detail["data_source_id"], _token(PH, PH_KEY))
    assert ph_channel is not None
    assert ph_channel.row_index[0] == 0
    assert math.isnan(ph_channel.value[0])
    assert _value_conditions(ph_channel)[0] == "nan"


def test_every_segment_carries_the_descriptor_of_its_member(ingest_env, client, ambr_station_zip):
    run_id = create_run("ambr-segments")

    detail = _import(client, ingest_env, ambr_station_zip(), run_id)

    with SessionLocal() as db:
        source = db.get_one(DataSource, UUID(detail["data_source_id"]))
        members = json.loads(source.interpretation_options)["members"]
        segments = (
            db.query(AcquisitionSourceSegment)
            .filter(AcquisitionSourceSegment.data_source_id == source.id)
            .all()
        )
    assert {
        segment.channel_key: segment.segment_metadata["channel_descriptor"] for segment in segments
    } == {_token(member["path"], member["variable_key"]): member for member in members}
    assert sorted(member["variable_key"] for member in members) == [
        DO_KEY,
        TEMPERATURE_KEY,
        PH_KEY,
    ]


def test_do_curates_once_its_unit_is_confirmed_and_the_source_reprocessed(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-confirm-units")
    detail = _import(client, ingest_env, ambr_station_zip(), run_id)

    mapping = mapping_for(run_id, _token(DO, DO_KEY))
    response = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        json={"unit_symbol": "%", "confirm": True},
        headers=keyed({"Authorization": ingest_env}),
    )
    assert response.status_code == 200, response.text

    response = client.post(
        f"/api/ingestions/{detail['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    _run_worker()

    assert curated_codes(run_id) == {"temperature", "ph", "do"}
    assert set(_run_data(client, ingest_env, run_id)) == {"temperature", "ph", "do"}


def test_a_setpoint_channel_is_refused_before_anything_is_stored(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-setpoint")

    response = _upload(
        client,
        ingest_env,
        ambr_station_zip(),
        run_id,
        options={"channels": [TEMPERATURE_KEY, "Temperature_SP (°C)"]},
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "ambr_channel_setpoint"
    assert detail["refused_channels"] == [
        {"variable_key": "Temperature_SP (°C)", "code": "ambr_channel_setpoint"}
    ]
    assert _sources(run_id) == []


def test_an_interval_keeps_its_start_row_drops_its_end_row_and_counts_each_row_once(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-interval")
    start, end = "2020-10-05T21:09:05.6340361", "2020-10-05T21:12:09.5919100"

    detail = _import(
        client,
        ingest_env,
        ambr_station_zip(),
        run_id,
        options={"channels": [TEMPERATURE_KEY], "interval": {"start": start, "end": end}},
    )

    parse = detail["step_details"]["parse"]
    (variable,) = parse["variables"]
    assert (variable["point_count"], variable["interval_excluded"]) == (5, 295)
    assert parse["total_rows"] == variable["point_count"] + variable["interval_excluded"]
    kept = _channel(detail["data_source_id"], _token(TEMPERATURE, TEMPERATURE_KEY))
    assert kept is not None
    assert kept.ts_utc == [
        datetime(2020, 10, 5, 21, 9, 5, 634036, tzinfo=UTC),
        datetime(2020, 10, 5, 21, 9, 15, 759636, tzinfo=UTC),
        datetime(2020, 10, 5, 21, 9, 25, 908612, tzinfo=UTC),
        datetime(2020, 10, 5, 21, 9, 36, 35391, tzinfo=UTC),
        datetime(2020, 10, 5, 21, 9, 46, 162304, tzinfo=UTC),
    ]


def test_the_same_zip_and_options_on_the_same_run_is_a_no_op(ingest_env, client, ambr_station_zip):
    run_id = create_run("ambr-duplicate")
    station = ambr_station_zip()
    options = {"channels": [TEMPERATURE_KEY]}
    detail = _import(client, ingest_env, station, run_id, options=options)

    again = _upload(client, ingest_env, station, run_id, options=options)

    assert again.status_code == 200, again.text
    assert again.json()["is_duplicate"] is True
    assert again.json()["data_source_id"] == detail["data_source_id"]
    assert len(_sources(run_id)) == 1
    with SessionLocal() as db:
        assert (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == UUID(detail["data_source_id"]))
            .count()
            == 1
        )


def test_other_channels_for_the_same_zip_on_the_same_run_conflict(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-reinterpret")
    station = ambr_station_zip()
    detail = _import(client, ingest_env, station, run_id)

    response = _upload(client, ingest_env, station, run_id, options={"channels": [TEMPERATURE_KEY]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "source_interpretation_conflict"
    assert response.json()["detail"]["data_source_id"] == detail["data_source_id"]
    (source,) = _sources(run_id)
    assert (
        source.interpretation_fingerprint
        != plan_interpretation(station, "UTC", [TEMPERATURE_KEY]).fingerprint
    )


def test_total_o2_flow_keeps_its_catalog_unit_verbatim_and_stays_unmapped(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-o2-flow")
    token = _token(O2_FLOW, O2_FLOW_KEY)

    detail = _import(
        client,
        ingest_env,
        ambr_station_zip(),
        run_id,
        options={"channels": [O2_FLOW_KEY, TEMPERATURE_KEY]},
    )

    mapping = mapping_for(run_id, token)
    assert (
        mapping.measurement_type_id,
        mapping.unit_symbol_raw,
        mapping.unit_resolution,
    ) == (None, "mL/min", "explicit_unresolved")
    assert curated_codes(run_id) == {"temperature"}
    assert _channel(detail["data_source_id"], token) is None
    parsed = {
        variable["variable_key"]: variable
        for variable in detail["step_details"]["parse"]["variables"]
    }
    assert parsed[O2_FLOW_KEY]["point_count"] == 300


def test_a_channel_matching_no_metric_is_named_by_its_variable_key_in_the_failure(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-o2-flow-only")
    response = _upload(
        client, ingest_env, ambr_station_zip(), run_id, options={"channels": [O2_FLOW_KEY]}
    )
    assert response.status_code == 202, response.text

    _run_worker()

    detail = _job(client, ingest_env, response.json()["job_id"])
    assert detail["status"] == "dead_letter"
    assert detail["error_code"] == "no_columns_matched_metric_catalog"
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(response.json()["job_id"]))
        assert job.error_message == (
            "No ambr250 channels matched the metric catalog; 0 of 300 rows normalized. "
            "Unmatched channels: Total O₂ flow (mL/min)"
        )


def test_a_nan_between_readings_breaks_the_plotted_line(ingest_env, client, ambr_station_zip):
    run_id = create_run("ambr-nan-break")
    temperature = _member(TEMPERATURE).replace(
        TEMPERATURE_ROW_5, b"2020-10-05T21:09:25.9086121,NaN\r\n", 1
    )

    detail = _import(
        client,
        ingest_env,
        ambr_station_zip({TEMPERATURE: temperature}),
        run_id,
        options={"channels": [TEMPERATURE_KEY]},
    )

    channel = _channel(detail["data_source_id"], _token(TEMPERATURE, TEMPERATURE_KEY))
    assert channel is not None
    assert _value_conditions(channel)[:6] == [
        "nan",
        "nan",
        "finite",
        "finite",
        "finite",
        "nan",
    ]
    variable = _run_data(client, ingest_env, run_id)["temperature"]
    assert variable["original_point_count"] == 297
    assert [index for index, reason in variable["breaks"] if reason == "source_unavailable"] == [2]
    assert variable["terminal_gap_reason"] is None


def test_a_station_upload_without_a_timezone_is_refused(ingest_env, client, ambr_station_zip):
    run_id = create_run("ambr-no-timezone")

    response = _upload(client, ingest_env, ambr_station_zip(), run_id, timezone=None)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "ambr_timezone_required"
    assert _sources(run_id) == []


def test_a_station_upload_that_is_not_a_zip_is_refused(ingest_env, client, tmp_path):
    run_id = create_run("ambr-not-a-zip")
    not_a_zip = tmp_path / "station.zip"
    not_a_zip.write_text("Time (h),OD 600\n0,0.10\n")

    response = _upload(client, ingest_env, not_a_zip, run_id)

    assert response.status_code == 415, response.text
    assert _sources(run_id) == []


def test_a_value_token_that_is_not_a_number_fails_once_without_a_retry(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-bad-value")
    temperature = _member(TEMPERATURE).replace(
        TEMPERATURE_ROW_5, b"2020-10-05T21:09:25.9086121,2x2\r\n", 1
    )
    response = _upload(
        client,
        ingest_env,
        ambr_station_zip({TEMPERATURE: temperature}),
        run_id,
        options={"channels": [TEMPERATURE_KEY]},
    )
    assert response.status_code == 202, response.text

    with SessionLocal() as db:
        with pytest.raises(Exception, match="is not a number"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    detail = _job(client, ingest_env, response.json()["job_id"])
    assert detail["status"] == "dead_letter"
    assert detail["failure_kind"] == "permanent"
    assert detail["error_code"] == "ambr_value_invalid"
    assert detail["job_attempt"] == 1
    assert detail["safe_error_message"] == (
        "A history file has a value that is not a number, NaN, Infinity or empty."
    )
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is None


def test_a_history_line_that_is_not_utf8_fails_the_job_naming_the_member(
    ingest_env, client, ambr_station_zip
):
    run_id = create_run("ambr-not-utf8")
    line = TEMPERATURE_ROW_5
    temperature = _member(TEMPERATURE)
    offset = temperature.index(line) + len(line) - 3
    response = _upload(
        client,
        ingest_env,
        ambr_station_zip({TEMPERATURE: temperature.replace(line, line[:-3] + b"\xff\r\n", 1)}),
        run_id,
        options={"channels": [TEMPERATURE_KEY]},
    )
    assert response.status_code == 202, response.text

    with SessionLocal() as db:
        with pytest.raises(Exception, match="is not UTF-8 text"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    job_id = response.json()["job_id"]
    detail = _job(client, ingest_env, job_id)
    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        "ambr_history_invalid",
    )
    with SessionLocal() as db:
        context = db.get_one(IngestionJob, UUID(job_id)).error_detail
        stored = (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.ingestion_job_id == UUID(job_id))
            .count()
        )
    assert (context["member"], context["offset"], stored) == (TEMPERATURE, offset, 0)
