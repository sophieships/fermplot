"""CSV parsing utilities for multi-frequency bioprocess measurements."""

import hashlib
import io
import json
import logging
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any, ClassVar, Optional

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.duplicate_timestamps import DuplicateTimestampError
from app.core.elapsed import elapsed_hours, elapsed_origin, project_instant
from app.core.numeric_cells import CellReading, read_cell
from app.core.parse_refusal_codes import (
    CLOCK_RESTART,
    CSV_PARSE_INVALID,
    NON_FINITE_VALUE,
    TIME_MISSING,
    TIME_NOT_NUMERIC,
    VALUE_NOT_NUMERIC,
)
from app.core.record_producers import (
    OriginKind,
    ParseResult,
    RawRecord,
    implements,
    stated_unit,
    unsupported_interpretation_result,
)
from app.core.source_file import read_source_bytes
from app.core.source_interpretation import (
    CURRENT_PARSER_VERSION,
    CURRENT_TIMESTAMP_POLICY,
    SourceInterpretation,
    current_interpretation,
)
from app.core.strict_timestamp import ParsedTimestamp, parse_timestamp
from app.kernel.refusals import CodedError
from app.models.domain import MeasurementType, ValueCondition
from app.services.metric_resolver import TRAILING_HEADER_UNIT, MetricResolver

logger = logging.getLogger(__name__)

CSV_TIME_COLUMN_MISSING = "csv_time_column_missing"
CSV_COLUMN_BEFORE_TIME = "csv_column_before_time"
REPORTED_HEADER_LIMIT = 20
# pandas suffixes duplicate headers with ".1", ".2"; both patterns accept that.
TIME_HOURS_HEADER = re.compile(r"^\s*﻿?time\s*\(h\)(?:\.\d+)?\s*$", re.IGNORECASE)
TIMESTAMP_HEADER = re.compile(r"^\s*timestamp(?:\.\d+)?\s*$", re.IGNORECASE)
PANDAS_ERROR_LINE = re.compile(r"\bline (\d+)")
HEADER_UNIT = re.compile(r"\(([^)]+)\)|\[([^\]]+)\]")


class CsvRefusal(CodedError, ValueError):
    """Raised when the file cannot be read in full; ``code`` names the rule it broke."""


def _cell_refusal(
    code: str,
    rule: str,
    *,
    row_index: int,
    column_name: str,
    field: str,
    text: str,
    **extra: object,
) -> CsvRefusal:
    """Name the cell that refuses the file by its row, column and source text."""
    return CsvRefusal(
        f"Row {_row(row_index)}, column {column_name!r}: {field} {text!r} {rule}",
        code=code,
        context={
            "row": _row(row_index),
            "row_index": row_index,
            "column": column_name,
            "field": field,
            "value": text,
            **extra,
        },
    )


def _row(row_index: int) -> int:
    """Number a data row as a spreadsheet does, the header being row 1."""
    return row_index + 2


def _refusal(code: str, error: Exception, context: dict[str, Any] | None) -> ParseResult:
    """Return the failed parse result for one refusal of the whole file."""
    result: ParseResult = {
        "success": False,
        "error": str(error),
        "error_code": code,
        "raw_records": [],
        "metadata": {},
    }
    if context is not None:
        result["error_context"] = context
    return result


def _read_value(text: str, *, row_index: int, column_name: str) -> float | None:
    """Return a value cell's number, or None when the cell is missing.

    Raises:
        CsvRefusal: If the cell is not a number or not finite.
    """
    reading, value = read_cell(text)
    if reading is CellReading.NON_FINITE:
        raise _cell_refusal(
            NON_FINITE_VALUE,
            "must be a finite number",
            row_index=row_index,
            column_name=column_name,
            field="value",
            text=text,
        )
    if reading is CellReading.NOT_NUMERIC:
        raise _cell_refusal(
            VALUE_NOT_NUMERIC,
            "is not a number",
            row_index=row_index,
            column_name=column_name,
            field="value",
            text=text,
        )
    return value


