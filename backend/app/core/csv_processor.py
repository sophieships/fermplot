"""CSV parsing utilities for multi-frequency bioprocess measurements."""

import hashlib
import logging
import re
from datetime import datetime
from typing import Any, Optional

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.duplicate_timestamps import DuplicateTimestampError
from app.core.elapsed import elapsed_hours, elapsed_origin, project_instant
from app.core.numeric_cells import CellReading, read_cell
from app.core.record_producers import OriginKind, ParseResult, unsupported_interpretation_result
from app.core.source_interpretation import (
    CURRENT_PARSER_VERSION,
    CURRENT_TIMESTAMP_POLICY,
    SourceInterpretation,
    current_interpretation,
)
from app.core.strict_timestamp import TimestampParseError, parse_timestamp
from app.models.domain import MeasurementType, ValueCondition
from app.services.metric_resolver import TRAILING_HEADER_UNIT, MetricResolver

logger = logging.getLogger(__name__)

NON_FINITE_ERROR_CODE = "non_finite_value"
CSV_PARSE_INVALID = "csv_parse_invalid"
REPORTED_SKIPPED_VALUE_LIMIT = 20
# pandas suffixes duplicate headers with ".1", ".2"; both patterns accept that.
TIME_HOURS_HEADER = re.compile(r"^\s*\ufeff?time\s*\(h\)(?:\.\d+)?\s*$", re.IGNORECASE)
TIMESTAMP_HEADER = re.compile(r"^\s*timestamp(?:\.\d+)?\s*$", re.IGNORECASE)
PANDAS_ERROR_LINE = re.compile(r"\bline (\d+)")
HEADER_UNIT = re.compile(r"\(([^)]+)\)|\[([^\]]+)\]")


class NonFiniteValueError(ValueError):
    """Raised when a measurement value or relative time parses to a non-finite float.

    Unparseable text is skipped and counted; ``inf`` parses as a number, so skipping it
    would hide a corrupt export behind a series that looks complete. The row and column
    travel with the error so the ingestion job can name them.
    """

    code = NON_FINITE_ERROR_CODE

    def __init__(
        self,
        *,
        row_number: int,
        row_index: int,
        column_name: str,
        field: str,
        raw: str,
    ) -> None:
        self.row_number = row_number
        self.row_index = row_index
        self.column_name = column_name
        self.field = field
        self.raw = raw
        super().__init__(
            f"Row {row_number}, column {column_name!r}: "
            f"{field} must be a finite number, got {raw!r}"
        )

    @property
    def context(self) -> dict[str, Any]:
        """Row and column detail for the ingestion job's structured error record."""
        return {
            "row": self.row_number,
            "row_index": self.row_index,
            "column": self.column_name,
            "field": self.field,
        }


def _skip(
    skipped: list[dict[str, Any]],
    *,
    row_index: int,
    column_name: str,
    field: str,
    text: str,
    reason: CellReading,
) -> None:
    """List one skipped cell, up to ``REPORTED_SKIPPED_VALUE_LIMIT`` entries."""
    if len(skipped) < REPORTED_SKIPPED_VALUE_LIMIT:
        skipped.append(
            {
                # One-based to match how a spreadsheet counts data rows.
                "row": row_index + 1,
                "row_index": row_index,
                "column": column_name,
                "field": field,
                "value": text,
                "reason": reason.value,
            }
        )


def _parse_finite(
    text: str,
    *,
    row_index: int,
    column_name: str,
    field: str,
    skipped: list[dict[str, Any]],
) -> Optional[float]:
    """Parse one cell's source text into a finite float.

    Returns:
        The parsed float, or None when the cell is missing or not a number; such a
        cell is listed in ``skipped`` with its reason.

    Raises:
        NonFiniteValueError: If the cell is an infinity.
    """
    reading, value = read_cell(text)
    if reading is CellReading.NON_FINITE:
        raise NonFiniteValueError(
            # One-based to match how a spreadsheet counts data rows; row_index stays zero-based.
            row_number=row_index + 1,
            row_index=row_index,
            column_name=column_name,
            field=field,
            raw=text,
        )
    if value is None:
        _skip(
            skipped,
            row_index=row_index,
            column_name=column_name,
            field=field,
            text=text,
            reason=reading,
        )
    return value


class CsvStructureError(ValueError):
    """Raised when the file's rows do not fit its header; ``context`` says how."""

    def __init__(self, message: str, context: dict[str, Any]) -> None:
        super().__init__(message)
        self.context = context


def _parse_invalid(error: Exception, context: dict[str, Any] | None) -> ParseResult:
    """Return the ``csv_parse_invalid`` refusal for a file that is not readable CSV."""
    result: ParseResult = {
        "success": False,
        "error": str(error),
        "error_code": CSV_PARSE_INVALID,
        "raw_records": [],
        "metadata": {},
    }
    if context is not None:
        result["error_context"] = context
    return result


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


