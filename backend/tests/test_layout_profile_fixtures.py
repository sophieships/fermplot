"""Each text intake stress fixture, read under its hand-written layout profile."""

from datetime import UTC, datetime

import pytest

from app.core.layout_profile.executor import execute
from tests.layout_profile_fixtures import (
    HOURS,
    STRESS_ANSWERS,
    profile,
    readings,
    stress_bytes,
    value,
)

TEMP = "Temperature (°C)"
NOV_1 = "2026-11-01T"
TWO_ROWS = [(1, TEMP, "°C", 0.0, None, 37.0), (2, TEMP, "°C", 1.0, None, 37.5)]

CASES = {
    "control_tidy.csv": (None, TWO_ROWS),
    "decimal_comma_partial.csv": (
        None,
        [
            (1, TEMP, "°C", 0.0, None, 37.0),
            (1, "DO (%)", "%", 0.0, None, 50.0),
            (2, TEMP, "°C", 1.0, None, 37.5),
            (2, "DO (%)", "%", 1.0, None, 49.0),
        ],
    ),
    "elapsed_decimal_days.csv": (
        None,
        [(1, TEMP, "°C", 0.0, None, 37.0), (2, TEMP, "°C", 1.5, None, 37.5)],
    ),
    "elapsed_hms.csv": (
        None,
        [(1, TEMP, "°C", 0.0, None, 37.0), (2, TEMP, "°C", 1.5, None, 37.5)],
    ),
    "long_distinct_times.csv": (
        None,
        [
            (1, "Temp.PV", None, 0.0, f"{NOV_1}13:00:00+00:00", 37.0),
            (2, "DO.PV", None, 60 / 3600, f"{NOV_1}13:01:00+00:00", 50.0),
        ],
    ),
    "long_same_time.csv": (
        None,
        [
            (1, "Temp.PV", None, 0.0, f"{NOV_1}13:00:00+00:00", 37.0),
            (2, "DO.PV", None, 0.0, f"{NOV_1}13:00:00+00:00", 50.0),
        ],
    ),
    "metadata_6_lines.csv": (
        None,
        [(7, TEMP, "°C", 0.0, None, 37.0), (8, TEMP, "°C", 1.0, None, 37.5)],
    ),
    "metadata_6_rectangular.csv": (
        None,
        [
            (7, TEMP, "°C", 0.0, None, 37.0),
            (7, "DO (%)", "%", 0.0, None, 50.0),
            (8, TEMP, "°C", 1.0, None, 37.5),
            (8, "DO (%)", "%", 1.0, None, 49.0),
        ],
    ),
    "semicolon_decimal_comma.csv": (None, TWO_ROWS),
    "side_by_side.csv": (
        None,
        [
            (1, TEMP, "°C", 0.0, None, 37.0),
            (1, "DO (%)", "%", 0.0, None, 50.0),
            (2, TEMP, "°C", 0.5, None, 37.2),
            (2, "DO (%)", "%", 1.0, None, 49.0),
            (3, TEMP, "°C", 1.0, None, 37.5),
        ],
    ),
    "timestamp_german.csv": (
        "Europe/Berlin",
        [
            (1, TEMP, "°C", 0.0, f"{NOV_1}12:00:00+00:00", 37.0),
            (2, TEMP, "°C", 1.0, f"{NOV_1}13:00:00+00:00", 37.5),
        ],
    ),
    "timestamp_us_ampm.csv": (
        "America/New_York",
        [
            (1, TEMP, "°C", 0.0, f"{NOV_1}18:00:00+00:00", 37.0),
            (2, TEMP, "°C", 1.0, f"{NOV_1}19:00:00+00:00", 37.5),
        ],
    ),
    "units_row.csv": (
        None,
        [
            (2, "Temperature", "°C", 0.0, None, 37.0),
            (2, "DO", "%", 0.0, None, 50.0),
            (3, "Temperature", "°C", 1.0, None, 37.5),
            (3, "DO", "%", 1.0, None, 49.0),
        ],
    ),
    "utf8_tab.csv": (None, TWO_ROWS),
    "utf16le_bom_tab.csv": (None, TWO_ROWS),
    "vendor_headers.csv": (
        None,
        [
            (1, "pO2", None, 0.0, None, 50.0),
            (1, "DO.PV", None, 0.0, None, 51.0),
            (1, "STIRR [rpm]", "rpm", 0.0, None, 300.0),
            (1, "Temp.PV [°C]", "°C", 0.0, None, 37.0),
            (1, "pH.Value", None, 0.0, None, 7.0),
            (2, "pO2", None, 1.0, None, 49.0),
            (2, "DO.PV", None, 1.0, None, 50.0),
            (2, "STIRR [rpm]", "rpm", 1.0, None, 350.0),
            (2, "Temp.PV [°C]", "°C", 1.0, None, 37.5),
            (2, "pH.Value", None, 1.0, None, 6.9),
        ],
    ),
}

VESSEL_CASES = [
    ("several_vessels_numeric.csv", 0, [(1, 0.0, 37.0), (3, 1.0, 37.5)]),
    ("several_vessels_numeric.csv", 1, [(2, 0.0, 36.0), (4, 1.0, 36.5)]),
    ("several_vessels_relative.csv", 0, [(1, 0.0, 37.0), (3, 1.0, 37.5)]),
    ("several_vessels_relative.csv", 1, [(2, 0.0, 36.0), (4, 1.0, 36.5)]),
]


def _answer(name):
    (layout,) = STRESS_ANSWERS[name]
    return layout


