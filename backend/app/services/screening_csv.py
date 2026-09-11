"""Parse a reviewed screening plate file into a bounded normalized manifest.

Nothing here reads or writes the database. Every rejection is collected as a problem
rather than raised, because a preview reports the whole file at once and any problem
blocks the commit.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from app.core.screening_limits import (
    MAX_FILE_BYTES,
    MAX_MAPPED_METRIC_COLUMNS,
    MAX_ROWS,
    REPORTED_PROBLEM_LIMIT,
)
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import TimestampParseError, parse_timestamp
from app.models.domain import ScreeningImportMode, ScreeningPlateFormat
from app.services.csv_reader import CsvDocument, CsvStructureError, read_csv_document

SCREENING_PARSER_VERSION = "fermplot_screening_csv_v1"
MAX_ORIGINAL_CELLS_BYTES = 65536
# A design unit's placement is ``plate_key/well`` in a 120-character column.
MAX_PLATE_KEY = 116
MAX_SAMPLE_CODE = 100
MAX_REPLICATE_ID = 120
MAX_RUN_NAME = 255

CULTURE_REQUIRED_COLUMNS = ("plate_key", "well", "sample_code")
CULTURE_TIME_COLUMNS = ("sample_time_hours", "sample_ts_utc", "run_origin_ts_utc")
CULTURE_RESERVED_COLUMNS = (*CULTURE_REQUIRED_COLUMNS, "run_name", *CULTURE_TIME_COLUMNS)
ASSAY_REQUIRED_COLUMNS = ("sample_id", "assay_plate_key", "well", "technical_replicate_id")
ASSAY_TIME_COLUMNS = ("acquisition_ts_utc",)
# `acquisition_label` is reserved, not read: a mapping may not claim it as a metric, and
# like every unmapped column its text survives in the row's original cells.
ASSAY_RESERVED_COLUMNS = (*ASSAY_REQUIRED_COLUMNS, "acquisition_label", *ASSAY_TIME_COLUMNS)

PLATE_LAST_ROW = {ScreeningPlateFormat.PLATE_96: "H", ScreeningPlateFormat.PLATE_384: "P"}
PLATE_LAST_COLUMN = {ScreeningPlateFormat.PLATE_96: 12, ScreeningPlateFormat.PLATE_384: 24}

# 3.6 s. Sources round an elapsed column to seconds or to three decimal hours, so an
# exact match would reject consistent files; a wider window would hide a real
# disagreement between the declared origin and the reported instant.
TIME_CONSISTENCY_TOLERANCE_HOURS = 1e-3

_WELL = re.compile(r"^([A-Z])(\d{1,2})$")
_CENSORED = re.compile(r"^(?:[<>]\s*[0-9].*|ND|NQ|BLQ|BDL|LOD|LOQ|N/?A)$", re.IGNORECASE)


class ScreeningMappingError(ValueError):
    """The supplied mapping cannot describe any file, so no parse is attempted."""


@dataclass(frozen=True)
class ScreeningColumnMapping:
    """One source column bound to an already-approved metric and unit identity."""

    column: str
    measurement_type_id: UUID
    unit_id: UUID | None


@dataclass(frozen=True)
class ScreeningMapping:
    """The reviewed decisions that turn identical bytes into the same manifest.

    ``quality`` is the import's own policy for the rows it writes; it is never read
    from a cell.
    """

    mode: ScreeningImportMode
    plate_format: ScreeningPlateFormat
    columns: tuple[ScreeningColumnMapping, ...]
    timezone: str | None = None
    method: str | None = None
    quality: str = "good"

    def __post_init__(self) -> None:
        """Reject a mapping no file could satisfy before any bytes are read.

        Raises:
            ScreeningMappingError: The mapping names no metric column, too many, one
                column twice, or a structural column the parser owns.
        """
        if not self.columns:
            raise ScreeningMappingError("A screening mapping needs at least one metric column")
        if len(self.columns) > MAX_MAPPED_METRIC_COLUMNS:
            raise ScreeningMappingError(
                f"A screening mapping accepts at most {MAX_MAPPED_METRIC_COLUMNS} metric columns"
            )
        names = [column.column for column in self.columns]
        if len(set(names)) != len(names):
            raise ScreeningMappingError("A screening mapping names one column twice")
        reserved = set(
            CULTURE_RESERVED_COLUMNS
            if self.mode is ScreeningImportMode.CULTURE_ENDPOINT
            else ASSAY_RESERVED_COLUMNS
        )
        overlap = sorted(reserved.intersection(names))
        if overlap:
            raise ScreeningMappingError(
                f"A screening mapping cannot map the structural columns {overlap}"
            )

    @property
    def canonical(self) -> dict[str, object]:
        """Return the mapping in the exact shape its digest is taken over."""
        return {
            "mode": str(self.mode),
            "plate_format": str(self.plate_format),
            "timezone": self.timezone,
            "method": self.method,
            "quality": self.quality,
            "columns": [
                {
                    "column": column.column,
                    "measurement_type_id": str(column.measurement_type_id),
                    "unit_id": None if column.unit_id is None else str(column.unit_id),
                }
                for column in self.columns
            ],
        }

    @property
    def digest(self) -> str:
        """Return the SHA-256 that the batch identity and the commit request both name."""
        return canonical_digest(self.canonical)


@dataclass(frozen=True)
class ScreeningProblem:
    """One reason the file cannot be committed, addressed to the person who fixes it."""

    code: str
    message: str
    row: int | None = None
    column: str | None = None
    value: str | None = None

    def as_dict(self) -> dict[str, object]:
        """Return the wire and digest shape of the problem."""
        return {
            "code": self.code,
            "message": self.message,
            "row": self.row,
            "column": self.column,
            "value": self.value,
        }


@dataclass(frozen=True)
class ScreeningObservation:
    """One mapped metric value with the original cell text it came from."""

    column: str
    measurement_type_id: UUID
    unit_id: UUID | None
    value: float
    source_text: str

    def as_dict(self) -> dict[str, object]:
        """Return the persisted shape of the observation."""
        return {
            "column": self.column,
            "measurement_type_id": str(self.measurement_type_id),
            "unit_id": None if self.unit_id is None else str(self.unit_id),
            "value": self.value,
            "source_text": self.source_text,
        }


TimeFrame = Literal["absent", "relative", "absolute", "anchored"]


@dataclass(frozen=True)
class ScreeningSourceTime:
    """What the row said about time, with no origin invented for what it did not say.

    ``relative`` keeps source-relative provenance and no observed instant; ``absolute``
    is an observation timestamp and still not a culture origin; ``anchored`` names a
    declared physical origin the elapsed column agrees with. A declared
    ``origin_ts_utc`` survives in every frame that has something for it to anchor, and
    is the run's own origin; a frame with neither an elapsed nor an absolute reading
    has nothing to anchor and is refused instead.
    """

    frame: TimeFrame
    elapsed_hours: float | None = None
    observed_ts_utc: datetime | None = None
    origin_ts_utc: datetime | None = None
    source_text: Mapping[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        """Return the persisted shape of the row's time interpretation."""
        return {
            "frame": self.frame,
            "elapsed_hours": self.elapsed_hours,
            "observed_ts_utc": _iso(self.observed_ts_utc),
            "origin_ts_utc": _iso(self.origin_ts_utc),
            "source_text": dict(self.source_text),
        }


