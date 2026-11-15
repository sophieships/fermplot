"""Contract tests for strict, timezone-aware source timestamp interpretation."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.core.csv_processor import CSVProcessor
from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.core.strict_timestamp import TimestampParseError, parse_timestamp


def _parse(raw: str, timezone: str | None = "America/Los_Angeles"):
    return parse_timestamp(
        raw,
        current_interpretation("timeseries", timezone),
        row_number=2,
        column_name="Timestamp",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2025-01-15T08:00:00", datetime(2025, 1, 15, 16, tzinfo=UTC)),
        ("2025-07-15T08:00:00", datetime(2025, 7, 15, 15, tzinfo=UTC)),
    ],
)
def test_naive_los_angeles_timestamps_apply_both_dst_offsets(raw, expected):
    parsed = _parse(raw)

    assert parsed.utc == expected
    assert parsed.timezone == "America/Los_Angeles"
    assert parsed.source_offset is None


def test_offset_aware_and_named_zone_inputs_name_the_same_instant():
    named = _parse("2025-07-15T08:00:00")
    aware = _parse("2025-07-15T08:00:00-07:00")

    assert named.utc == aware.utc
    assert aware.timezone is None
    assert aware.source_offset == "-07:00"


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("2025-03-09T02:30:00", "timestamp_nonexistent_local_time"),
        ("2025-11-02T01:30:00", "timestamp_ambiguous_local_time"),
    ],
)
def test_dst_transition_wall_times_are_coded_rejections(raw, code):
    with pytest.raises(TimestampParseError) as caught:
        _parse(raw)

    assert caught.value.code == code
    assert caught.value.context["row"] == 2


@pytest.mark.parametrize(
    ("raw", "timezone"),
    [("0001-01-01T00:00:00+01:00", None), ("9999-12-31T23:00:00", "America/Los_Angeles")],
)
def test_an_instant_outside_the_representable_dates_is_a_coded_rejection(raw, timezone):
    with pytest.raises(TimestampParseError) as caught:
        _parse(raw, timezone)

    assert caught.value.code == "timestamp_format_invalid"
    assert caught.value.context["value"] == raw


def test_naive_timestamp_without_declared_zone_is_coded_rejection():
    with pytest.raises(TimestampParseError) as caught:
        _parse("2025-01-15T08:00:00", timezone=None)

    assert caught.value.code == "timestamp_timezone_required"


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("01/02/2026 03:04", "timestamp_locale_ambiguous"),
        ("2026/01/02 03:04", "timestamp_format_invalid"),
        ("2026-02-30T03:04:00", "timestamp_format_invalid"),
    ],
)
def test_unenumerated_or_ambiguous_formats_are_coded_rejections(raw, code):
    with pytest.raises(TimestampParseError) as caught:
        _parse(raw)

    assert caught.value.code == code


def test_mixed_date_formats_fail_at_the_offending_csv_row(tmp_path):
    path = tmp_path / "mixed.csv"
    path.write_text(
        "Timestamp,OD 600\n2026-01-02T03:04:00,0.1\n01/02/2026 03:04,0.2\n",
        encoding="utf-8",
    )
    result = CSVProcessor(
        db=None,
        require_db=False,
        interpretation=current_interpretation("timeseries", "UTC"),
    ).parse_to_raw(str(path))

    assert result["success"] is False
    assert result["error_code"] == "timestamp_locale_ambiguous"
    assert result["error_context"]["row"] == 3
    assert result["raw_records"] == []


@pytest.mark.parametrize(
    "raw",
    [
        "2025-01-15T08:00:00",
        "2025-04-15 08:15:30",
        "2025-07-15T08:00:00.123456",
        "2025-10-15T23:59:59",
    ],
)
def test_raw_value_and_declared_zone_reproduce_persisted_utc(raw):
    first = _parse(raw)
    replay = parse_timestamp(
        raw,
        current_interpretation("timeseries", first.timezone),
        row_number=999,
        column_name="replay",
    )

    assert replay.utc == first.utc


def test_interpretation_fingerprint_changes_for_every_identity_dimension():
    base = current_interpretation("timeseries", "UTC")
    variants = {
        base.fingerprint,
        replace(base, kind="assay").fingerprint,
        replace(base, timezone="America/Los_Angeles").fingerprint,
        replace(base, timestamp_policy="strict_iso8601_v2").fingerprint,
        replace(base, parser_version="fermplot_csv_v4").fingerprint,
        replace(base, options='{"channels":["pH (pH)"]}').fingerprint,
        replace(base, options='{"channels":["DO (% air sat.)"]}').fingerprint,
    }

    assert len(variants) == 7


def test_csv_interpretation_fingerprint_keeps_its_stored_bytes():
    profile = replace(
        current_interpretation("timeseries", "Europe/Berlin"), parser_version="fermplot_csv_v2"
    )

    assert profile.fingerprint == (
        "4a581adbfcbc3345c7ace07c2d638fa02b4166974ab705527963a69b66499374"
    )


def test_unavailable_stored_parser_profile_is_coded_before_parsing(tmp_path):
    path = tmp_path / "legacy.csv"
    path.write_text("Time (h),OD 600\n0,0.1\n", encoding="utf-8")
    legacy = SourceInterpretation(
        kind="timeseries",
        timezone="UTC",
        timestamp_policy="legacy_pandas_infer_utc_v1",
        parser_version="fermplot_csv_legacy_v1",
    )

    result = CSVProcessor(
        db=None,
        require_db=False,
        interpretation=legacy,
    ).parse_to_raw(str(path))

    assert result["success"] is False
    assert result["error_code"] == "source_interpretation_unsupported"


def test_a_timestamp_policy_the_parser_does_not_implement_is_refused():
    profile = replace(
        current_interpretation("timeseries", "UTC"), timestamp_policy="strict_iso8601_v9"
    )

    with pytest.raises(TimestampParseError) as refused:
        parse_timestamp("2025-01-01T08:00:00Z", profile, row_number=2, column_name="Timestamp")

    assert refused.value.code == "source_interpretation_unsupported"
    assert refused.value.rule == (
        "requires unavailable parser profile 'fermplot_csv_v3'/'strict_iso8601_v9'"
    )
