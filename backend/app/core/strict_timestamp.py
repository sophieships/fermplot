"""Strict timestamp parsing shared by time-series and assay ingestion."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.core.source_interpretation import CURRENT_TIMESTAMP_POLICY, SourceInterpretation
from app.kernel.refusals import CodedError

TIMESTAMP_FORMAT_INVALID = "timestamp_format_invalid"
TIMESTAMP_LOCALE_AMBIGUOUS = "timestamp_locale_ambiguous"
TIMESTAMP_TIMEZONE_REQUIRED = "timestamp_timezone_required"
TIMESTAMP_NONEXISTENT_LOCAL_TIME = "timestamp_nonexistent_local_time"
TIMESTAMP_AMBIGUOUS_LOCAL_TIME = "timestamp_ambiguous_local_time"
SOURCE_INTERPRETATION_UNSUPPORTED = "source_interpretation_unsupported"

# Slash-separated and compact numeric dates are excluded: they are locale-sensitive.
_ISO_TIMESTAMP = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})[T ]"
    r"(?P<hour>\d{2}):(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2})(?P<fraction>\.\d{1,6})?)?"
    r"(?P<offset>Z|[+-]\d{2}:\d{2})?$"
)
_NUMERIC_DATE = re.compile(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}(?:\D|$)")


@dataclass(frozen=True)
class ParsedTimestamp:
    """A UTC instant plus the provenance that actually interpreted it."""

    utc: datetime
    timezone: str | None
    source_offset: str | None


class TimestampParseError(CodedError, ValueError):
    """A deterministic timestamp rejection with a stable machine code."""

    def __init__(
        self,
        *,
        code: str,
        raw: str,
        row_number: int,
        column_name: str,
        rule: str,
    ) -> None:
        self.raw = raw
        self.row_number = row_number
        self.column_name = column_name
        self.rule = rule
        super().__init__(
            f"Row {row_number}, column {column_name!r}: timestamp {raw!r} {rule}",
            code=code,
            context={"row": row_number, "column": column_name, "value": raw, "rule": rule},
        )


def _reject(
    code: str,
    raw: str,
    row_number: int,
    column_name: str,
    rule: str,
) -> TimestampParseError:
    return TimestampParseError(
        code=code,
        raw=raw,
        row_number=row_number,
        column_name=column_name,
        rule=rule,
    )


def parse_iso(raw: str, *, row_number: int, column_name: str) -> datetime:
    """Return the naive or offset-aware datetime a strict ISO-8601 timestamp writes.

    Raises:
        TimestampParseError: If ``raw`` is a locale-ambiguous numeric date or is not
            strict ISO-8601.
    """
    match = _ISO_TIMESTAMP.fullmatch(raw)
    if match is None:
        if _NUMERIC_DATE.match(raw):
            raise _reject(
                TIMESTAMP_LOCALE_AMBIGUOUS,
                raw,
                row_number,
                column_name,
                "uses a locale-ambiguous numeric date",
            )
        raise _reject(
            TIMESTAMP_FORMAT_INVALID,
            raw,
            row_number,
            column_name,
            "does not match the strict ISO-8601 timestamp policy",
        )

    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise _reject(
            TIMESTAMP_FORMAT_INVALID,
            raw,
            row_number,
            column_name,
            "contains an invalid calendar date, time, or UTC offset",
        ) from exc


def _aware_candidate(local: datetime, zone: ZoneInfo, fold: int) -> datetime:
    """Attach a zone without ``replace(tzinfo=...)``, preserving DST validation."""
    return datetime(
        local.year,
        local.month,
        local.day,
        local.hour,
        local.minute,
        local.second,
        local.microsecond,
        tzinfo=zone,
        fold=fold,
    )


def _same_wall_time(left: datetime, right: datetime) -> bool:
    """Compare wall-clock fields without stripping timezone metadata via replace."""
    return (
        left.year,
        left.month,
        left.day,
        left.hour,
        left.minute,
        left.second,
        left.microsecond,
    ) == (
        right.year,
        right.month,
        right.day,
        right.hour,
        right.minute,
        right.second,
        right.microsecond,
    )


def localize_strict(
    local: datetime,
    timezone_name: str,
    *,
    raw: str,
    row_number: int,
    column_name: str,
) -> datetime:
    """Return the UTC instant of a naive wall time in an IANA zone.

    Raises:
        TimestampParseError: If the wall time falls in a DST gap or fold of the zone.
    """
    zone = ZoneInfo(timezone_name)
    candidates = (_aware_candidate(local, zone, 0), _aware_candidate(local, zone, 1))
    valid: list[datetime] = []
    for candidate in candidates:
        utc = candidate.astimezone(UTC)
        round_trip = utc.astimezone(zone)
        if _same_wall_time(round_trip, local):
            valid.append(utc)

    unique_instants = {candidate for candidate in valid}
    if not unique_instants:
        raise _reject(
            TIMESTAMP_NONEXISTENT_LOCAL_TIME,
            raw,
            row_number,
            column_name,
            f"does not exist in timezone {timezone_name!r} because of a DST transition",
        )
    if len(unique_instants) > 1:
        raise _reject(
            TIMESTAMP_AMBIGUOUS_LOCAL_TIME,
            raw,
            row_number,
            column_name,
            f"is ambiguous in timezone {timezone_name!r}; supply an explicit offset",
        )
    return unique_instants.pop()


def unsupported_profile(
    interpretation: SourceInterpretation,
    raw: str,
    *,
    row_number: int,
    column_name: str,
) -> TimestampParseError:
    """Return the refusal for a timestamp stored under a profile this runtime cannot reproduce."""
    return _reject(
        SOURCE_INTERPRETATION_UNSUPPORTED,
        raw,
        row_number,
        column_name,
        (
            "requires unavailable parser profile "
            f"{interpretation.parser_version!r}/{interpretation.timestamp_policy!r}"
        ),
    )


def parse_timestamp(
    value: object,
    interpretation: SourceInterpretation,
    *,
    row_number: int,
    column_name: str,
) -> ParsedTimestamp:
    """Parse one source timestamp under the stored strict interpretation profile."""
    raw = str(value).strip()
    if interpretation.timestamp_policy != CURRENT_TIMESTAMP_POLICY:
        raise unsupported_profile(
            interpretation, raw, row_number=row_number, column_name=column_name
        )

    parsed = parse_iso(raw, row_number=row_number, column_name=column_name)
    return place_timestamp(
        parsed,
        interpretation.timezone,
        raw=raw,
        row_number=row_number,
        column_name=column_name,
    )


def place_timestamp(
    parsed: datetime,
    timezone_name: str | None,
    *,
    raw: str,
    row_number: int,
    column_name: str,
) -> ParsedTimestamp:
    """Return a parsed timestamp's instant: by its own offset, else as a wall time in a zone.

    Raises:
        TimestampParseError: If the offset is invalid, the instant falls outside the dates
            a datetime holds, or a naive wall time has no zone or falls in a DST gap or
            fold of the zone.
    """
    try:
        if parsed.tzinfo is not None:
            offset = parsed.utcoffset()
            if offset is None:
                raise _reject(
                    TIMESTAMP_FORMAT_INVALID,
                    raw,
                    row_number,
                    column_name,
                    "contains an invalid UTC offset",
                )
            total_minutes = int(offset.total_seconds() // 60)
            sign = "+" if total_minutes >= 0 else "-"
            hours, minutes = divmod(abs(total_minutes), 60)
            return ParsedTimestamp(
                utc=parsed.astimezone(UTC),
                timezone=None,
                source_offset=f"{sign}{hours:02d}:{minutes:02d}",
            )

        if timezone_name is None:
            raise _reject(
                TIMESTAMP_TIMEZONE_REQUIRED,
                raw,
                row_number,
                column_name,
                "is naive but the upload declared no IANA timezone",
            )
        return ParsedTimestamp(
            utc=localize_strict(
                parsed,
                timezone_name,
                raw=raw,
                row_number=row_number,
                column_name=column_name,
            ),
            timezone=timezone_name,
            source_offset=None,
        )
    except OverflowError as exc:
        raise _reject(
            TIMESTAMP_FORMAT_INVALID,
            raw,
            row_number,
            column_name,
            "names an instant outside the range of representable dates",
        ) from exc