@dataclass(frozen=True)
class ScreeningRow:
    """One accepted source row, in the identities the publication will write."""

    row_number: int
    plate_key: str
    well: str
    well_source_text: str
    observations: tuple[ScreeningObservation, ...]
    source_time: ScreeningSourceTime
    original_cells: Mapping[str, str]
    sample_code: str | None = None
    run_name: str | None = None
    sample_reference: str | None = None
    technical_replicate_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        """Return the shape the manifest digest is taken over."""
        return {
            "row_number": self.row_number,
            "plate_key": self.plate_key,
            "well": self.well,
            "well_source_text": self.well_source_text,
            "sample_code": self.sample_code,
            "run_name": self.run_name,
            "sample_reference": self.sample_reference,
            "technical_replicate_id": self.technical_replicate_id,
            "observations": [observation.as_dict() for observation in self.observations],
            "source_time": self.source_time.as_dict(),
            "original_cells": dict(self.original_cells),
        }


@dataclass(frozen=True)
class ScreeningManifest:
    """The bounded normalized reading of one retained file under one mapping.

    ``problems`` holds at most the first ``REPORTED_PROBLEM_LIMIT``; ``problem_total``
    counts every one found. A manifest with any problem is a preview only.
    """

    parser_version: str
    mode: ScreeningImportMode
    plate_format: ScreeningPlateFormat
    file_sha256: str
    byte_length: int
    original_columns: tuple[str, ...]
    mapped_columns: tuple[str, ...]
    rows: tuple[ScreeningRow, ...]
    problems: tuple[ScreeningProblem, ...]
    problem_total: int

    @property
    def canonical(self) -> dict[str, object]:
        """Return the manifest in the exact shape its digest is taken over."""
        return {
            "parser_version": self.parser_version,
            "mode": str(self.mode),
            "plate_format": str(self.plate_format),
            "file_sha256": self.file_sha256,
            "byte_length": self.byte_length,
            "original_columns": list(self.original_columns),
            "mapped_columns": list(self.mapped_columns),
            "rows": [row.as_dict() for row in self.rows],
            "problems": [problem.as_dict() for problem in self.problems],
            "problem_total": self.problem_total,
        }

    @property
    def digest(self) -> str:
        """Return the SHA-256 the commit request must repeat."""
        return canonical_digest(self.canonical)