def _rows_add_up(result):
    accounting = result["metadata"]["accounting"]
    units_rows = 0 if accounting["units_row"] is None else 1
    return (
        accounting["preamble_rows"]
        + 1
        + units_rows
        + accounting["rows_read"]
        + accounting["rows_excluded"]
        + accounting["rows_unread"]
        + accounting["blank_rows"]
    ) == result["metadata"]["total_rows"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_stress_fixture_reads_to_its_hand_checked_records(name):
    timezone, expected = CASES[name]

    result = execute(stress_bytes(name), _answer(name), timezone=timezone)

    assert result["success"], result.get("error")
    assert readings(result) == expected
    assert _rows_add_up(result)


@pytest.mark.parametrize(("name", "vessel", "expected"), VESSEL_CASES)
def test_vessel_fixture_reads_once_per_vessel(name, vessel, expected):
    layout = STRESS_ANSWERS[name][vessel]

    result = execute(stress_bytes(name), layout, timezone=None)

    assert result["success"], result.get("error")
    assert [(r[0], r[3], r[5]) for r in readings(result)] == expected
    assert result["metadata"]["accounting"]["rows_excluded"] == 2
    assert _rows_add_up(result)


@pytest.mark.parametrize(("vessel", "row", "reading"), [(0, 1, 37.0), (1, 2, 36.0)])
def test_timestamp_vessel_fixture_reads_once_per_vessel(vessel, row, reading):
    layout = STRESS_ANSWERS["several_vessels_timestamp.csv"][vessel]

    result = execute(stress_bytes("several_vessels_timestamp.csv"), layout, timezone=None)

    assert readings(result) == [(row, TEMP, "°C", 0.0, f"{NOV_1}13:00:00+00:00", reading)]


@pytest.mark.parametrize(
    ("time", "code", "row", "text"),
    [
        ({"kind": "elapsed", "unit": "h"}, "time_not_numeric", 3, "01:30:00"),
        ({"kind": "elapsed_hms"}, "layout_elapsed_hms_invalid", 2, "0"),
    ],
)
def test_two_time_encodings_in_one_column_refuse_the_file(time, code, row, text):
    layout = profile(["Time (h)", TEMP], [{"role": "time", "time": time}, value()])

    result = execute(stress_bytes("elapsed_hms_partial.csv"), layout, timezone=None)

    assert not result["success"]
    assert result["raw_records"] == []
    assert result["error_code"] == code
    assert (result["error_context"]["row"], result["error_context"]["value"]) == (row, text)


def test_metadata_preamble_is_counted_and_never_read():
    result = execute(
        stress_bytes("metadata_6_rectangular.csv"),
        _answer("metadata_6_rectangular.csv"),
        timezone=None,
    )

    assert result["metadata"]["accounting"] == {
        "preamble_rows": 6,
        "header_row": 7,
        "units_row": None,
        "rows_read": 2,
        "rows_excluded": 0,
        "rows_unread": 0,
        "blank_rows": 0,
        "unread_row_numbers": [],
        "unread_sample": [],
        "records_per_channel": {TEMP: 2, "DO (%)": 2},
    }


def test_a_record_names_its_header_unit_cell_and_time_column():
    layout = _answer("side_by_side.csv")

    record = execute(stress_bytes("side_by_side.csv"), layout, timezone=None)["raw_records"][1]

    assert record["channel_descriptor"] == {"header": "DO (%)", "tag": None, "unit": "%"}
    assert (record["column_position"], record["time_column_position"]) == (3, 2)
    assert (record["coordinate_frame"], record["time_raw"], record["value_raw"]) == (
        "source_relative",
        "0",
        "50",
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_same_bytes_and_profile_give_identical_records(name):
    timezone, _ = CASES[name]
    data, layout = stress_bytes(name), _answer(name)

    assert execute(data, layout, timezone=timezone) == execute(data, layout, timezone=timezone)


def test_a_declared_origin_places_relative_records_on_the_clock():
    origin = datetime(2026, 11, 1, 8, tzinfo=UTC)

    result = execute(
        stress_bytes("control_tidy.csv"),
        _answer("control_tidy.csv"),
        timezone=None,
        origin_ts_utc=origin,
        origin_kind="declared",
    )

    assert [r["ts_utc"] for r in result["raw_records"]] == [
        origin,
        datetime(2026, 11, 1, 9, tzinfo=UTC),
    ]
    assert {r["time_source"] for r in result["raw_records"]} == {"projected"}
    assert result["metadata"]["origin_provenance"] == "relative_frame"


def test_a_declared_origin_measures_timestamp_hours_from_itself():
    timezone, _ = CASES["timestamp_german.csv"]
    layout = _answer("timestamp_german.csv")
    origin = datetime(2026, 11, 1, 10, tzinfo=UTC)

    result = execute(
        stress_bytes("timestamp_german.csv"),
        layout,
        timezone=timezone,
        origin_ts_utc=origin,
        origin_kind="declared",
    )

    assert [r["time_hours"] for r in result["raw_records"]] == [2.0, 3.0]
    assert result["metadata"]["origin_ts_utc"] == origin


def test_a_decimal_comma_file_read_with_a_decimal_point_keeps_only_unambiguous_values():
    layout = profile(["Time (h)", TEMP, "DO (%)"], [HOURS, value(), value()])

    result = execute(stress_bytes("decimal_comma_partial.csv"), layout, timezone=None)

    assert [record["value_numeric"] for record in result["raw_records"]] == [None, 50, None, 49]
    (group,) = result["metadata"]["accounting"]["omissions"]
    assert [(item["cell"], item["text"]) for item in group["items"]] == [
        ("R2C2", "37,0"),
        ("R3C2", "37,5"),
    ]