def _read_elapsed_hours(texts: Sequence[str], column_name: str) -> list[float | None]:
    """Read every cell of a ``Time (h)`` column; a missing cell reads as None.

    Raises:
        CsvRefusal: If a cell is not a finite number, or is earlier than the cell above.
    """
    hours: list[float | None] = []
    previous: tuple[int, str, float] | None = None
    for row_index, text in enumerate(texts):
        reading, value = read_cell(text)
        if reading is CellReading.MISSING:
            hours.append(None)
            continue
        if reading is CellReading.NON_FINITE:
            raise _cell_refusal(
                NON_FINITE_VALUE,
                "must be a finite number",
                row_index=row_index,
                column_name=column_name,
                field="time_hours",
                text=text,
            )
        if value is None:
            raise _cell_refusal(
                TIME_NOT_NUMERIC,
                "is not a number of hours",
                row_index=row_index,
                column_name=column_name,
                field="time_hours",
                text=text,
            )
        if previous is not None and value < previous[2]:
            previous_row_index, previous_text, _ = previous
            raise _cell_refusal(
                CLOCK_RESTART,
                f"is earlier than {previous_text!r} in row {_row(previous_row_index)}",
                row_index=row_index,
                column_name=column_name,
                field="time_hours",
                text=text,
                previous_row=_row(previous_row_index),
                previous_value=previous_text,
            )
        previous = (row_index, text, value)
        hours.append(value)
    return hours


def _fallback_code(column_name: str) -> str:
    """Return the review code for a column whose standardized name is empty.

    Upload resolution statuses and stored metric mappings hold this code, so the SHA-1
    prefix stays: a new digest would stop a re-upload of the column matching its mapping.
    """
    digest = hashlib.sha1(column_name.encode("utf-8"), usedforsecurity=False)
    return f"unknown_{digest.hexdigest()[:8]}"


def _update_time_range(summary: dict[str, Any], time_hours: float) -> None:
    """Track per-column time bounds while parsing raw records."""
    if summary["time_range"] is None:
        summary["time_range"] = [time_hours, time_hours]
    else:
        summary["time_range"][0] = min(summary["time_range"][0], time_hours)
        summary["time_range"][1] = max(summary["time_range"][1], time_hours)
    summary["point_count"] += 1


def _time_kind(header: str) -> str | None:
    """Return the kind of time a header names, or None for a measurement column."""
    if TIME_HOURS_HEADER.search(header):
        return "hours"
    if TIMESTAMP_HEADER.search(header):
        return "timestamp"
    return None