class CSVProcessor:
    """Parse bioprocess CSV files with multiple time columns and sampling rates."""

    parser_version = CURRENT_PARSER_VERSION
    timestamp_policy = CURRENT_TIMESTAMP_POLICY
    source_format = "CSV"
    column_noun = "columns"

    def __init__(
        self,
        db: Optional[Session] = None,
        require_db: bool = True,
        *,
        allow_metric_creation: bool = True,
        interpretation: SourceInterpretation | None = None,
        origin_ts_utc: datetime | None = None,
        origin_kind: OriginKind | None = None,
    ):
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

    def parse_to_raw(self, file_path: str) -> ParseResult:
        """Parse CSV into raw measurement dicts without metric resolution.

        Returns:
            Dict with 'success', 'raw_records' and 'metadata'. A failed parse has 'success'
            False and 'error'; a non-finite value also carries 'error_code' and
            'error_context' naming the row and column.
        """
        try:
            if not self.interpretation.is_current:
                return unsupported_interpretation_result(self.interpretation)
            df = pd.read_csv(file_path, encoding="utf-8-sig")
            # pandas turns the first column into the index when data rows carry one more
            # field than the header; the loop below reads index labels as row positions.
            if not isinstance(df.index, pd.RangeIndex):
                raise CsvStructureError(
                    "CSV data rows have more fields than the header",
                    {"failure": "extra_fields", "header_fields": len(df.columns)},
                )
            source_text_df = pd.read_csv(
                file_path,
                dtype=str,
                keep_default_na=False,
                encoding="utf-8-sig",
            )
            time_groups = self._identify_time_groups(source_text_df)
            relative_origin = self._declared_relative_origin(time_groups)

            raw_records: list[dict[str, Any]] = []
            timestamp_records: list[dict[str, Any]] = []
            variable_summaries: dict[str, dict[str, Any]] = {}
            first_row_at_instant: dict[tuple[str, Any], int] = {}
            skipped_non_numeric = 0
            skipped_time_parsing = 0
            skipped_values: list[dict[str, Any]] = []

            for time_col_idx, group in time_groups.items():
                variable_cols = group["variables"]
                kind = group["kind"]
                time_texts = source_text_df.iloc[:, time_col_idx].to_numpy(dtype=object)
                for var_col_idx in variable_cols:
                    var_col_name = df.columns[var_col_idx]
                    unit = self.extract_unit(var_col_name)
                    summary = variable_summaries.setdefault(
                        var_col_name,
                        {
                            "column_name": var_col_name,
                            "unit": unit,
                            "point_count": 0,
                            "time_range": None,
                        },
                    )
                    if summary["unit"] is None and unit is not None:
                        summary["unit"] = unit

                    time_column_name = str(df.columns[time_col_idx])
                    # Read the time cell from both columns together: their shared dtype sets
                    # the text a rejected numeric timestamp reports (2025.0 beside floats).
                    time_cells = df.iloc[:, [time_col_idx, var_col_idx]].to_numpy()[:, 0]
                    value_texts = source_text_df.iloc[:, var_col_idx].to_numpy(dtype=object)

                    for row_idx, (time_cell, time_text, val_cell) in enumerate(
                        zip(time_cells, time_texts, value_texts, strict=True)
                    ):
                        if pd.isna(time_cell):
                            if read_cell(val_cell)[0] is not CellReading.MISSING:
                                skipped_time_parsing += 1
                                _skip(
                                    skipped_values,
                                    row_index=row_idx,
                                    column_name=time_column_name,
                                    field="time_hours" if kind == "hours" else "timestamp",
                                    text=time_text,
                                    reason=CellReading.MISSING,
                                )
                            continue
                        value_numeric = _parse_finite(
                            val_cell,
                            row_index=row_idx,
                            column_name=str(var_col_name),
                            field="value",
                            skipped=skipped_values,
                        )
                        if value_numeric is None:
                            skipped_non_numeric += 1
                            continue

                        record: dict[str, Any] = {
                            "row_index": row_idx,
                            "column_name": var_col_name,
                            "column_position": int(var_col_idx),
                            "time_column_position": int(time_col_idx),
                            "coordinate_frame": (
                                "source_relative" if kind == "hours" else "absolute_utc"
                            ),
                            "value_raw": val_cell,
                            "value_numeric": value_numeric,
                            "value_condition": ValueCondition.FINITE.value,
                            "unit_raw": unit,
                        }

                        if kind == "hours":
                            time_hours = _parse_finite(
                                time_text,
                                row_index=row_idx,
                                column_name=time_column_name,
                                field="time_hours",
                                skipped=skipped_values,
                            )
                            if time_hours is None:
                                skipped_time_parsing += 1
                                continue
                            record["time_raw"] = time_text
                            record["time_hours"] = time_hours
                            record["ts_utc"] = (
                                project_instant(time_hours, relative_origin)
                                if relative_origin is not None
                                else None
                            )
                            if relative_origin is not None:
                                record["time_source"] = "projected"
                                record["raw_metadata"] = {"time_source": "projected"}
                            else:
                                record["raw_metadata"] = None
                            raw_records.append(record)
                            _update_time_range(summary, time_hours)
                        else:
                            parsed_ts = parse_timestamp(
                                time_cell,
                                self.interpretation,
                                row_number=row_idx + 2,
                                column_name=time_column_name,
                            )
                            ts_py = parsed_ts.utc
                            instant_key = (str(var_col_name), ts_py)
                            first_row_index = first_row_at_instant.get(instant_key)
                            if first_row_index is not None:
                                raise DuplicateTimestampError(
                                    column_name=str(var_col_name),
                                    ts_utc=ts_py,
                                    first_row_index=first_row_index,
                                    second_row_index=row_idx,
                                )
                            first_row_at_instant[instant_key] = row_idx
                            record["time_raw"] = time_text
                            record["ts_utc"] = ts_py
                            record["timestamp_timezone"] = parsed_ts.timezone
                            record["source_offset"] = parsed_ts.source_offset
                            record["raw_metadata"] = {
                                "timestamp_timezone": parsed_ts.timezone,
                                "source_offset": parsed_ts.source_offset,
                            }
                            timestamp_records.append(record)

            origin = elapsed_origin(
                self.origin_ts_utc,
                (record["ts_utc"] for record in timestamp_records),
                declared=self.origin_kind == "declared",
            )
            for rec in timestamp_records:
                rec["time_hours"] = 0.0 if origin is None else elapsed_hours(rec["ts_utc"], origin)
                raw_records.append(rec)
                _update_time_range(
                    variable_summaries[rec["column_name"]],
                    rec["time_hours"],
                )

            metadata = {
                "total_rows": len(df),
                "original_columns": list(df.columns),
                "time_columns_found": len(time_groups),
                "variables": list(variable_summaries.values()),
                "skipped_non_numeric": skipped_non_numeric,
                "skipped_time_parsing": skipped_time_parsing,
                "skipped_values": skipped_values,
                "origin_provenance": self._origin_provenance(time_groups),
                "origin_candidate_ts_utc": min(
                    (record["ts_utc"] for record in timestamp_records),
                    default=None,
                ),
                "origin_ts_utc": origin,
            }

            return {
                "success": True,
                "raw_records": raw_records,
                "metadata": metadata,
            }

        except TimestampParseError as e:
            logger.error("CSV raw parsing rejected a timestamp: %s", e)
            return {
                "success": False,
                "error": str(e),
                "error_code": e.code,
                "error_context": e.context,
                "raw_records": [],
                "metadata": {},
            }

        except DuplicateTimestampError as e:
            logger.error("CSV raw parsing rejected a duplicate instant: %s", e)
            return {
                "success": False,
                "error": str(e),
                "error_code": e.code,
                "error_context": e.context,
                "raw_records": [],
                "metadata": {},
            }

        except NonFiniteValueError as e:
            logger.error(f"CSV raw parsing rejected a non-finite cell: {e}")
            return {
                "success": False,
                "error": str(e),
                "error_code": e.code,
                "error_context": e.context,
                "raw_records": [],
                "metadata": {},
            }

        except CsvStructureError as e:
            logger.error("CSV raw parsing rejected the file's structure: %s", e)
            return _parse_invalid(e, e.context)

        except pd.errors.ParserError as e:
            logger.error("CSV raw parsing could not tokenize the file: %s", e)
            line = PANDAS_ERROR_LINE.search(str(e))
            return _parse_invalid(
                e, {"failure": "tokenize", "line": int(line[1]) if line else None}
            )

        except (ValueError, KeyError) as e:
            logger.error(f"CSV raw parsing failed: {e}", exc_info=True)
            return _parse_invalid(e, None)

    def _identify_time_groups(self, texts: pd.DataFrame) -> dict[int, dict[str, Any]]:
        """Map time columns to their dependent measurement columns, skipping empty ones."""
        time_groups: dict[int, dict[str, Any]] = {}
        current_time_col = None
        current_kind = None

        for i, col in enumerate(texts.columns):
            if TIME_HOURS_HEADER.search(str(col)):
                current_time_col = i
                current_kind = "hours"
                time_groups[i] = {"kind": current_kind, "variables": []}
            elif TIMESTAMP_HEADER.search(str(col)):
                current_time_col = i
                current_kind = "timestamp"
                time_groups[i] = {"kind": current_kind, "variables": []}
            elif current_time_col is not None and texts.iloc[:, i].str.strip().ne("").any():
                time_groups[current_time_col]["variables"].append(i)

        return time_groups

    def _declared_relative_origin(
        self, time_groups: dict[int, dict[str, Any]]
    ) -> datetime | None:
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

        The text is clamped to 50 characters, the width of both columns that store it
        (``measurements_raw.unit_raw`` and ``metric_mappings.unit_symbol_raw``); a longer
        one is longer than every alias, so it resolves to nothing either way.
        """
        match = HEADER_UNIT.search(column_name)
        return (match.group(1) or match.group(2))[:50] if match else None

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
                if existing:
                    return (existing.code, "resolved", None)
                logger.error(
                    f"Data integrity issue: metric {new_code} not found after IntegrityError"
                )
                return (new_code, "fallback", None)
