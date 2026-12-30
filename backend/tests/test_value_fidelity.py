"""Assertions for the shared value-fidelity ingestion and observation path."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import UTC, datetime
from fractions import Fraction
from zoneinfo import ZoneInfo

import pytest

from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.value_fidelity_oracle import (
    FILE_SPECS,
    FIXTURE_DIR,
    decode_assay_groups,
    decode_variable,
    observe_file,
    stable_json,
    with_stable_identities,
)

pytestmark = pytest.mark.core

EXPECTED = json.loads((FIXTURE_DIR / "expected.json").read_text(encoding="utf-8"))["files"]


def _row_key(filename: str, row: dict[str, object]) -> tuple[str, str, int]:
    return filename, str(row["variable"]), int(row["row_index"])


def _keyed_rows(
    filename: str, rows: list[dict[str, object]]
) -> dict[tuple[str, str, int], dict[str, object]]:
    return {_row_key(filename, row): row for row in rows}


def _assert_matches_fixture(filename: str, observed: dict[str, object]) -> None:
    actual = stable_json(with_stable_identities(observed))
    assert actual.splitlines() == stable_json(EXPECTED[filename]).splitlines()


def _assert_source_values(filename: str, rows: list[dict[str, object]]) -> None:
    """Derive every stored value from its source cell without the ingestion code."""
    with (FIXTURE_DIR / filename).open(newline="", encoding="utf-8") as source:
        source_rows = list(csv.DictReader(source))
    cells = {
        (filename, column, index): Fraction(cell)
        for index, row in enumerate(source_rows)
        for column, cell in row.items()
        if cell not in {"", "nan"} and not column.startswith("Time")
    }
    assert {
        key: (row["source_value"], row["value_numeric"])
        for key, row in _keyed_rows(filename, rows).items()
    } == {
        key: (
            float(cell),
            float((cell - 32) * Fraction(5, 9)) if key[1] == "Temperature (°F)" else float(cell),
        )
        for key, cell in cells.items()
    }


def _assert_unitless_od_is_excluded(
    observed: dict[str, list[dict[str, object]]],
    exclusions: list[dict[str, object]],
    admitted: int,
) -> None:
    od_count = sum(row["variable"] == "OD 600" for row in observed["measurements"])
    assert [
        (row["variable_name"], row["ineligibility_reason"], row["count"]) for row in exclusions
    ] == [("od_600", "reported_unit_missing", od_count)]
    assert admitted + od_count == len(observed["measurements"])


def _assert_series_provenance(series, origins):
    from app.schemas.series import SeriesDescriptor

    descriptor = SeriesDescriptor.model_validate(series["descriptor"])
    identity = {
        **series["descriptor"],
        "acquisition": {
            key: value
            for key, value in series["descriptor"]["acquisition"].items()
            if key not in {"instrument_label", "channel_label", "technical_replicate_label"}
        },
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    assert series["series_id"] == "acquisition-v1:" + hashlib.sha256(encoded).hexdigest()
    assert series["acquisition_id"] == str(descriptor.acquisition.id)
    assert descriptor.acquisition.identity_status == "recorded"
    assert all(origin["kind"] == "source_cell" for origin in origins)
    assert len(
        {
            (origin["data_source_id"], origin["row_index"], origin["column_name"])
            for origin in origins
        }
    ) == len(origins)


def _assert_comparison_matches_run_data(
    filename: str,
    comparison: dict[str, object],
    run_data: dict[str, object],
) -> None:
    run_variables = {row["variable_name"]: row for row in run_data["variables"]}
    comparison_series = {row["variable_name"]: row for row in comparison["series"]}
    assert comparison_series.keys() == run_variables.keys()
    for variable_name, series in comparison_series.items():
        variable = run_variables[variable_name]
        assert series["series_id"] == variable["series_id"]
        assert series["descriptor"] == variable["descriptor"]
        series_key = (filename, variable_name)
        for column in ("observation_origins", "times", "values", "qualities", "gap_after"):
            assert {series_key: series[column]} == {series_key: variable[column]}


def _assert_retained_points_match_storage(observed):
    for series in observed["comparison"]["series"]:
        column = series["observation_origins"][0]["column_name"]
        stored = sorted(
            (row for row in observed["measurements"] if row["variable"] == column),
            key=lambda row: (row["time_hours"], row["row_index"]),
        )
        assert [
            (
                origin,
                time,
                value,
                quality,
                datetime.fromisoformat(timestamp) if timestamp else None,
            )
            for origin, time, value, quality, timestamp in zip(
                series["observation_origins"],
                series["source_time_hours"],
                series["values"],
                series["qualities"],
                series["timestamps"],
                strict=True,
            )
        ] == [
            (
                {
                    "kind": "source_cell",
                    "data_source_id": observed["data_source_id"],
                    "column_name": column,
                    "row_index": row["row_index"],
                },
                row["time_hours"],
                row["value_numeric"],
                row["quality"],
                datetime.fromisoformat(row["ts_utc"]) if row["ts_utc"] else None,
            )
            for row in stored
        ]


def _source_utc(raw: str, timezone_name: str) -> datetime:
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed.astimezone(UTC)


def _assert_timestamp_origin(
    filename: str,
    actual_rows: list[dict[str, object]],
) -> None:
    if filename != "timestamped.csv":
        return

    with (FIXTURE_DIR / filename).open(newline="", encoding="utf-8") as source:
        source_rows = list(csv.DictReader(source))
    time_column_by_variable = {
        "Glucose (g/L)": "Timestamp",
        "OD 600": "Timestamp",
        "Product (kg)": "Timestamp.1",
        "Temperature (°F)": "Timestamp",
    }
    timezone_name = FILE_SPECS[filename]["timezone"]
    instants = {
        _row_key(filename, row): _source_utc(
            source_rows[int(row["row_index"])][time_column_by_variable[str(row["variable"])]],
            str(timezone_name),
        )
        for row in actual_rows
    }
    origin = min(instants.values())
    actual = _keyed_rows(filename, actual_rows)
    for key, instant in instants.items():
        independently_computed = (instant - origin).total_seconds() / 3600
        assert {key: actual[key]["time_hours"]} == {key: independently_computed}


@pytest.mark.integration
@pytest.mark.parametrize("filename", sorted(FILE_SPECS))
def test_values_round_trip_through_storage_and_run_data(
    filename: str,
    requires_postgres,
    client,
    ingest_auth,
) -> None:
    observed = observe_file(client, filename, ingest_auth)

    _assert_matches_fixture(filename, observed)
    _assert_source_values(filename, observed["measurements"])
    _assert_timestamp_origin(filename, observed["measurements"])
    variables = observed["run_data"]["variables"]
    _assert_unitless_od_is_excluded(
        observed,
        observed["run_data"]["eligibility_exclusions"],
        sum(len(variable["values"]) for variable in variables),
    )
    for variable in variables:
        _assert_series_provenance(variable, variable["observation_origins"])


@pytest.mark.integration
@pytest.mark.parametrize("filename", sorted(FILE_SPECS))
def test_comparison_series_match_the_fidelity_oracle_and_run_data(
    filename: str,
    requires_postgres,
    client,
    ingest_auth,
) -> None:
    observed = observe_file(client, filename, ingest_auth)

    _assert_unitless_od_is_excluded(
        observed,
        observed["comparison"]["eligibility_exclusions"],
        sum(len(series["values"]) for series in observed["comparison"]["series"]),
    )
    _assert_retained_points_match_storage(observed)
    _assert_comparison_matches_run_data(
        filename,
        observed["comparison"],
        observed["run_data"],
    )


@pytest.mark.integration
def test_decoded_run_data_matches_stored_points_and_assays(requires_postgres, client, ingest_auth):
    from sqlalchemy import select, update

    from app.db.database import SessionLocal
    from app.models.domain import AssayResult, MeasurementType, Unit
    from tests.unit_resolution_support import ingest

    filename = "relative.csv"
    run_id = str(FILE_SPECS[filename]["run_id"])
    observed = observe_file(client, filename, ingest_auth)
    uploaded = ingest(
        client,
        ingest_auth,
        "plot-assays.csv",
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,0.5,glucose,2,g/L\n"
        "S-2,1,glucose,3,g/L\n"
        "S-3,1.5,glucose,4,g/L\n",
        run_id,
        file_kind="assay",
    )
    assert uploaded["status"] == "completed", uploaded
    with SessionLocal() as db:
        db.execute(
            update(AssayResult)
            .where(AssayResult.run_id == run_id, AssayResult.value_numeric == 4)
            .values(censoring="right")
        )
        db.commit()
        stored = db.execute(
            select(AssayResult, MeasurementType, Unit.symbol)
            .join(MeasurementType, MeasurementType.id == AssayResult.measurement_type_id)
            .join(Unit, Unit.id == AssayResult.unit_id)
            .where(AssayResult.run_id == run_id)
            .order_by(AssayResult.id)
        ).all()

    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "max_points": 10000},
        headers={"Authorization": ingest_auth},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    for variable in data["variables"]:
        assert isinstance(variable["observation_origins"], dict)
    data["variables"] = [decode_variable(variable) for variable in data["variables"]]
    _assert_comparison_matches_run_data(filename, observed["comparison"], data)
    _assert_retained_points_match_storage(observed)

    plotted = decode_assay_groups(data["assay_results"])
    censored = decode_assay_groups(data["assay_censored_results"])
    assert data["assay_result_total"] == len(plotted) == 2
    assert data["assay_censored_total"] == len(censored) == 1
    assert len(data["assay_results"]) == 1
    for lane, is_censored in ((plotted, False), (censored, True)):
        assert [
            {key: value for key, value in row.items() if key != "descriptor"} for row in lane
        ] == [
            {
                "acquisition_id": str(result.acquisition_id),
                "metric_code": metric.code,
                "metric_display_name": metric.name,
                "canonical_status": "converted",
                "unit_symbol": symbol,
                "id": str(result.id),
                "sample_id": str(result.sample_id),
                "observation_origin": result.observation_origin,
                "value_numeric": result.value_numeric,
                "canonical_value_numeric": result.canonical_value_numeric,
                "quality": result.quality,
                "censoring": result.censoring,
            }
            for result, metric, symbol in stored
            if (result.censoring is not None) == is_censored
        ]
        for row in lane:
            assert row["descriptor"]["acquisition"]["id"] == row["acquisition_id"]
            assert row["descriptor"]["acquisition"]["run_id"] == run_id
            assert row["descriptor"]["view"]["frame"] == "run_relative"
            assert row["descriptor"]["unit_symbol"] == "g/L"