class CSVProcessor:
    """Parse bioprocess CSV files with multiple time columns and sampling rates."""

    parser_version = CURRENT_PARSER_VERSION
    timestamp_policy = CURRENT_TIMESTAMP_POLICY
    source_format: ClassVar[str] = "CSV"
    column_noun: ClassVar[str] = "columns"

    def __init__(
        self,
        db: Optional[Session] = None,
        require_db: bool = True,
        *,
        allow_metric_creation: bool = True,
        interpretation: SourceInterpretation | None = None,
        origin_ts_utc: datetime | None = None,
        origin_kind: OriginKind | None = None,
    ) -> None:
        self.db = db
        self.require_db = require_db
        self.allow_metric_creation = allow_metric_creation
        self.interpretation = interpretation or current_interpretation("timeseries", None)
        self.origin_ts_utc = origin_ts_utc
        self.origin_kind = origin_kind
        self.resolver = MetricResolver(db) if db else None

    @classmethod
    def for_interpretation(
        cls,
        db: Session,
        interpretation: SourceInterpretation,
        origin_ts_utc: datetime | None,
        origin_kind: OriginKind | None,
    ) -> "CSVProcessor":
        """Build the ingestion pipeline's parser and column resolver for one source."""
        return cls(
            db=db,
            require_db=True,
            allow_metric_creation=False,
            interpretation=interpretation,
            origin_ts_utc=origin_ts_utc,
            origin_kind=origin_kind,
        )

    def parse_to_raw(self, file_path: str, *, expected_checksum: str | None = None) -> ParseResult:
        """Read a tidy CSV into raw records without metric resolution, or refuse it whole.

        Returns:
            Dict with 'success', 'raw_records' and 'metadata'. A refusal has 'success'
            False, 'error', a stable 'error_code' naming the rule, and 'error_context';
            where one cell is at fault the context names its row, column and text.
        """
        if not implements(self, self.interpretation):
            return unsupported_interpretation_result(self.interpretation)
        try:
            data, _ = read_source_bytes(file_path, expected_checksum)
            if b"\x00" in data:
                raise CsvRefusal(
                    "The file holds a NUL byte",
                    code=CSV_PARSE_INVALID,
                    context={
                        "failure": "nul_byte",
                        "line": data.count(b"\n", 0, data.index(b"\x00")) + 1,
                    },
                )
            texts = pd.read_csv(
                io.BytesIO(data),
                dtype=str,
                keep_default_na=False,
                encoding="utf-8-sig",
            )
            return self._read_table(texts)
        except CodedError as e:
            logger.info("CSV parse refused the file: %s", e)
            return _refusal(e.code, e, e.context)
        except pd.errors.ParserError as e:
            logger.info("CSV parse could not tokenize the file: %s", e)
            line = PANDAS_ERROR_LINE.search(str(e))
            return _refusal(
                CSV_PARSE_INVALID,
                e,
                {"failure": "tokenize", "line": int(line[1]) if line else None},
            )
        except (ValueError, KeyError) as e:
            logger.error(f"CSV raw parsing failed: {e}", exc_info=True)
            return _refusal(CSV_PARSE_INVALID, e, None)

    def _read_table(self, texts: pd.DataFrame) -> ParseResult:
        """Read every cell of the decoded table into raw records.

        Raises:
            CsvRefusal: If any cell or column does not fit the tidy layout.
            TimestampParseError: If a timestamp cell breaks the strict policy.
            DuplicateTimestampError: If one column repeats a source instant.
        """
        # pandas turns the first column into the index when data rows carry one more
        # field than the header, so the row positions below would be index labels.
        if not isinstance(texts.index, pd.RangeIndex):
            raise CsvRefusal(
                "CSV data rows have more fields than the header",
                code=CSV_PARSE_INVALID,
                context={"failure": "extra_fields", "header_fields": len(texts.columns)},
            )
        columns = [str(column) for column in texts.columns]
        time_groups = self._identify_time_groups(texts)
        relative_origin = self._declared_relative_origin(time_groups)

        raw_records: list[RawRecord] = []
        timestamp_records: list[tuple[RawRecord, datetime]] = []
        variable_summaries: dict[str, dict[str, Any]] = {}
        first_row_at_instant: dict[tuple[str, Any], int] = {}

        for time_col_idx, group in time_groups.items():
            kind = group["kind"]
            time_column = columns[time_col_idx]
            time_texts = texts.iloc[:, time_col_idx].tolist()
            times: Sequence[float | ParsedTimestamp | None] = (
                _read_elapsed_hours(time_texts, time_column)
                if kind == "hours"
                else self._read_timestamps(time_texts, time_column)
            )
            for var_col_idx in group["variables"]:
                column_name = columns[var_col_idx]
                unit = self.extract_unit(column_name)
                summary = variable_summaries.setdefault(
                    column_name,
                    {
                        "column_name": column_name,
                        "unit": unit,
                        "point_count": 0,
                        "time_range": None,
                    },
                )
                if summary["unit"] is None and unit is not None:
                    summary["unit"] = unit

                value_texts = texts.iloc[:, var_col_idx].tolist()
                for row_idx, (time_text, value_text, time_value) in enumerate(
                    zip(time_texts, value_texts, times, strict=True)
                ):
                    value_numeric = _read_value(
                        value_text, row_index=row_idx, column_name=column_name
                    )
                    if value_numeric is None:
                        continue
                    if time_value is None:
                        raise _cell_refusal(
                            TIME_MISSING,
                            f"is missing for the reading in column {column_name!r}",
                            row_index=row_idx,
                            column_name=time_column,
                            field="time_hours" if kind == "hours" else "timestamp",
                            text=time_text,
                            value_column=column_name,
                        )

                    record: RawRecord = {
                        "row_index": row_idx,
                        "column_name": column_name,
                        "column_position": var_col_idx,
                        "time_column_position": time_col_idx,
                        "coordinate_frame": (
                            "source_relative" if kind == "hours" else "absolute_utc"
                        ),
                        "value_raw": value_text,
                        "value_numeric": value_numeric,
                        "value_condition": ValueCondition.FINITE.value,
                        "unit_raw": unit,
                        "time_raw": time_text,
                        "time_hours": 0.0,
                        "ts_utc": None,
                        "raw_metadata": None,
                    }

                    if isinstance(time_value, ParsedTimestamp):
                        instant_key = (column_name, time_value.utc)
                        first_row_index = first_row_at_instant.get(instant_key)
                        if first_row_index is not None:
                            raise DuplicateTimestampError(
                                column_name=column_name,
                                ts_utc=time_value.utc,
                                first_row_index=first_row_index,
                                second_row_index=row_idx,
                            )
                        first_row_at_instant[instant_key] = row_idx
                        record["ts_utc"] = time_value.utc
                        record["timestamp_timezone"] = time_value.timezone
                        record["source_offset"] = time_value.source_offset
                        record["raw_metadata"] = {
                            "timestamp_timezone": time_value.timezone,
                            "source_offset": time_value.source_offset,
                        }
                        timestamp_records.append((record, time_value.utc))
                        continue

                    record["time_hours"] = time_value
                    if relative_origin is not None:
                        record["ts_utc"] = project_instant(time_value, relative_origin)
                        record["time_source"] = "projected"
                        record["raw_metadata"] = {"time_source": "projected"}
                    raw_records.append(record)
                    _update_time_range(summary, time_value)

        origin = elapsed_origin(
            self.origin_ts_utc,
            (instant for _, instant in timestamp_records),
            declared=self.origin_kind == "declared",
        )
        for rec, instant in timestamp_records:
            rec["time_hours"] = 0.0 if origin is None else elapsed_hours(instant, origin)
            raw_records.append(rec)
            _update_time_range(variable_summaries[rec["column_name"]], rec["time_hours"])

        metadata = {
            "total_rows": len(texts),
            "original_columns": columns,
            "time_columns_found": len(time_groups),
            "variables": list(variable_summaries.values()),
            "origin_provenance": self._origin_provenance(time_groups),
            "origin_candidate_ts_utc": min(
                (instant for _, instant in timestamp_records),
                default=None,
            ),
            "origin_ts_utc": origin,
        }

        return {
            "success": True,
            "raw_records": raw_records,
            "metadata": metadata,
        }

    def _read_timestamps(
        self, texts: Sequence[str], column_name: str
    ) -> list[ParsedTimestamp | None]:
        """Parse every cell of a timestamp column; a missing cell reads as None.

        Raises:
            TimestampParseError: If a cell breaks the strict timestamp policy.
        """
        return [
            None
            if read_cell(text)[0] is CellReading.MISSING
            else parse_timestamp(
                text,
                self.interpretation,
                row_number=_row(row_index),
                column_name=column_name,
            )
            for row_index, text in enumerate(texts)
        ]

    def _identify_time_groups(self, texts: pd.DataFrame) -> dict[int, dict[str, Any]]:
        """Map each time column to the non-empty measurement columns on its right.

        Raises:
            CsvRefusal: If no header names a time column, or a column holding data has
                no time column on its left.
        """
        headers = [str(column) for column in texts.columns]
        kinds = [_time_kind(header) for header in headers]
        if not any(kinds):
            raise CsvRefusal(
                "The header has no 'Time (h)' or 'Timestamp' column",
                code=CSV_TIME_COLUMN_MISSING,
                context={
                    "headers": headers[:REPORTED_HEADER_LIMIT],
                    "header_count": len(headers),
                },
            )
        time_groups: dict[int, dict[str, Any]] = {}
        excluded = (
            set(json.loads(self.interpretation.options).get("excluded_columns", ()))
            if self.interpretation.options is not None
            else set()
        )
        current_time_col = None
        for i, (header, kind) in enumerate(zip(headers, kinds, strict=True)):
            if kind is not None:
                current_time_col = i
                time_groups[i] = {"kind": kind, "variables": []}
            elif header not in excluded and texts.iloc[:, i].str.strip().ne("").any():
                if current_time_col is None:
                    raise CsvRefusal(
                        f"Column {header!r} comes before the first time column",
                        code=CSV_COLUMN_BEFORE_TIME,
                        context={"column": header, "column_position": i},
                    )
                time_groups[current_time_col]["variables"].append(i)

        if excluded:
            return {index: group for index, group in time_groups.items() if group["variables"]}
        return time_groups

    def _declared_relative_origin(self, time_groups: dict[int, dict[str, Any]]) -> datetime | None:
        """Return the declared anchor only for an entirely relative source."""
        if (
            self.origin_kind == "declared"
            and self._origin_provenance(time_groups) == "relative_frame"
        ):
            return self.origin_ts_utc
        return None

    @staticmethod
    def _origin_provenance(time_groups: dict[int, dict[str, Any]]) -> str | None:
        """Identify a source whose usable time columns are all relative-only."""
        kinds = {group["kind"] for group in time_groups.values()}
        return "relative_frame" if kinds == {"hours"} else None

    def column_label(self, column_name: str) -> str:
        """Return the CSV header, which is already the column's own name."""
        return column_name

    def extract_unit(self, column_name: str) -> Optional[str]:
        """Extract the unit symbol from the first parenthetical or bracket in a column header.

        The text is kept as every reader keeps it (``stated_unit``): trimmed, and cut to the
        width of both columns that store it (``measurements_raw.unit_raw`` and
        ``metric_mappings.unit_symbol_raw``).
        """
        match = HEADER_UNIT.search(column_name)
        return stated_unit(match.group(1) or match.group(2)) if match else None

    def _standardize_name(self, column_name: str) -> str:
        """Convert column name to snake_case identifier, stripping units."""
        name = HEADER_UNIT.sub("", column_name)
        name = name.strip().lower()
        name = re.sub(r"[^\w\s]", "", name)
        name = re.sub(r"\s+", "_", name)
        return name

    def _normalize_alias(self, column_name: str) -> str:
        """Normalize column name for alias matching (strip a trailing unit)."""
        normalized = TRAILING_HEADER_UNIT.sub("", column_name)
        return normalized.strip()

    def _build_alternative_names(self, column_name: str) -> list[str]:
        """Build alternative names for auto-created metrics."""
        aliases = []
        raw = column_name.strip()
        if raw:
            aliases.append(raw)

        normalized = self._normalize_alias(column_name)
        if normalized and normalized.lower() != raw.lower():
            aliases.append(normalized)

        return aliases

    def resolve_variable(self, column_name: str | object) -> tuple[str, str, list[str] | None]:
        """Resolve column to canonical metric.

        Returns:
            Tuple of (variable_name, status, candidates) where status is
            'resolved', 'fuzzy', 'auto_created', 'ambiguous', 'unresolved', or 'fallback'.
            Only an exact catalogue match is 'resolved'; a single candidate above the
            fuzzy threshold is 'fuzzy' and names its candidates.
        """
        column_name = str(column_name)
        if self.resolver is None or self.db is None:
            if self.require_db:
                raise RuntimeError(
                    f"Database session required for metric resolution of '{column_name}'"
                )
            logger.warning(f"No database session for metric resolution of '{column_name}'")
            return (self._standardize_name(column_name), "fallback", None)

        result = self.resolver.resolve(column_name)

        if result.metric is not None and result.confidence < 100.0:
            return (result.metric.code, "fuzzy", [c[0].code for c in result.candidates])
        if result.metric is not None:
            return (result.metric.code, "resolved", None)
        elif len(result.candidates) > 1:
            review_code = self._standardize_name(column_name) or _fallback_code(column_name)
            return (review_code, "ambiguous", [c[0].code for c in result.candidates])
        else:
            new_code = self._standardize_name(column_name)
            if not new_code:
                fallback_code = _fallback_code(column_name)
                logger.warning(
                    f"Column '{repr(column_name)}' produced empty code; "
                    f"using fallback '{fallback_code}'"
                )
                status = "fallback" if self.allow_metric_creation else "unresolved"
                return (fallback_code, status, None)
            if not self.allow_metric_creation:
                return (new_code, "unresolved", None)

            new_metric = MeasurementType(
                code=new_code,
                name=column_name,
                is_timeseries=True,
                is_reviewed=False,
                is_active=True,
                method=None,
                basis=None,
                wavelength=None,
                assay_type=None,
                alternative_names=self._build_alternative_names(column_name),
            )
            try:
                # begin_nested so an IntegrityError here does not abort the ingestion transaction.
                with self.db.begin_nested():
                    self.db.add(new_metric)
                    self.db.flush()
                return (new_code, "auto_created", None)
            except IntegrityError as e:
                error_str = str(e).lower()
                if "unique" not in error_str and "duplicate" not in error_str:
                    logger.error(f"Unexpected IntegrityError creating metric {new_code}: {e}")
                    raise

                existing = (
                    self.db.query(MeasurementType).filter(MeasurementType.code == new_code).first()
                )
                if existing is not None:
                    return (existing.code, "resolved", None)
                logger.error(
                    f"Data integrity issue: metric {new_code} not found after IntegrityError"
                )
                return (new_code, "fallback", None)
