"""Assertions for the shared value-fidelity ingestion and observation path."""

from __future__ import annotations

import csv
import json
import math
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from tests.value_fidelity_oracle import FILE_SPECS, FIXTURE_DIR, observe_file

EXPECTED = json.loads((FIXTURE_DIR / "expected.json").read_text(encoding="utf-8"))["files"]
CONVERTED_VARIABLE = "Temperature (°F)"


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
        actual_row = actual[key]
        expected_row = expected[key]
        converted = key[1] == CONVERTED_VARIABLE and layer != "measurements_raw"
        if not converted:
            assert {key: actual_row} == {key: expected_row}
            continue

        actual_without_value = {k: v for k, v in actual_row.items() if k != "value_numeric"}
        expected_without_value = {
            k: v for k, v in expected_row.items() if k != "value_numeric"
        }
        assert {key: actual_without_value} == {key: expected_without_value}
        # Numeric(15,6) quantizes the Fahrenheit factor and offset; only that
        # conversion is compared with tolerance rather than binary64 identity.
        assert math.isclose(
            float(actual_row["value_numeric"]),
            float(expected_row["value_numeric"]),
            rel_tol=1e-12,
        ), f"converted value mismatch at {key}: {actual_row} != {expected_row}"


def _assert_run_data(filename: str, actual: dict[str, object]) -> None:
    expected = EXPECTED[filename]["run_data"]
    actual_without_variables = {key: value for key, value in actual.items() if key != "variables"}
    expected_without_variables = {
        key: value for key, value in expected.items() if key != "variables"
    }
    assert {filename: actual_without_variables} == {filename: expected_without_variables}

    actual_variables = {row["variable_name"]: row for row in actual["variables"]}
    expected_variables = {row["variable_name"]: row for row in expected["variables"]}
    assert actual_variables.keys() == expected_variables.keys()
    for variable_name, expected_variable in expected_variables.items():
        actual_variable = actual_variables[variable_name]
        actual_without_values = {
            key: value for key, value in actual_variable.items() if key != "values"
        }
        expected_without_values = {
            key: value for key, value in expected_variable.items() if key != "values"
        }
        series_key = (filename, variable_name)
        assert {series_key: actual_without_values} == {series_key: expected_without_values}
        for row_index, expected_value in enumerate(expected_variable["values"]):
            actual_value = actual_variable["values"][row_index]
            row_key = (filename, variable_name, row_index)
            if variable_name != "temperature":
                assert {row_key: actual_value} == {row_key: expected_value}
                continue
            # Numeric(15,6) quantizes the Fahrenheit factor and offset; only that
            # conversion is compared with tolerance rather than binary64 identity.
            assert math.isclose(
                actual_value,
                expected_value,
                rel_tol=1e-12,
            ), f"run-data value mismatch at {row_key}: {actual_value} != {expected_value}"


def _assert_comparison(filename: str, actual: dict[str, object]) -> None:
    expected = EXPECTED[filename]["comparison"]
    actual_without_series = {key: value for key, value in actual.items() if key != "series"}
    expected_without_series = {
        key: value for key, value in expected.items() if key != "series"
    }
    assert {filename: actual_without_series} == {filename: expected_without_series}

    actual_series = {row["variable_name"]: row for row in actual["series"]}
    expected_series = {row["variable_name"]: row for row in expected["series"]}
    assert actual_series.keys() == expected_series.keys()
    for variable_name, expected_variable in expected_series.items():
        actual_variable = actual_series[variable_name]
        actual_without_points = {
            key: value for key, value in actual_variable.items() if key != "points"
        }
        expected_without_points = {
            key: value for key, value in expected_variable.items() if key != "points"
        }
        series_key = (filename, variable_name)
        assert {series_key: actual_without_points} == {series_key: expected_without_points}
        for row_index, expected_point in enumerate(expected_variable["points"]):
            actual_point = actual_variable["points"][row_index]
            row_key = (filename, variable_name, row_index)
            actual_without_value = {
                key: value for key, value in actual_point.items() if key != "value"
            }
            expected_without_value = {
                key: value for key, value in expected_point.items() if key != "value"
            }
            assert {row_key: actual_without_value} == {row_key: expected_without_value}
            if variable_name != "temperature":
                assert {row_key: actual_point["value"]} == {
                    row_key: expected_point["value"]
                }
                continue
            # Numeric(15,6) quantizes the Fahrenheit factor and offset; only that
            # conversion is compared with tolerance rather than binary64 identity.
            assert math.isclose(
                actual_point["value"],
                expected_point["value"],
                rel_tol=1e-12,
            ), (
                f"comparison value mismatch at {row_key}: "
                f"{actual_point['value']} != {expected_point['value']}"
            )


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
        comparison_times = [point["time_hours"] for point in series["points"]]
        comparison_values = [point["value"] for point in series["points"]]
        series_key = (filename, variable_name)
        assert {series_key: comparison_times} == {series_key: variable["times"]}
        assert {series_key: comparison_values} == {series_key: variable["values"]}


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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed = observe_file(client, filename, setenv=monkeypatch.setenv)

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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed = observe_file(client, filename, setenv=monkeypatch.setenv)

    _assert_comparison(filename, observed["comparison"])
    _assert_comparison_matches_run_data(
        filename,
        observed["comparison"],
        observed["run_data"],
    )
