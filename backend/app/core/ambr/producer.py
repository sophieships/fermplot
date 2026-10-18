"""Record producer for ambr250 station ZIPs (parser version ``ambr250_pegasus003_v1``)."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Self

from sqlalchemy.orm import Session

from app.core.ambr.history import HEADER_LINES, classify_value, parse_tick, read_history
from app.core.ambr.options import (
    ADAPTER_VERSION,
    TIMESTAMP_POLICY,
    StationPlan,
    channel_token,
    plan_station,
)
from app.core.ambr.package import StationPackage
from app.core.ambr.refusal import AmbrRefusal, echo
from app.core.csv_processor import CSVProcessor
from app.core.duplicate_timestamps import DuplicateTimestampError
from app.core.record_producers import (
    OriginKind,
    ParseResult,
    RawRecord,
    unsupported_interpretation_result,
)
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import (
    TIMESTAMP_FORMAT_INVALID,
    TimestampParseError,
    localize_strict,
)

logger = logging.getLogger(__name__)

UNIT_RAW_LIMIT = 50
MAX_RECORDS = 2_000_000


def _failure(code: str, message: str, context: dict[str, Any]) -> ParseResult:
    return {
        "success": False,
        "error": message,
        "error_code": code,
        "error_context": context,
        "raw_records": [],
        "metadata": {},
    }


class Ambr250Producer:
    """Read the selected history members of an ambr250 station ZIP into raw records."""

    parser_version = ADAPTER_VERSION
    timestamp_policy = TIMESTAMP_POLICY
    source_format = "ambr250"
    column_noun = "channels"

    def __init__(
        self,
        db: Session | None,
        interpretation: SourceInterpretation,
        origin_ts_utc: datetime | None = None,
        origin_kind: OriginKind | None = None,
    ) -> None:
        self.db = db
        self.interpretation = interpretation
        self.origin_ts_utc = origin_ts_utc
        self.origin_kind = origin_kind
        self._descriptors: dict[str, dict[str, str | None]] | None = None

    @classmethod
    def for_interpretation(
        cls,
        db: Session,
        interpretation: SourceInterpretation,
        origin_ts_utc: datetime | None,
        origin_kind: OriginKind | None,
    ) -> Self:
        """Build the producer for one stored station interpretation and run origin."""
        return cls(db, interpretation, origin_ts_utc, origin_kind)

    def _stored_options(self) -> dict[str, Any]:
        try:
            options = json.loads(self.interpretation.options or "")
            station = options["station"]
            channels = options["channels"]
            interval = options["interval"]
            members = options["members"]
        except (ValueError, TypeError, KeyError) as exc:
            raise AmbrRefusal(
                "ambr_options_invalid",
                f"Stored interpretation options are not an ambr250 option set: {echo(str(exc))}",
                {},
            ) from exc
        if (
            not isinstance(station, str)
            or not isinstance(channels, list)
            or not isinstance(members, list)
            or not (
                interval is None
                or (
                    isinstance(interval, dict)
                    and isinstance(interval.get("start"), str)
                    and isinstance(interval.get("end"), str)
                )
            )
        ):
            raise AmbrRefusal(
                "ambr_options_invalid", "Stored interpretation options have the wrong shape", {}
            )
        return options

    def _channel_descriptors(self) -> dict[str, dict[str, str | None]]:
        if self._descriptors is None:
            options = self._stored_options()
            self._descriptors = {
                channel_token(member["path"], options["station"], member["variable_key"]): member
                for member in options["members"]
            }
        return self._descriptors

    def resolve_variable(self, column_name: str) -> tuple[str, str, list[str] | None]:
        """Resolve a channel token through its catalog VariableKey to a metric code."""
        variable_key = self._channel_descriptors()[column_name]["variable_key"]
        return CSVProcessor(
            db=self.db, require_db=True, allow_metric_creation=False
        ).resolve_variable(variable_key)

    def extract_unit(self, column_name: str) -> str | None:
        """Return the catalog UNITS of a channel token, clamped to the stored width."""
        units = self._channel_descriptors()[column_name]["units"]
        return units[:UNIT_RAW_LIMIT] if units else None

    def column_label(self, column_name: str) -> str:
        """Return the catalog VariableKey a channel token stands for."""
        return str(self._channel_descriptors()[column_name]["variable_key"])

    def _replan(self, package: StationPackage) -> StationPlan:
        options = self._stored_options()
        stored_interval = options["interval"]
        plan = plan_station(
            package,
            options["channels"],
            None
            if stored_interval is None
            else (stored_interval["start"], stored_interval["end"]),
        )
        if plan.options_text != self.interpretation.options:
            raise AmbrRefusal(
                "ambr_member_manifest_mismatch",
                "The station ZIP no longer derives the options stored for this source",
                {
                    "stored_member_manifest_digest": options.get("member_manifest_digest"),
                    "derived_member_manifest_digest": json.loads(plan.options_text)[
                        "member_manifest_digest"
                    ],
                },
            )
        return plan

    def parse_to_raw(self, file_path: str) -> ParseResult:
        """Parse the stored station ZIP into raw records, one channel per selected member.

        Returns:
            A successful result with every record of every selected member inside the
            interval, or a failure carrying the refusal's code and context.
        """
        if not self.interpretation.is_current:
            return unsupported_interpretation_result(self.interpretation)
        timezone = self.interpretation.timezone
        if not timezone:
            return _failure(
                "ambr_timezone_required",
                "An ambr250 station import needs a declared timezone",
                {},
            )
        try:
            with StationPackage(file_path) as package:
                plan = self._replan(package)
                return self._parse(package, plan, timezone)
        except AmbrRefusal as e:
            logger.error("ambr250 parse refused the station ZIP: %s", e)
            return _failure(e.code, e.message, e.context)
        except (TimestampParseError, DuplicateTimestampError) as e:
            logger.error("ambr250 parse rejected a timestamp: %s", e)
            return _failure(e.code, str(e), e.context)

    def _parse(self, package: StationPackage, plan: StationPlan, timezone: str) -> ParseResult:
        records: list[RawRecord] = []
        instants: list[datetime] = []
        variables: list[dict[str, Any]] = []
        total_rows = 0
        for descriptor in plan.members:
            path = str(descriptor["path"])
            variable_key = str(descriptor["variable_key"])
            token = channel_token(path, plan.station, variable_key)
            units = descriptor["units"]
            unit_raw = units[:UNIT_RAW_LIMIT] if units else None
            summary: dict[str, Any] = {
                "column_name": token,
                "variable_key": variable_key,
                "member": path,
                "unit": unit_raw,
                "point_count": 0,
                "time_range": None,
                "interval_excluded": 0,
            }
            variables.append(summary)
            first_at_instant: dict[datetime, tuple[int, str]] = {}
            shown_key, shown_path = echo(variable_key), echo(path)
            _, history = read_history(package.read(path), path)
            for record in history:
                total_rows += 1
                tick = parse_tick(record.time_token)
                if tick is None:
                    raise TimestampParseError(
                        code=TIMESTAMP_FORMAT_INVALID,
                        raw=echo(record.time_token),
                        row_number=record.ordinal + HEADER_LINES + 1,
                        column_name=shown_key,
                        rule="does not match the ambr250 YYYY-MM-DDTHH:MM:SS.fffffff grammar",
                    )
                if plan.interval is not None and not (
                    plan.interval[0] <= tick < plan.interval[1]
                ):
                    summary["interval_excluded"] += 1
                    continue
                ts_utc = localize_strict(
                    tick.floor,
                    timezone,
                    raw=record.time_token,
                    row_number=record.ordinal + HEADER_LINES + 1,
                    column_name=shown_key,
                )
                earlier = first_at_instant.get(ts_utc)
                if earlier is not None:
                    first_index, first_token = earlier
                    if first_token == record.time_token:
                        raise DuplicateTimestampError(
                            column_name=token,
                            ts_utc=ts_utc,
                            first_row_index=first_index,
                            second_row_index=record.ordinal,
                        )
                    raise AmbrRefusal(
                        "ambr_submicrosecond_collision",
                        f"Channel {shown_key!r} in {shown_path!r} has two timestamps within one "
                        f"microsecond at records {first_index} and {record.ordinal}",
                        {
                            "channel": token,
                            "variable_key": shown_key,
                            "member": shown_path,
                            "row_indexes": [first_index, record.ordinal],
                            "tokens": [first_token, record.time_token],
                        },
                    )
                first_at_instant[ts_utc] = (record.ordinal, record.time_token)

                classified = classify_value(record.value_token)
                if classified is None:
                    raise AmbrRefusal(
                        "ambr_value_invalid",
                        f"Channel {shown_key!r} in {shown_path!r} record {record.ordinal} has "
                        f"value {echo(record.value_token)!r}, which is not a number, NaN, "
                        "Infinity, -Infinity or empty",
                        {
                            "channel": token,
                            "variable_key": shown_key,
                            "member": shown_path,
                            "row_index": record.ordinal,
                            "token": echo(record.value_token),
                        },
                    )
                condition, number = classified
                if len(records) >= MAX_RECORDS:
                    raise AmbrRefusal(
                        "ambr_too_many_records",
                        f"The import has at least {len(records) + 1} records; the limit is "
                        f"{MAX_RECORDS}",
                        {"records": len(records) + 1, "limit": MAX_RECORDS},
                    )
                raw_metadata: dict[str, Any] = {
                    "timestamp_timezone": timezone,
                    "source_offset": None,
                }
                if record.annotation is not None:
                    raw_metadata["annotation"] = record.annotation
                records.append(
                    {
                        "row_index": record.ordinal,
                        "column_name": token,
                        "column_position": 1,
                        "time_column_position": 0,
                        "coordinate_frame": "absolute_utc",
                        "time_raw": record.time_token,
                        "time_hours": 0.0,
                        "ts_utc": ts_utc,
                        "value_raw": record.value_token,
                        "value_numeric": number,
                        "value_condition": condition.value,
                        "unit_raw": unit_raw,
                        "timestamp_timezone": timezone,
                        "source_offset": None,
                        "raw_metadata": raw_metadata,
                        "channel_descriptor": descriptor,
                    }
                )
                instants.append(ts_utc)

        base = self.origin_ts_utc
        if self.origin_kind != "declared" and instants:
            earliest = min(instants)
            if base is None or earliest < base:
                base = earliest
        by_token = {summary["column_name"]: summary for summary in variables}
        for raw in records:
            ts_utc = raw["ts_utc"]
            if base is not None and ts_utc is not None:
                raw["time_hours"] = (ts_utc - base).total_seconds() / 3600.0
            summary = by_token[raw["column_name"]]
            hours = raw["time_hours"]
            summary["point_count"] += 1
            if summary["time_range"] is None:
                summary["time_range"] = [hours, hours]
            else:
                summary["time_range"][0] = min(summary["time_range"][0], hours)
                summary["time_range"][1] = max(summary["time_range"][1], hours)

        return {
            "success": True,
            "raw_records": records,
            "metadata": {
                "total_rows": total_rows,
                "original_columns": [summary["column_name"] for summary in variables],
                "variables": variables,
                "skipped_non_numeric": 0,
                "skipped_time_parsing": 0,
                "skipped_values": [],
                "origin_provenance": None,
                "origin_candidate_ts_utc": min(instants, default=None),
                "origin_ts_utc": base,
            },
        }
