"""Raw records produced from an ambr250 station ZIP."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.core.ambr import lines as ambr_lines
from app.core.ambr import producer as ambr_producer
from app.core.ambr.options import plan_interpretation
from app.core.digests import sha256_hex
from app.core.record_producer_registry import is_current, record_producer

PH_MEMBER = "01/pH (pH) 2622D5774C5568A15FF2F5CFC4E07FD0D67ED78D.all.csv"
PH_TOKEN = "ambr1:44492d998c83136334f63ae43397aab2c561bd02a4031f7e0b0f4e334178419d"
DO_MEMBER = "01/DO (% air sat.) A3989317B910D16E95FF83D48979CF4B0286F75A.all.csv"
O2_FLOW_MEMBER = "01/Total O2 flow (mL per min) 80C5564376117D552313A2202A5898A383B6034A.all.csv"
PH_DESCRIPTOR = {
    "path": PH_MEMBER,
    "sha256": "581d6b1ae127116b584055cf166725de748b0186587e521c555bccaeee4fbc2b",
    "variable_key": "pH (pH)",
    "name": "pH",
    "units": "pH",
    "role": "PresentValue",
    "mode": "Continuous",
    "datatype": "double",
}


def _do_history(*rows: str) -> bytes:
    lines = ["﻿PEGASUS_TIMESERIES_FILE_003", "ObjectKey,B01", "VariableKey,DO (% air sat.)"]
    return ("\r\n".join([*lines, *rows]) + "\r\n").encode("utf-8")


def _parse(path, channels, interval=None, timezone="UTC", origin=None, origin_kind=None):
    interpretation = plan_interpretation(path, timezone, channels, interval)
    producer = record_producer(interpretation, origin, origin_kind)
    return producer, producer.parse_to_raw(str(path))


def _do_records(ambr_station_zip, *rows: str, **kwargs):
    path = ambr_station_zip({DO_MEMBER: _do_history(*rows)})
    return _parse(path, ["DO (% air sat.)"], **kwargs)[1]


def test_the_first_ph_records_keep_their_tokens_and_nan_condition(ambr_station_zip):
    _, result = _parse(ambr_station_zip(), None)
    ph = [record for record in result["raw_records"] if record["column_name"] == PH_TOKEN]

    assert result["success"]
    assert len(ph) == 1145
    assert ph[0] == {
        "row_index": 0,
        "column_name": PH_TOKEN,
        "column_position": 1,
        "time_column_position": 0,
        "coordinate_frame": "absolute_utc",
        "time_raw": "2020-10-05T19:28:59.6206628",
        "time_hours": 0.0,
        "ts_utc": datetime(2020, 10, 5, 19, 28, 59, 620662, tzinfo=UTC),
        "value_raw": "NaN",
        "value_numeric": None,
        "value_condition": "nan",
        "unit_raw": "pH",
        "timestamp_timezone": "UTC",
        "source_offset": None,
        "raw_metadata": {"timestamp_timezone": "UTC", "source_offset": None},
        "channel_descriptor": PH_DESCRIPTOR,
    }
    assert [
        (r["time_raw"], r["ts_utc"], r["value_raw"], r["value_numeric"], r["value_condition"])
        for r in ph[1:3]
    ] == [
        (
            "2020-10-05T21:08:18.2757968",
            datetime(2020, 10, 5, 21, 8, 18, 275796, tzinfo=UTC),
            "NaN",
            None,
            "nan",
        ),
        (
            "2020-10-05T21:08:20.5946355",
            datetime(2020, 10, 5, 21, 8, 20, 594635, tzinfo=UTC),
            "4.90000009536743",
            4.90000009536743,
            "finite",
        ),
    ]


def test_a_third_field_is_kept_as_the_record_annotation(ambr_station_zip):
    _, result = _parse(ambr_station_zip(), ["pH (pH)"])
    annotated = [r for r in result["raw_records"] if "annotation" in r["raw_metadata"]]

    assert [
        (r["row_index"], r["time_raw"], r["value_raw"], r["raw_metadata"]) for r in annotated
    ] == [
        (
            1135,
            "2020-10-06T17:00:47.0581120",
            "5.37899979782105",
            {
                "timestamp_timezone": "UTC",
                "source_offset": None,
                "annotation": "Offset changed",
            },
        )
    ]


def test_units_come_from_the_catalog_not_the_sanitized_file_name(ambr_station_zip):
    _, result = _parse(ambr_station_zip(), ["Total O₂ flow (mL/min)"])

    assert len(result["raw_records"]) == 300
    assert {r["unit_raw"] for r in result["raw_records"]} == {"mL/min"}
    assert result["raw_records"][0]["channel_descriptor"]["path"] == O2_FLOW_MEMBER
    assert result["metadata"]["variables"][0]["variable_key"] == "Total O₂ flow (mL/min)"


def test_adjacent_intervals_take_each_boundary_record_exactly_once(ambr_station_zip):
    path = ambr_station_zip()
    boundary = "2020-10-06T17:00:47.0581120"

    _, before = _parse(path, ["pH (pH)"], ("2020-10-05T00:00", boundary))
    _, after = _parse(path, ["pH (pH)"], (boundary, "2020-10-07T00:00"))

    before_rows = [r["row_index"] for r in before["raw_records"]]
    after_rows = [r["row_index"] for r in after["raw_records"]]
    assert before_rows == list(range(1135))
    assert after_rows == list(range(1135, 1145))
    assert after["raw_records"][0]["time_raw"] == boundary
    assert before["metadata"]["variables"][0]["interval_excluded"] == 10
    assert after["metadata"]["variables"][0]["interval_excluded"] == 1135
    assert before["metadata"]["total_rows"] == after["metadata"]["total_rows"] == 1145


@pytest.mark.parametrize(
    ("start", "kept"),
    [("2020-02-26T02:18:00.1234561", [0, 1]), ("2020-02-26T02:18:00.1234562", [1])],
)
def test_interval_bounds_compare_the_seventh_fractional_digit(ambr_station_zip, start, kept):
    result = _do_records(
        ambr_station_zip,
        "2020-02-26T02:18:00.1234561,1",
        "2020-02-26T02:18:01.0000000,2",
        interval=(start, "2020-02-27T00:00"),
    )

    assert [r["row_index"] for r in result["raw_records"]] == kept


def test_two_tokens_in_one_microsecond_refuse_the_import(ambr_station_zip):
    result = _do_records(
        ambr_station_zip,
        "2020-02-26T02:18:00.0000000,1",
        "2020-02-26T02:18:00.1234561,1",
        "2020-02-26T02:18:00.1234569,2",
    )

    assert not result["success"]
    assert result["error_code"] == "ambr_submicrosecond_collision"
    assert result["error_context"] == {
        "channel": "ambr1:6dc74486a1c3cc197be841229fca6240ca77ee520f940801a11fb0133f4fc228",
        "variable_key": "DO (% air sat.)",
        "member": DO_MEMBER,
        "row_indexes": [1, 2],
        "tokens": ["2020-02-26T02:18:00.1234561", "2020-02-26T02:18:00.1234569"],
    }


def test_the_same_timestamp_token_twice_is_a_duplicate_timestamp(ambr_station_zip):
    result = _do_records(
        ambr_station_zip,
        "2020-02-26T02:18:00.1234561,1",
        "2020-02-26T02:18:00.1234561,2",
    )

    assert result["error_code"] == "duplicate_timestamp"
    assert result["error_context"]["row_indexes"] == [0, 1]
    assert result["error_context"]["ts_utc"] == "2020-02-26T02:18:00.123456+00:00"


def test_non_finite_and_blank_values_are_conditions_without_a_number(ambr_station_zip):
    result = _do_records(
        ambr_station_zip,
        "2020-02-26T02:18:00.0000000,NaN",
        "2020-02-26T02:18:01.0000000,Infinity",
        "2020-02-26T02:18:02.0000000,-Infinity",
        "2020-02-26T02:18:03.0000000,",
        "2020-02-26T02:18:04.0000000,-1.5E-3",
        "2020-02-26T02:18:05.0000000,30",
    )

    assert [
        (r["value_raw"], r["value_numeric"], r["value_condition"]) for r in result["raw_records"]
    ] == [
        ("NaN", None, "nan"),
        ("Infinity", None, "pos_inf"),
        ("-Infinity", None, "neg_inf"),
        ("", None, "blank"),
        ("-1.5E-3", -0.0015, "finite"),
        ("30", 30.0, "finite"),
    ]


@pytest.mark.parametrize("token", ["abc", "inf", "nan", "1e999", " 1.5", "0x10", "٥٠", "1e٣"])
def test_a_value_that_is_no_number_or_known_condition_refuses_the_import(ambr_station_zip, token):
    result = _do_records(
        ambr_station_zip,
        "2020-02-26T02:18:00.0000000,1",
        f"2020-02-26T02:18:01.0000000,{token}",
    )

    assert result["error_code"] == "ambr_value_invalid"
    assert {k: v for k, v in result["error_context"].items() if k != "channel"} == {
        "variable_key": "DO (% air sat.)",
        "member": DO_MEMBER,
        "row_index": 1,
        "token": token,
    }


@pytest.mark.parametrize(
    ("row", "code"),
    [
        ("2020-02-26T02:18:00.123456,1", "timestamp_format_invalid"),
        ("2020-02-26 02:18:00.1234567,1", "timestamp_format_invalid"),
        ("2020-02-30T02:18:00.1234567,1", "timestamp_format_invalid"),
        ("2020-02-26T02:18:00.123456٧,1", "timestamp_format_invalid"),
        ("٢٠٢٠-02-26T02:18:00.1234567,1", "timestamp_format_invalid"),
        ("2020-02-26T02:18:00.1234567", "ambr_record_invalid"),
    ],
)
def test_a_malformed_record_refuses_the_import(ambr_station_zip, row, code):
    assert _do_records(ambr_station_zip, row)["error_code"] == code


def test_a_member_of_many_minimal_lines_is_refused_by_the_record_bound(
    ambr_station_zip, monkeypatch
):
    monkeypatch.setattr(ambr_producer, "MAX_RECORDS", 100)
    start = datetime(2020, 2, 26)  # noqa: DTZ001 - ambr record timestamps carry no UTC offset
    rows = [
        f"{(start + timedelta(seconds=i)).isoformat(timespec='microseconds')}0,"
        for i in range(10_000)
    ]

    result = _do_records(ambr_station_zip, *rows)

    assert (result["error_code"], result["error_context"]) == (
        "ambr_too_many_records",
        {"records": 101, "limit": 100},
    )


@pytest.mark.parametrize(("length", "code"), [(512, None), (513, "ambr_record_invalid")])
def test_a_line_longer_than_the_bound_is_refused(ambr_station_zip, monkeypatch, length, code):
    monkeypatch.setattr(ambr_lines, "MAX_LINE_BYTES", 512)
    row = "2020-02-26T02:18:00.0000000,1,"
    row += "x" * (length - len(row))

    result = _do_records(ambr_station_zip, row)

    assert result.get("error_code") == code
    if code is not None:
        assert result["error_context"] == {"member": DO_MEMBER, "line_number": 4, "limit": 512}


def test_naive_times_in_a_dst_gap_of_the_declared_zone_are_refused(ambr_station_zip):
    result = _do_records(
        ambr_station_zip, "2020-03-08T02:30:00.0000000,1", timezone="America/Los_Angeles"
    )

    assert result["error_code"] == "timestamp_nonexistent_local_time"
    assert result["error_context"]["row"] == 4


def test_a_declared_run_origin_anchors_time_hours(ambr_station_zip):
    origin = datetime(2020, 2, 26, 2, tzinfo=UTC)

    result = _do_records(
        ambr_station_zip,
        "2020-02-26T01:30:00.0000000,1",
        "2020-02-26T03:00:00.0000000,2",
        origin=origin,
        origin_kind="declared",
    )

    assert [r["time_hours"] for r in result["raw_records"]] == [-0.5, 1.0]
    assert result["metadata"]["origin_ts_utc"] == origin


def test_a_zip_that_no_longer_derives_the_stored_options_is_refused(ambr_station_zip):
    interpretation = plan_interpretation(ambr_station_zip(), "UTC", ["pH (pH)"])
    changed = ambr_station_zip(
        {"ambr250 Experiment.txt": b"ambr250 Experiment Data, Format Version 0.4\r\n\r\n"}
    )

    result = record_producer(interpretation, None, None).parse_to_raw(str(changed))

    assert result["error_code"] == "ambr_member_manifest_mismatch"
    assert result["raw_records"] == []


def test_only_the_ambr_timestamp_policy_is_current_for_the_ambr_parser(ambr_station_zip):
    interpretation = plan_interpretation(ambr_station_zip(), "UTC", ["pH (pH)"])
    foreign_policy = replace(interpretation, timestamp_policy="strict_iso8601_v1")

    result = record_producer(interpretation, None, None).parse_to_raw(str(ambr_station_zip()))

    assert is_current(interpretation)
    assert not is_current(foreign_policy)
    assert result["success"]
    with pytest.raises(ValueError, match="No record producer implements"):
        record_producer(foreign_policy, None, None)


def test_stored_options_that_are_not_an_ambr_option_set_are_refused(ambr_station_zip):
    interpretation = plan_interpretation(ambr_station_zip(), "UTC", ["pH (pH)"])
    broken = replace(interpretation, options="{}")

    result = record_producer(broken, None, None).parse_to_raw(str(ambr_station_zip()))

    assert result["error_code"] == "ambr_options_invalid"


@pytest.mark.parametrize(
    "interval",
    [
        {},
        {"start": "2020-02-26T00:00:00.0000000"},
        {"start": 1, "end": "2020-02-27T00:00:00.0000000"},
        {"start": "2020-02-26T00:00:00.0000000", "end": None},
        ["2020-02-26T00:00:00.0000000", "2020-02-27T00:00:00.0000000"],
    ],
)
def test_a_stored_interval_without_string_bounds_is_refused(ambr_station_zip, interval):
    path = ambr_station_zip()
    interpretation = plan_interpretation(
        path, "UTC", ["pH (pH)"], ("2020-02-26T00:00", "2020-02-27T00:00")
    )
    options = json.loads(interpretation.options)
    options["interval"] = interval
    broken = replace(interpretation, options=json.dumps(options))

    result = record_producer(broken, None, None).parse_to_raw(str(path))

    assert result["error_code"] == "ambr_options_invalid"


def test_a_zip_that_is_not_the_uploaded_zip_is_refused_with_both_digests(ambr_station_zip):
    path = ambr_station_zip()
    interpretation = plan_interpretation(path, "UTC", ["pH (pH)"])
    actual = sha256_hex(path.read_bytes())
    producer = record_producer(interpretation, None, None)

    read = producer.parse_to_raw(str(path), expected_checksum=actual)
    refused = producer.parse_to_raw(str(path), expected_checksum=sha256_hex(b"uploaded"))

    assert read["success"]
    assert refused["raw_records"] == []
    assert refused["error_code"] == "source_checksum_mismatch"
    assert refused["error_context"] == {
        "expected_checksum": sha256_hex(b"uploaded"),
        "actual_checksum": actual,
    }


def test_ambr_refuses_a_reset_clock_before_storing_any_readings(ambr_station_zip):
    path = ambr_station_zip({DO_MEMBER: _do_history("2000-01-01T01:00:00.0000000,5")})
    producer = ambr_producer.Ambr250Producer(
        plan_interpretation(path, "UTC", ["DO (% air sat.)"], None)
    )
    producer.uploaded_at = datetime(2026, 1, 1, tzinfo=UTC)
    result = producer.parse_to_raw(str(path))
    assert result["error_code"] == "clock_review_required"
    assert result["raw_records"] == []
