"""Assertions for the shared value-fidelity ingestion and observation path."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.value_fidelity_oracle import (
    FILE_SPECS,
    FIXTURE_DIR,
    decode_assay_groups,
    decode_variable,
    observe_file,
)

pytestmark = pytest.mark.core

EXPECTED = json.loads((FIXTURE_DIR / "expected.json").read_text(encoding="utf-8"))["files"]
NO_BREAKS = {
    ("relative.csv", "glucose"): {
        "gap_reasons": [None, None, None, None, None],
        "terminal_gap_reason": None,
    },
    ("relative.csv", "temperature"): {
        "gap_reasons": [None, None, None, None, None],
        "terminal_gap_reason": None,
    },
    ("timestamped.csv", "glucose"): {
        "gap_reasons": [None, None],
        "terminal_gap_reason": None,
    },
    ("timestamped.csv", "product"): {
        "gap_reasons": [None, None, None, None],
        "terminal_gap_reason": None,
    },
    ("timestamped.csv", "temperature"): {
        "gap_reasons": [None, None, None, None],
        "terminal_gap_reason": None,
    },
}


def _row_key(filename: str, row: dict[str, object]) -> tuple[str, str, int]:
    return filename, str(row["variable"]), int(row["row_index"])


def _keyed_rows(
    filename: str, rows: list[dict[str, object]]
) -> dict[tuple[str, str, int], dict[str, object]]:
    return {_row_key(filename, row): row for row in rows}


def _assert_rows(
    filename: str,
    layer: str,
    actual_rows: list[dict[str, object]],
) -> None:
    actual = _keyed_rows(filename, actual_rows)
    expected = _keyed_rows(filename, EXPECTED[filename][layer])
    assert actual.keys() == expected.keys()

    for key in expected:
        assert {key: actual[key]} == {key: expected[key]}


def _assert_unit_exclusion(filename, exclusions):
    assert len(exclusions) == 1, json.dumps(exclusions, indent=2)
    excluded = exclusions[0]
    od_rows = [row for row in EXPECTED[filename]["measurements"] if row["variable"] == "OD 600"]
    assert excluded["variable_name"] == "od_600"
    assert excluded["ineligibility_reason"] == "reported_unit_missing"
    assert excluded["count"] == len(od_rows)
    assert excluded["acquisition_id"] is not None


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


def _assert_run_data(filename: str, actual: dict[str, object]) -> None:
    expected = EXPECTED[filename]["run_data"]
    assert actual["series_representation"] == "acquisition-v2"
    _assert_unit_exclusion(filename, actual["eligibility_exclusions"])
    assert actual["assay_projection_count"] == 0
    assert actual["assay_eligibility_exclusions"] == actual["assay_quality_exclusions"] == []
    assert sum(len(variable["values"]) for variable in actual["variables"]) + sum(
        excluded["count"] for excluded in actual["eligibility_exclusions"]
    ) == len(EXPECTED[filename]["measurements"])
    acquisitions = {
        row["variable_name"]: row["acquisition_id"]
        for row in [*actual["variables"], *actual["eligibility_exclusions"]]
    }
    source_columns = {
        "glucose": "Glucose (g/L)",
        "od_600": "OD 600",
        "temperature": "Temperature (°F)",
        "product": "Product (kg)",
    }
    for warning in actual["warnings"]:
        for detail in warning["detail"]:
            assert detail["acquisition_id"] == acquisitions[detail["metric"]]
            assert detail["columns"] == [source_columns[detail["metric"]]]
            del detail["acquisition_id"], detail["columns"]
    actual = {
        key: value
        for key, value in actual.items()
        if key
        not in {
            "series_representation",
            "eligibility_exclusions",
            "assay_projection_count",
            "assay_eligibility_exclusions",
            "assay_quality_exclusions",
        }
    }
    actual_without_variables = {key: value for key, value in actual.items() if key != "variables"}
    expected_without_variables = {
        key: value for key, value in expected.items() if key != "variables"
    }
    assert {filename: actual_without_variables} == {filename: expected_without_variables}

    actual_variables = {row["variable_name"]: row for row in actual["variables"]}
    expected_variables = {
        row["variable_name"]: row
        for row in expected["variables"]
        if row["variable_name"] != "od_600"
    }
    assert actual_variables.keys() == expected_variables.keys()
    assert {
        (filename, variable_name): {
            "gap_reasons": variable["gap_reasons"],
            "terminal_gap_reason": variable["terminal_gap_reason"],
        }
        for variable_name, variable in actual_variables.items()
    } == {key: breaks for key, breaks in NO_BREAKS.items() if key[0] == filename}
    for variable_name, expected_variable in expected_variables.items():
        actual_variable = actual_variables[variable_name]
        _assert_series_provenance(actual_variable, actual_variable["observation_origins"])
        actual_variable = {
            key: value
            for key, value in actual_variable.items()
            if key
            not in {
                "descriptor",
                "series_id",
                "acquisition_id",
                "observation_origins",
                "gap_reasons",
                "terminal_gap_reason",
            }
        }
        actual_without_values = {
            key: value for key, value in actual_variable.items() if key != "values"
        }
        expected_without_values = {
            key: value
            for key, value in expected_variable.items()
            if key not in {"values", "series_id"}
        }
        series_key = (filename, variable_name)
        assert {series_key: actual_without_values} == {series_key: expected_without_values}
        for row_index, expected_value in enumerate(expected_variable["values"]):
            actual_value = actual_variable["values"][row_index]
            row_key = (filename, variable_name, row_index)
            assert {row_key: actual_value} == {row_key: expected_value}


def _assert_comparison(filename: str, actual: dict[str, object]) -> None:
    expected = EXPECTED[filename]["comparison"]
    exclusions = actual["eligibility_exclusions"]
    expected = {
        **expected,
        "metrics": [
            metric for metric in expected["metrics"] if metric["variable_name"] != "od_600"
        ],
    }
    assert sum(len(series["times"]) for series in actual["series"]) + sum(
        excluded["count"] for excluded in actual["eligibility_exclusions"]
    ) == len(EXPECTED[filename]["measurements"])
    assert actual["series_representation"] == "acquisition-v2"
    _assert_unit_exclusion(filename, actual["eligibility_exclusions"])
    assert [
        {key: value for key, value in row.items() if key != "descriptor"}
        for row in actual["missing_series"]
    ] == [
        {
            "run_id": str(FILE_SPECS[filename]["run_id"]),
            "variable_name": "od_600",
            "reason": "ineligible_observations",
        }
    ]
    actual = {
        key: value
        for key, value in actual.items()
        if key
        not in {
            "series_representation",
            "eligibility_exclusions",
        }
    }
    actual["request"] = {
        key: value for key, value in actual["request"].items() if key != "series_representation"
    }
    missing_descriptor = actual["missing_series"][0]["descriptor"]
    assert missing_descriptor["acquisition"]["id"] == exclusions[0]["acquisition_id"]
    assert missing_descriptor["metric_id"] == exclusions[0]["measurement_type_id"]
    assert missing_descriptor["unit_id"] is None
    actual["missing_series"] = []
    actual_without_series = {key: value for key, value in actual.items() if key != "series"}
    expected_without_series = {key: value for key, value in expected.items() if key != "series"}
    assert {filename: actual_without_series} == {filename: expected_without_series}

    actual_series = {row["variable_name"]: row for row in actual["series"]}
    expected_series = {
        row["variable_name"]: row for row in expected["series"] if row["variable_name"] != "od_600"
    }
    assert actual_series.keys() == expected_series.keys()
    for variable_name, expected_variable in expected_series.items():
        actual_variable = actual_series[variable_name]
        _assert_series_provenance(actual_variable, actual_variable["observation_origins"])
        actual_variable = {
            key: value
            for key, value in actual_variable.items()
            if key
            not in {
                "descriptor",
                "series_id",
                "acquisition_id",
                "observation_origins",
                "source_display_name",
            }
        }
        expected_variable = {
            key: value for key, value in expected_variable.items() if key != "series_id"
        }
        series_key = (filename, variable_name)
        assert {series_key: actual_variable} == {series_key: expected_variable}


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

    _assert_rows(filename, "measurements_raw", observed["measurements_raw"])
    _assert_rows(filename, "measurements_normalized", observed["measurements_normalized"])
    _assert_rows(filename, "measurements", observed["measurements"])
    _assert_timestamp_origin(filename, observed["measurements"])
    _assert_run_data(filename, observed["run_data"])


@pytest.mark.integration
@pytest.mark.parametrize("filename", sorted(FILE_SPECS))
def test_comparison_series_match_the_fidelity_oracle_and_run_data(
    filename: str,
    requires_postgres,
    client,
    ingest_auth,
) -> None:
    observed = observe_file(client, filename, ingest_auth)

    _assert_comparison(filename, observed["comparison"])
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
