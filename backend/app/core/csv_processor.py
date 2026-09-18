"""CSV parsing utilities for multi-frequency bioprocess measurements."""

import hashlib
import logging
import math
import re
from collections import defaultdict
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
) -> Optional[float]:
    """Parse one cell into a finite float.

    Returns:
        The parsed float, or None when the cell is not numeric at all (the caller counts
        it as skipped).

    Raises:
        NonFiniteValueError: If the cell parses to infinity or NaN.
    """
    try:
        value = float(cell)
    except (ValueError, TypeError):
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

    def process_file(self, file_path: str) -> dict[str, Any]:
        """Parse CSV and return measurements, variables, and metadata."""
        try:
            if not self.interpretation.is_current:
                return self._unsupported_interpretation_result(raw=False)
            # utf-8-sig strips a BOM from the first header.
            df = pd.read_csv(file_path, encoding="utf-8-sig")

            time_groups = self._identify_time_groups(df)
            relative_origin = self._declared_relative_origin(time_groups)

            all_measurements = []
            unified_time_points: set[float] = set()
            all_measurements_raw: list[dict[str, Any]] = []
            global_ts_base = self.origin_ts_utc

            resolution_cache: dict[str, tuple[str, str, list[str] | None]] = {}
            resolution_status: dict[str, Any] = {
                "resolved": [],
                "auto_created": [],
                "ambiguous": {},
                "fallback": [],
                "unresolved": [],
            }

            skipped_non_numeric = 0
            skipped_time_parsing = 0

            for time_col_idx, group in time_groups.items():
                variable_cols = group["variables"]
                kind = group["kind"]
                for var_col_idx in variable_cols:
                    var_col_name = df.columns[var_col_idx]
                    unit = self._extract_unit(var_col_name)

                    if var_col_name not in resolution_cache:
                        var_name, status, candidates = self._resolve_variable(var_col_name)
                        resolution_cache[var_col_name] = (var_name, status, candidates)

                        if status == "resolved":
                            resolution_status["resolved"].append(var_col_name)
                        elif status == "auto_created":
                            resolution_status["auto_created"].append(var_col_name)
                        elif status == "ambiguous" and candidates:
                            resolution_status["ambiguous"][var_col_name] = {
                                "selected": var_name,
                                "candidates": candidates,
                            }
                        elif status == "fallback":
                            resolution_status["fallback"].append(var_col_name)
                        elif status == "unresolved":
                            resolution_status["unresolved"].append(var_col_name)
                    else:
                        var_name, _, _ = resolution_cache[var_col_name]

                    # iloc, not label indexing: the CSV can carry duplicate column labels.
                    subset = df.iloc[:, [time_col_idx, var_col_idx]].dropna()

                    for row_idx, row in subset.iterrows():
                        time_cell = row.iloc[0]
                        val_cell = row.iloc[1]
                        var_val = _parse_finite(
                            val_cell,
                            row_index=int(row_idx),
                            column_name=str(var_col_name),
                            field="value",
                        )
                        if var_val is None:
                            skipped_non_numeric += 1
                            continue

                        if kind == "hours":
                            time_hours = _parse_finite(
                                time_cell,
                                row_index=int(row_idx),
                                column_name=str(df.columns[time_col_idx]),
                                field="time_hours",
                            )
                            if time_hours is None:
                                skipped_time_parsing += 1
                                continue
                            unified_time_points.add(time_hours)
                            all_measurements_raw.append(
                                {
                                    "kind": "hours",
                                    "time_hours": time_hours,
                                    "variable_name": var_name,
                                    "variable_display_name": var_col_name,
                                    "value": var_val,
                                    "unit": unit,
                                    "ts_raw": None,
                                    "ts_utc": (
                                        _project_relative_timestamp(relative_origin, time_hours)
                                        if relative_origin is not None
                                        else None
                                    ),
                                }
                            )
                        else:
                            ts_raw_str = str(time_cell) if time_cell is not None else None
                            parsed_ts = parse_timestamp(
                                time_cell,
                                self.interpretation,
                                row_number=int(row_idx) + 2,
                                column_name=str(df.columns[time_col_idx]),
                            )
                            ts_py = parsed_ts.utc
                            if self.origin_kind != "declared" and (
                                global_ts_base is None or ts_py < global_ts_base
                            ):
                                global_ts_base = ts_py
                            all_measurements_raw.append(
                                {
                                    "kind": "timestamp",
                                    "timestamp": ts_py,
                                    "variable_name": var_name,
                                    "variable_display_name": var_col_name,
                                    "value": var_val,
                                    "unit": unit,
                                    "ts_raw": ts_raw_str,
                                    "ts_utc": ts_py,
                                    "timezone": parsed_ts.timezone,
                                    "source_offset": parsed_ts.source_offset,
                                }
                            )

            all_measurements = []
            for m in all_measurements_raw:
                m2 = m.copy()
                if m["kind"] == "timestamp" and global_ts_base is not None:
                    hours = (m["timestamp"] - global_ts_base).total_seconds() / 3600.0
                    m2["time_hours"] = hours
                    del m2["timestamp"]
                elif m["kind"] != "hours":
                    continue
                del m2["kind"]
                m2["time_source"] = (
                    "projected" if relative_origin is not None else "export"
                )
                all_measurements.append(m2)
                unified_time_points.add(m2["time_hours"])

            unified_time = sorted(list(unified_time_points))
            variables_data = self._group_by_variable(all_measurements)

            metadata = {
                "total_rows": len(df),
                "original_columns": list(df.columns),
                "time_columns_found": len(time_groups),
                "variables_found": len(variables_data),
                "time_range": [min(unified_time), max(unified_time)] if unified_time else [0, 0],
                "unified_time_points": len(unified_time),
                "skipped_non_numeric": skipped_non_numeric,
                "skipped_time_parsing": skipped_time_parsing,
                "origin_candidate_ts_utc": min(
                    (
                        measurement["ts_utc"]
                        for measurement in all_measurements_raw
                        if measurement["kind"] == "timestamp"
                    ),
                    default=None,
                ),
                "origin_ts_utc": global_ts_base,
            }

            return {
                "success": True,
                "measurements": all_measurements,
                "unified_time": unified_time,
                "variables": variables_data,
                "metadata": metadata,
                "resolution_status": resolution_status,
            }

        except TimestampParseError as e:
            logger.error("CSV processing rejected a timestamp: %s", e)
            return {
                "success": False,
                "error": str(e),
                "error_code": e.code,
                "error_context": e.context,
                "measurements": [],
                "metadata": {},
                "resolution_status": self._empty_resolution_status(),
            }

        except NonFiniteValueError as e:
            logger.error(f"CSV processing rejected a non-finite cell: {e}")
            return {
                "success": False,
                "error": str(e),
                "error_code": e.code,
                "error_context": e.context,
                "measurements": [],
                "metadata": {},
                "resolution_status": self._empty_resolution_status(),
            }

        except (ValueError, pd.errors.ParserError, KeyError) as e:
            logger.error(f"CSV processing failed: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e),
                "error_code": "csv_parse_invalid",
                "measurements": [],
                "metadata": {},
                "resolution_status": self._empty_resolution_status(),
            }

    def parse_to_raw(self, file_path: str) -> dict[str, Any]:
        """Parse CSV into raw measurement dicts without metric resolution.

        Returns:
            Dict with 'success', 'raw_records' and 'metadata'. A failed parse has 'success'
            False and 'error'; a non-finite value also carries 'error_code' and
            'error_context' naming the row and column.
        """
        try:
            if not self.interpretation.is_current:
                return self._unsupported_interpretation_result(raw=True)
            df = pd.read_csv(file_path, encoding="utf-8-sig")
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

            for time_col_idx, group in time_groups.items():
                variable_cols = group["variables"]
                kind = group["kind"]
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

                    for row_idx, row in subset.iterrows():
                        time_cell = row.iloc[0]
                        time_text = source_text_df.iat[int(row_idx), time_col_idx]
                        val_cell = source_text_df.iat[int(row_idx), var_col_idx]
                        value_numeric = _parse_finite(
                            val_cell,
                            row_index=int(row_idx),
                            column_name=str(var_col_name),
                            field="value",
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

    @staticmethod
    def _empty_resolution_status() -> dict[str, list[Any] | dict[str, Any]]:
        """Return the stable empty resolution payload used by parse failures."""
        return {
            "resolved": [],
            "auto_created": [],
            "ambiguous": {},
            "fallback": [],
        }

    def _unsupported_interpretation_result(self, *, raw: bool) -> dict[str, Any]:
        """Reject a stored parser profile this runtime cannot reproduce."""
        result: dict[str, Any] = {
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
        }
        if raw:
            result["raw_records"] = []
        else:
            result["measurements"] = []
            result["resolution_status"] = self._empty_resolution_status()
        return result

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

    def _group_by_variable(self, measurements: list[dict]) -> list[dict]:
        """Group flat measurements into per-variable time series."""
        grouped = defaultdict(lambda: {"times": [], "values": [], "display_name": "", "unit": None})

        for m in measurements:
            var_name = m["variable_name"]
            grouped[var_name]["times"].append(m["time_hours"])
            grouped[var_name]["values"].append(m["value"])
            grouped[var_name]["display_name"] = m["variable_display_name"]
            grouped[var_name]["unit"] = m["unit"]

        result = []
        for var_name, data in grouped.items():
            sorted_pairs = sorted(zip(data["times"], data["values"]))
            times, values = zip(*sorted_pairs) if sorted_pairs else ([], [])

            result.append(
                {
                    "variable_name": var_name,
                    "variable_display_name": data["display_name"],
                    "unit": data["unit"],
                    "times": list(times),
                    "values": list(values),
                }
            )

        return result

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
