"""The assay row every assay reader produces and the sample and result writers store."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

Censoring = Literal["left", "right"]


@dataclass
class ParsedAssayRow:
    """One validated assay result: sample-level fields plus a single value."""

    row_number: int
    sample_code: str
    analyte: str
    value: float
    unit: str
    censoring: Censoring | None = None
    sample_name: str | None = None
    sample_time_hours: float | None = None
    sample_ts_utc: datetime | None = None
    sample_ts_raw: str | None = None
    timestamp_timezone: str | None = None
    source_offset: str | None = None
    phase_label: str | None = None
    volume_ml: float | None = None
    method: str | None = None
    preparation: str | None = None
    dilution_factor: float | None = None
    deviation_note: str | None = None
    quality: str = "good"
    source_field: str = "value"
    measured_at: datetime | None = None


@dataclass(frozen=True)
class AssayRead:
    """One assay reader's pass over a file: the columns it names and the rows it read."""

    columns: tuple[str, ...]
    rows: list[ParsedAssayRow]


@dataclass(frozen=True)
class ReaderKey:
    """A key an analyser file holds for its analyte map, and the unit the file states for it."""

    key: str
    unit: str | None
