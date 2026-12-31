"""The assay row every assay reader produces and the sample and result writers store."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, SupportsIndex, overload

from app.core.withdrawal_kinds import WithdrawalKind
from app.kernel.refusals import CodedError

Censoring = Literal["left", "right"]
RepeatIdentity = tuple[str | None, str | None, int | None]
ASSAY_REPEAT_FIELDS = ("aliquot", "injection", "repeat")
REPEAT_LABEL_LIMIT = 255
MAX_REPEAT_ORDINAL = 2_147_483_647


def read_repeat_label(raw: str) -> str | None:
    """Read a bounded aliquot or injection label."""
    label = raw.strip()
    if len(label) > REPEAT_LABEL_LIMIT or "\x00" in label:
        raise ValueError(f"must be a label of at most {REPEAT_LABEL_LIMIT} characters without NUL")
    return label or None


def read_repeat_ordinal(raw: str) -> int | None:
    """Read a positive integer repeat number, or None for a blank cell."""
    digits = raw.strip()
    if not digits:
        return None
    if digits.isascii() and digits.isdecimal():
        digits = digits.lstrip("0")
        if 0 < len(digits) <= 10 and int(digits) <= MAX_REPEAT_ORDINAL:
            return int(digits)
    raise ValueError(f"must be an integer from 1 to {MAX_REPEAT_ORDINAL}")


class AssayCSVError(CodedError, ValueError):
    """Raised when an assay CSV is structurally invalid or a row fails validation."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "assay_csv_invalid",
        context: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


@dataclass
class ParsedAssayRow:
    """One validated assay result: sample-level fields plus a single value."""

    row_number: int
    sample_code: str
    analyte: str
    value: float | None
    unit: str
    value_text: str | None = None
    censoring: Censoring | None = None
    sample_name: str | None = None
    sample_time_hours: float | None = None
    sample_ts_utc: datetime | None = None
    sample_ts_raw: str | None = None
    timestamp_timezone: str | None = None
    source_offset: str | None = None
    phase_label: str | None = None
    volume_ml: float | None = None
    withdrawal_kind: WithdrawalKind | None = None
    storage_condition: dict[str, float | str] | None = None
    method: str | None = None
    preparation: str | None = None
    dilution_factor: float | None = None
    deviation_note: str | None = None
    quality: str = "good"
    source_field: str = "value"
    measured_at: datetime | None = None
    aliquot: str | None = None
    injection: str | None = None
    repeat_ordinal: int | None = None

    @property
    def is_endpoint(self) -> bool:
        """Analyzer reports have a measurement time even when collection time is unknown."""
        return (
            self.sample_time_hours is None
            and self.sample_ts_utc is None
            and self.measured_at is None
        )

    @property
    def repeat_identity(self) -> RepeatIdentity:
        """Return the labels and ordinal that distinguish readings of this assay."""
        return self.aliquot, self.injection, self.repeat_ordinal


@dataclass(frozen=True)
class AssayRead:
    """One assay reader's pass over a file: the columns it names and the rows it read."""

    columns: tuple[str, ...]
    rows: list[ParsedAssayRow]
    repeat_fields: tuple[str, ...] = ()
    excel_time_rows: tuple[int, int] | None = None
    omissions: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class AssayParseResult:
    """One immutable parse of retained bytes, including provenance and columns."""

    rows: tuple[ParsedAssayRow, ...]
    original_columns: tuple[str, ...]
    checksum: str
    excel_time_rows: tuple[int, int] | None = None
    omissions: list[dict[str, Any]] = field(default_factory=list)

    def __iter__(self) -> Iterator[ParsedAssayRow]:
        """Iterate rows for compatibility with row-oriented consumers."""
        return iter(self.rows)

    def __len__(self) -> int:
        """Return the number of parsed assay result rows."""
        return len(self.rows)

    @overload
    def __getitem__(self, index: SupportsIndex) -> ParsedAssayRow: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[ParsedAssayRow, ...]: ...

    def __getitem__(
        self, index: SupportsIndex | slice
    ) -> ParsedAssayRow | tuple[ParsedAssayRow, ...]:
        """Return one row or row slice."""
        return self.rows[index]


@dataclass(frozen=True)
class ReaderKey:
    """A key an analyser file holds for its analyte map, and the unit the file states for it."""

    key: str
    unit: str | None
