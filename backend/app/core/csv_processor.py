"""CSV parsing utilities for multi-frequency bioprocess measurements."""

import hashlib
import logging
import math
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Optional

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.duplicate_timestamps import DuplicateTimestampError
from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.core.strict_timestamp import (
    SOURCE_INTERPRETATION_UNSUPPORTED,
    TimestampParseError,
    parse_timestamp,
)
from app.models.domain import MeasurementType
from app.services.metric_resolver import MetricResolver

logger = logging.getLogger(__name__)

NON_FINITE_ERROR_CODE = "non_finite_value"
REPORTED_SKIPPED_VALUE_LIMIT = 20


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


def _parse_finite(
    cell: Any,
    *,
    row_index: int,
    column_name: str,
    field: str,
    skipped: list[dict[str, Any]],
) -> Optional[float]:
    """Parse one cell into a finite float.

    Returns:
        The parsed float, or None when the cell is not numeric at all. A skipped cell is
        appended to ``skipped`` with its row, column and text, up to
        ``REPORTED_SKIPPED_VALUE_LIMIT`` entries.

    Raises:
        NonFiniteValueError: If the cell parses to infinity or NaN.
    """
    try:
        value = float(cell)
    except (ValueError, TypeError):
        if len(skipped) < REPORTED_SKIPPED_VALUE_LIMIT:
            skipped.append(
                {
                    # One-based to match how a spreadsheet counts data rows.
                    "row": row_index + 1,
                    "row_index": row_index,
                    "column": column_name,
                    "field": field,
                    "value": str(cell),
                }
            )
        return None
    if not math.isfinite(value):
        raise NonFiniteValueError(
            # One-based to match how a spreadsheet counts data rows; row_index stays zero-based.
            row_number=row_index + 1,
            row_index=row_index,
            column_name=column_name,
            field=field,
            raw=str(cell),
        )
    return value