def canonical_digest(payload: object) -> str:
    """Return the SHA-256 of one canonical JSON document."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


class _Collector:
    """Accumulate problems, keeping the reported prefix and the full count."""

    def __init__(self) -> None:
        self.reported: list[ScreeningProblem] = []
        self.total = 0

    def add(
        self,
        code: str,
        message: str,
        *,
        row: int | None = None,
        column: str | None = None,
        value: str | None = None,
    ) -> None:
        """Record one problem, retaining only the first reported prefix."""
        self.total += 1
        if len(self.reported) < REPORTED_PROBLEM_LIMIT:
            self.reported.append(
                ScreeningProblem(code=code, message=message, row=row, column=column, value=value)
            )


def canonical_well(text: str, plate_format: ScreeningPlateFormat) -> str | None:
    """Return the canonical coordinate of one well, or None when it is not on the plate.

    ``A1``, ``a01`` and ``A01`` are the same coordinate, so a file that names two of them
    names one well twice.
    """
    match = _WELL.match(text.strip().upper())
    if match is None:
        return None
    row_letter, column_digits = match.groups()
    column_number = int(column_digits)
    if row_letter > PLATE_LAST_ROW[plate_format]:
        return None
    if not 1 <= column_number <= PLATE_LAST_COLUMN[plate_format]:
        return None
    return f"{row_letter}{column_number:02d}"


def _require_columns(
    columns: Sequence[str], mapping: ScreeningMapping, problems: _Collector
) -> bool:
    present = set(columns)
    required = (
        CULTURE_REQUIRED_COLUMNS
        if mapping.mode is ScreeningImportMode.CULTURE_ENDPOINT
        else ASSAY_REQUIRED_COLUMNS
    )
    complete = True
    for name in required:
        if name not in present:
            problems.add("column_missing", f"Required column {name!r} is missing", column=name)
            complete = False
    for column in mapping.columns:
        if column.column not in present:
            problems.add(
                "mapped_column_missing",
                f"Mapped metric column {column.column!r} is missing",
                column=column.column,
            )
            complete = False
    return complete


def _parse_number(
    raw: str, *, row_number: int, column: str, problems: _Collector
) -> float | None:
    if _CENSORED.match(raw):
        problems.add(
            "value_censored_undeclared",
            f"Row {row_number}: column {column!r} reports a censored value with no declared limit",
            row=row_number,
            column=column,
            value=raw,
        )
        return None
    try:
        value = float(raw)
    except ValueError:
        problems.add(
            "value_not_numeric",
            f"Row {row_number}: column {column!r} is not a number",
            row=row_number,
            column=column,
            value=raw,
        )
        return None
    if not math.isfinite(value):
        problems.add(
            "value_nonfinite",
            f"Row {row_number}: column {column!r} is not finite",
            row=row_number,
            column=column,
            value=raw,
        )
        return None
    return value


def _parse_instant(
    raw: str,
    *,
    row_number: int,
    column: str,
    interpretation: SourceInterpretation,
    problems: _Collector,
) -> datetime | None:
    try:
        return parse_timestamp(
            raw, interpretation, row_number=row_number, column_name=column
        ).utc
    except TimestampParseError as exc:
        problems.add(exc.code, str(exc), row=row_number, column=column, value=raw)
        return None


def _culture_time(
    cells: Mapping[str, str],
    *,
    row_number: int,
    interpretation: SourceInterpretation,
    problems: _Collector,
) -> ScreeningSourceTime | None:
    source_text = {
        name: cells[name].strip()
        for name in CULTURE_TIME_COLUMNS
        if cells.get(name, "").strip()
    }
    def instant(column: str) -> datetime | None:
        return _parse_instant(
            source_text[column],
            row_number=row_number,
            column=column,
            interpretation=interpretation,
            problems=problems,
        )

    elapsed = observed = origin = None
    if "sample_time_hours" in source_text:
        elapsed = _parse_number(
            source_text["sample_time_hours"],
            row_number=row_number,
            column="sample_time_hours",
            problems=problems,
        )
        if elapsed is None:
            return None
    if "sample_ts_utc" in source_text:
        observed = instant("sample_ts_utc")
        if observed is None:
            return None
    if "run_origin_ts_utc" in source_text:
        origin = instant("run_origin_ts_utc")
        if origin is None:
            return None
    if elapsed is not None and observed is not None:
        if origin is None:
            problems.add(
                "time_origin_required",
                f"Row {row_number}: elapsed and absolute times together need a declared "
                "run_origin_ts_utc",
                row=row_number,
                column="run_origin_ts_utc",
            )
            return None
        implied = (observed - origin).total_seconds() / 3600
        if abs(implied - elapsed) > TIME_CONSISTENCY_TOLERANCE_HOURS:
            problems.add(
                "time_inconsistent",
                f"Row {row_number}: sample_ts_utc is {implied:.6f} h after the declared "
                f"origin but sample_time_hours says {elapsed:.6f} h",
                row=row_number,
                column="sample_time_hours",
                value=source_text["sample_time_hours"],
            )
            return None
        return ScreeningSourceTime(
            "anchored",
            elapsed_hours=elapsed,
            observed_ts_utc=observed,
            origin_ts_utc=origin,
            source_text=source_text,
        )
    if observed is not None:
        return ScreeningSourceTime(
            "absolute", observed_ts_utc=observed, origin_ts_utc=origin, source_text=source_text
        )
    if elapsed is not None:
        return ScreeningSourceTime(
            "relative", elapsed_hours=elapsed, origin_ts_utc=origin, source_text=source_text
        )
    if origin is not None:
        problems.add(
            "time_origin_unanchored",
            f"Row {row_number}: run_origin_ts_utc anchors nothing without an elapsed or "
            "absolute sample time",
            row=row_number,
            column="run_origin_ts_utc",
            value=source_text["run_origin_ts_utc"],
        )
        return None
    return ScreeningSourceTime("absent", source_text=source_text)


def _assay_time(
    cells: Mapping[str, str],
    *,
    row_number: int,
    interpretation: SourceInterpretation,
    problems: _Collector,
) -> ScreeningSourceTime | None:
    raw = cells.get("acquisition_ts_utc", "").strip()
    if not raw:
        return ScreeningSourceTime("absent")
    observed = _parse_instant(
        raw,
        row_number=row_number,
        column="acquisition_ts_utc",
        interpretation=interpretation,
        problems=problems,
    )
    if observed is None:
        return None
    return ScreeningSourceTime(
        "absolute", observed_ts_utc=observed, source_text={"acquisition_ts_utc": raw}
    )


def _required_text(
    cells: Mapping[str, str],
    name: str,
    *,
    row_number: int,
    problems: _Collector,
    limit: int,
) -> str | None:
    value = cells.get(name, "").strip()
    if not value:
        problems.add(
            "cell_required",
            f"Row {row_number}: {name} is required",
            row=row_number,
            column=name,
        )
        return None
    if len(value) > limit:
        problems.add(
            "cell_too_long",
            f"Row {row_number}: {name} is {len(value)} characters; the limit is {limit}",
            row=row_number,
            column=name,
            value=value[:limit],
        )
        return None
    return value


def _observations(
    cells: Mapping[str, str],
    mapping: ScreeningMapping,
    *,
    row_number: int,
    problems: _Collector,
) -> tuple[ScreeningObservation, ...]:
    observations = []
    for column in mapping.columns:
        raw = cells.get(column.column, "").strip()
        if not raw:
            continue
        value = _parse_number(
            raw, row_number=row_number, column=column.column, problems=problems
        )
        if value is None:
            continue
        observations.append(
            ScreeningObservation(
                column=column.column,
                measurement_type_id=column.measurement_type_id,
                unit_id=column.unit_id,
                value=value,
                source_text=raw,
            )
        )
    return tuple(observations)


def _read_document(text: str, problems: _Collector) -> CsvDocument | None:
    """Read the file's framing, recording the one problem that stops a structural read."""
    try:
        return read_csv_document(text)
    except CsvStructureError as exc:
        problems.add(
            "file_empty" if exc.code == "header_missing" else exc.code,
            str(exc),
            row=exc.row,
            column=exc.name,
        )
        return None