def _project_relative_timestamp(origin: datetime, time_hours: float) -> datetime:
    """Project elapsed hours with PostgreSQL interval-multiplication precision."""
    # PostgreSQL rounds the interval microseconds after binary64 multiplication;
    # timedelta(hours=...) rounds differently at some fractional microseconds.
    return origin.astimezone(UTC) + timedelta(microseconds=round(time_hours * 3_600_000_000))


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

    def __init__(
        self,
        db: Optional[Session] = None,
        require_db: bool = True,
        *,
        allow_metric_creation: bool = True,
        interpretation: SourceInterpretation | None = None,
        origin_ts_utc: datetime | None = None,
        origin_kind: Literal["declared", "derived"] | None = None,
    ):
        self.db = db
        self.require_db = require_db
        self.allow_metric_creation = allow_metric_creation
        self.interpretation = interpretation or current_interpretation("timeseries", None)
        self.origin_ts_utc = origin_ts_utc
        self.origin_kind = origin_kind
        self.resolver = MetricResolver(db) if db else None
        # pandas suffixes duplicate headers with ".1", ".2"; both patterns accept that.
        self.time_hours_pattern = re.compile(
            r"^\s*\ufeff?time\s*\(h\)(?:\.\d+)?\s*$", re.IGNORECASE
        )
        self.timestamp_pattern = re.compile(r"^\s*timestamp(?:\.\d+)?\s*$", re.IGNORECASE)

    def parse_to_raw(self, file_path: str) -> dict[str, Any]:
        """Parse CSV into raw measurement dicts without metric resolution.

        Returns:
            Dict with 'success', 'raw_records' and 'metadata'. A failed parse has 'success'
            False and 'error'; a non-finite value also carries 'error_code' and
            'error_context' naming the row and column.
        """
        try:
            if not self.interpretation.is_current:
                return self._unsupported_interpretation_result()
            df = pd.read_csv(file_path, encoding="utf-8-sig")
            # pandas turns the first column into the index when data rows carry one more
            # field than the header; the loop below reads index labels as row positions.
            if not isinstance(df.index, pd.RangeIndex):
                raise ValueError("CSV data rows have more fields than the header")
            source_text_df = pd.read_csv(
                file_path,
                dtype=str,
                keep_default_na=False,
                encoding="utf-8-sig",
            )
            time_groups = self._identify_time_groups(df)
            relative_origin = self._declared_relative_origin(time_groups)

            raw_records: list[dict[str, Any]] = []
            timestamp_records: list[dict[str, Any]] = []
            variable_summaries: dict[str, dict[str, Any]] = {}
            first_row_at_instant: dict[tuple[str, Any], int] = {}
            global_ts_base = self.origin_ts_utc
            skipped_non_numeric = 0
            skipped_time_parsing = 0
            skipped_values: list[dict[str, Any]] = []

            for time_col_idx, group in time_groups.items():
                variable_cols = group["variables"]
                kind = group["kind"]
                time_texts = source_text_df.iloc[:, time_col_idx].to_numpy(dtype=object)
                for var_col_idx in variable_cols:
                    var_col_name = df.columns[var_col_idx]
                    unit = self._extract_unit(var_col_name)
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

                    subset = df.iloc[:, [time_col_idx, var_col_idx]].dropna()
                    row_positions = subset.index.to_numpy()
                    value_texts = source_text_df.iloc[:, var_col_idx].to_numpy(dtype=object)

                    # Read the time cell from both columns together: their shared dtype sets
                    # the text a rejected numeric timestamp reports (2025.0 beside floats).
                    for row_idx, time_cell, time_text, val_cell in zip(
                        row_positions.tolist(),
                        subset.to_numpy()[:, 0],
                        time_texts[row_positions],
                        value_texts[row_positions],
                        strict=True,
                    ):
                        value_numeric = _parse_finite(
                            val_cell,
                            row_index=int(row_idx),
                            column_name=str(var_col_name),
                            field="value",
                            skipped=skipped_values,
                        )
                        if value_numeric is None:
                            skipped_non_numeric += 1
                            continue

                        record: dict[str, Any] = {
                            "row_index": int(row_idx),
                            "column_name": var_col_name,
                            "column_position": int(var_col_idx),
                            "time_column_position": int(time_col_idx),
                            "coordinate_frame": (
                                "source_relative" if kind == "hours" else "absolute_utc"
                            ),
                            "value_raw": val_cell,
                            "value_numeric": value_numeric,
                            "unit_raw": unit,
                        }

                        if kind == "hours":
                            time_hours = _parse_finite(
                                time_text,
                                row_index=int(row_idx),
                                column_name=str(df.columns[time_col_idx]),
                                field="time_hours",
                                skipped=skipped_values,
                            )
                            if time_hours is None:
                                skipped_time_parsing += 1
                                continue
                            record["time_raw"] = time_text
                            record["time_hours"] = time_hours
                            record["ts_utc"] = (
                                _project_relative_timestamp(relative_origin, time_hours)
                                if relative_origin is not None
                                else None
                            )
                            if relative_origin is not None:
                                record["time_source"] = "projected"
                            raw_records.append(record)
                            _update_time_range(summary, time_hours)
                        else:
                            parsed_ts = parse_timestamp(
                                time_cell,
                                self.interpretation,
                                row_number=int(row_idx) + 2,
                                column_name=str(df.columns[time_col_idx]),
                            )
                            ts_py = parsed_ts.utc
                            instant_key = (str(var_col_name), ts_py)
                            first_row_index = first_row_at_instant.get(instant_key)
                            if first_row_index is not None:
                                raise DuplicateTimestampError(
                                    column_name=str(var_col_name),
                                    ts_utc=ts_py,
                                    first_row_index=first_row_index,
                                    second_row_index=int(row_idx),
                                )
                            first_row_at_instant[instant_key] = int(row_idx)
                            if self.origin_kind != "declared" and (
                                global_ts_base is None or ts_py < global_ts_base
                            ):
                                global_ts_base = ts_py
                            record["time_raw"] = time_text
                            record["ts_utc"] = ts_py
                            record["timestamp_timezone"] = parsed_ts.timezone
                            record["source_offset"] = parsed_ts.source_offset
                            record["_timestamp"] = ts_py
                            timestamp_records.append(record)

            for rec in timestamp_records:
                if global_ts_base is not None:
                    rec["time_hours"] = (
                        rec["_timestamp"] - global_ts_base
                    ).total_seconds() / 3600.0
                else:
                    rec["time_hours"] = 0.0
                del rec["_timestamp"]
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
                "origin_ts_utc": global_ts_base,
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

        except (ValueError, pd.errors.ParserError, KeyError) as e:
            logger.error(f"CSV raw parsing failed: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e),
                "error_code": "csv_parse_invalid",
                "raw_records": [],
                "metadata": {},
            }

    def _unsupported_interpretation_result(self) -> dict[str, Any]:
        """Reject a stored parser profile this runtime cannot reproduce."""
        return {
            "success": False,
            "error": (
                "Stored source interpretation requires unavailable parser profile "
                f"{self.interpretation.parser_version!r}/"
                f"{self.interpretation.timestamp_policy!r}"
            ),
            "error_code": SOURCE_INTERPRETATION_UNSUPPORTED,
            "error_context": {
                "parser_version": self.interpretation.parser_version,
                "timestamp_policy": self.interpretation.timestamp_policy,
            },
            "metadata": {},
            "raw_records": [],
        }

    def _identify_time_groups(self, df: pd.DataFrame) -> dict[int, dict[str, Any]]:
        """Map time columns to their dependent measurement columns."""
        time_groups: dict[int, dict[str, Any]] = {}
        current_time_col = None
        current_kind = None

        for i, col in enumerate(df.columns):
            if self.time_hours_pattern.search(str(col)):
                current_time_col = i
                current_kind = "hours"
                time_groups[i] = {"kind": current_kind, "variables": []}
            elif self.timestamp_pattern.search(str(col)):
                current_time_col = i
                current_kind = "timestamp"
                time_groups[i] = {"kind": current_kind, "variables": []}
            elif current_time_col is not None and df.iloc[:, i].notna().any():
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

    def _extract_unit(self, column_name: str) -> Optional[str]:
        """Extract the unit symbol from the first parenthetical in a column header.

        The text is clamped to 50 characters, the width of both columns that store it
        (``measurements_raw.unit_raw`` and ``metric_mappings.unit_symbol_raw``); a longer
        one is longer than every alias, so it resolves to nothing either way.
        """
        match = re.search(r"\(([^)]+)\)", column_name)
        return match.group(1)[:50] if match else None

    def _standardize_name(self, column_name: str) -> str:
        """Convert column name to snake_case identifier, stripping units."""
        name = re.sub(r"\([^)]+\)", "", column_name)
        name = name.strip().lower()
        name = re.sub(r"[^\w\s]", "", name)
        name = re.sub(r"\s+", "_", name)
        return name

    def _normalize_alias(self, column_name: str) -> str:
        """Normalize column name for alias matching (strip trailing parenthetical)."""
        normalized = re.sub(r"\s*\([^)]*\)\s*$", "", column_name)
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

    def _resolve_variable(self, column_name: str | object) -> tuple[str, str, list[str] | None]:
        """Resolve column to canonical metric.

        Returns:
            Tuple of (variable_name, status, candidates) where status is
            'resolved', 'auto_created', 'ambiguous', 'unresolved', or 'fallback'.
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

        if result.metric is not None:
            return (result.metric.code, "resolved", None)
        elif len(result.candidates) > 1:
            review_code = self._standardize_name(column_name)
            if not review_code:
                digest = hashlib.sha1(column_name.encode("utf-8")).hexdigest()[:8]
                review_code = f"unknown_{digest}"
            return (review_code, "ambiguous", [c[0].code for c in result.candidates])
        else:
            new_code = self._standardize_name(column_name)
            if not new_code:
                digest = hashlib.sha1(column_name.encode("utf-8")).hexdigest()[:8]
                fallback_code = f"unknown_{digest}"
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

    def _is_time_column(self, name: str) -> bool:
        """Return True if the column name matches a supported time header."""
        s = str(name)
        return bool(self.time_hours_pattern.search(s) or self.timestamp_pattern.search(s))

    def validate_csv(self, df: pd.DataFrame) -> list[str]:
        """Return list of validation errors, empty if CSV structure is valid."""
        errors = []

        time_cols = [col for col in df.columns if self._is_time_column(col)]
        if not time_cols:
            errors.append("No time column found (expected 'Time (h)' or similar)")

        non_time_cols = [col for col in df.columns if not self._is_time_column(col)]
        if not non_time_cols:
            errors.append("No measurement columns found")

        for col in non_time_cols:
            if df[col].notna().sum() == 0:
                errors.append(f"Column '{col}' has no data")

        return errors