def _culture_identity(
    record: Mapping[str, str], *, row_number: int, problems: _Collector
) -> dict[str, str | None] | None:
    sample_code = _required_text(
        record, "sample_code", row_number=row_number, problems=problems, limit=MAX_SAMPLE_CODE
    )
    if sample_code is None:
        return None
    run_name = record.get("run_name", "").strip() or None
    if run_name is not None and len(run_name) > MAX_RUN_NAME:
        problems.add(
            "cell_too_long",
            f"Row {row_number}: run_name is {len(run_name)} characters; the limit is "
            f"{MAX_RUN_NAME}",
            row=row_number,
            column="run_name",
        )
        return None
    return {"sample_code": sample_code, "run_name": run_name}


def _assay_identity(
    record: Mapping[str, str], *, row_number: int, problems: _Collector
) -> dict[str, str | None] | None:
    reference = _required_text(
        record, "sample_id", row_number=row_number, problems=problems, limit=MAX_SAMPLE_CODE
    )
    replicate = _required_text(
        record,
        "technical_replicate_id",
        row_number=row_number,
        problems=problems,
        limit=MAX_REPLICATE_ID,
    )
    if reference is None or replicate is None:
        return None
    return {"sample_reference": reference, "technical_replicate_id": replicate}


def parse_screening_csv(
    payload: bytes,
    mapping: ScreeningMapping,
    *,
    interpretation: SourceInterpretation,
) -> ScreeningManifest:
    """Read retained bytes into the manifest a preview reports and a commit names.

    A structural failure stops row parsing and leaves the manifest with no rows; a bad
    cell costs only its own row. Either way the manifest carries every problem's count,
    and a manifest with any problem can only be previewed.
    """
    problems = _Collector()
    file_sha256 = hashlib.sha256(payload).hexdigest()
    mapped_columns = tuple(column.column for column in mapping.columns)

    def finish(
        original_columns: tuple[str, ...] = (), rows: tuple[ScreeningRow, ...] = ()
    ) -> ScreeningManifest:
        return ScreeningManifest(
            parser_version=SCREENING_PARSER_VERSION,
            mode=mapping.mode,
            plate_format=mapping.plate_format,
            file_sha256=file_sha256,
            byte_length=len(payload),
            original_columns=original_columns,
            mapped_columns=mapped_columns,
            rows=rows,
            problems=tuple(problems.reported),
            problem_total=problems.total,
        )

    if len(payload) > MAX_FILE_BYTES:
        problems.add(
            "file_too_large", f"The file is {len(payload)} bytes; the limit is {MAX_FILE_BYTES}"
        )
        return finish()
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        problems.add("file_encoding_invalid", f"The file is not valid UTF-8 at byte {exc.start}")
        return finish()

    document = _read_document(text, problems)
    if document is None:
        return finish()
    columns = list(document.normalized_columns)
    records = document.records
    original_columns = document.original_columns
    if not _require_columns(columns, mapping, problems):
        return finish(original_columns)
    if len(records) > MAX_ROWS:
        problems.add(
            "row_limit_exceeded",
            f"The file has {len(records)} data rows; the limit is {MAX_ROWS}",
        )
        return finish(original_columns)
    if not records:
        problems.add("file_empty", "The file has a header but no data rows")
        return finish(original_columns)

    culture = mapping.mode is ScreeningImportMode.CULTURE_ENDPOINT
    plate_column = "plate_key" if culture else "assay_plate_key"
    rows: list[ScreeningRow] = []
    seen_wells: dict[tuple[str, str], int] = {}
    seen_replicates: dict[tuple[str, str], int] = {}
    for row_number, cells in records:
        if len(cells) > len(columns):
            problems.add(
                "row_width_mismatch",
                f"Row {row_number} has {len(cells)} cells for {len(columns)} headers",
                row=row_number,
            )
            continue
        padded = [*cells, *([""] * (len(columns) - len(cells)))]
        original_cells = dict(zip(original_columns, padded, strict=True))
        original_bytes = len(json.dumps(original_cells, ensure_ascii=False).encode("utf-8"))
        if original_bytes > MAX_ORIGINAL_CELLS_BYTES:
            problems.add(
                "original_cells_too_large",
                f"Row {row_number} original cells exceed {MAX_ORIGINAL_CELLS_BYTES} bytes",
                row=row_number,
            )
            continue
        record = dict(zip(columns, padded, strict=True))
        plate_key = _required_text(
            record, plate_column, row_number=row_number, problems=problems, limit=MAX_PLATE_KEY
        )
        well_text = _required_text(
            record, "well", row_number=row_number, problems=problems, limit=MAX_PLATE_KEY
        )
        well = None
        if well_text is not None:
            well = canonical_well(well_text, mapping.plate_format)
            if well is None:
                problems.add(
                    "well_off_plate",
                    f"Row {row_number}: {well_text!r} is not a well of a "
                    f"{mapping.plate_format}-well plate",
                    row=row_number,
                    column="well",
                    value=well_text,
                )
        if plate_key is not None and well is not None:
            first = seen_wells.get((plate_key, well))
            if first is not None:
                problems.add(
                    "well_duplicate",
                    f"Row {row_number}: plate {plate_key!r} well {well} was already named "
                    f"on row {first}",
                    row=row_number,
                    column="well",
                    value=well_text,
                )
                continue
            seen_wells[(plate_key, well)] = row_number
        observations = _observations(record, mapping, row_number=row_number, problems=problems)
        if not observations:
            problems.add(
                "row_without_observation",
                f"Row {row_number} carries no finite mapped value",
                row=row_number,
            )
        identity = (
            _culture_identity(record, row_number=row_number, problems=problems)
            if culture
            else _assay_identity(record, row_number=row_number, problems=problems)
        )
        source_time = (
            _culture_time(
                record, row_number=row_number, interpretation=interpretation, problems=problems
            )
            if culture
            else _assay_time(
                record, row_number=row_number, interpretation=interpretation, problems=problems
            )
        )
        if (
            plate_key is None
            or well is None
            or well_text is None
            or not observations
            or identity is None
            or source_time is None
        ):
            continue
        if not culture:
            replicate = (identity["sample_reference"], identity["technical_replicate_id"])
            first = seen_replicates.get(replicate)
            if first is not None:
                problems.add(
                    "replicate_identity_duplicate",
                    f"Row {row_number}: sample {replicate[0]!r} replicate {replicate[1]!r} "
                    f"was already named on row {first}",
                    row=row_number,
                    column="technical_replicate_id",
                    value=replicate[1],
                )
                continue
            seen_replicates[replicate] = row_number
        rows.append(
            ScreeningRow(
                row_number=row_number,
                plate_key=plate_key,
                well=well,
                well_source_text=well_text,
                observations=observations,
                source_time=source_time,
                original_cells=original_cells,
                **identity,
            )
        )
    return finish(original_columns, tuple(rows))
