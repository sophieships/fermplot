"""The column roles of a layout profile and the time encodings a time column declares."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.core.layout_profile.grammar_model import GrammarModel
from app.core.withdrawal_kinds import WithdrawalKind
from app.schemas.choice_coverage import NotAChoice
from app.schemas.sample_storage import StorageOrigin

METRIC_CODE_CHARS = 50
UNIT_CHARS = 50
SERIES_LABEL_CHARS = 100

ElapsedUnit = Literal["s", "min", "h", "d"]
UnreadReason = Literal[
    "constant", "text", "comment", "other", "setpoint", "flag", "side", "labview_comment"
]
TimestampFormat = Literal[
    "iso8601",
    "dd.mm.yyyy hh:mm:ss",
    "mm/dd/yyyy hh:mm:ss am/pm",
    "mm/dd/yyyy hh:mm",
    "day_first",
    "month_first",
    "year_first",
    "unix_s",
    "unix_ms",
    "excel_1900",
    "excel_1904",
]


class Timestamp(GrammarModel):
    """An instant written in one enumerated format."""

    kind: Literal["timestamp"]
    format: TimestampFormat
    clock_column: int | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)

    def zero(self) -> str:
        """Return what its times count from: none, as each names its own instant."""
        return "timestamps"


class Elapsed(GrammarModel):
    """A number of elapsed seconds, minutes, hours or days."""

    kind: Literal["elapsed"]
    unit: ElapsedUnit

    def zero(self) -> str:
        """Return what its times count from: the zero the run's elapsed time shares."""
        return "elapsed time"


class ElapsedHms(GrammarModel):
    """Elapsed time written as hours, minutes and seconds, ``h:mm:ss``."""

    kind: Literal["elapsed_hms"]
    minutes_first: bool | None = Field(default=None, exclude_if=lambda v: v is None)

    def zero(self) -> str:
        """Return what its times count from: the zero the run's elapsed time shares."""
        return "elapsed time"


class ElapsedDate(GrammarModel):
    """Elapsed time written as a date and time in ``format``, counted from ``epoch``'s midnight."""

    kind: Literal["elapsed_date"]
    epoch: date
    format: TimestampFormat

    def zero(self) -> str:
        """Return what its times count from: its epoch's midnight."""
        return f"elapsed time from {self.epoch.isoformat()}"


TimeEncoding = Annotated[
    Timestamp | Elapsed | ElapsedHms | ElapsedDate, Field(discriminator="kind")
]


class TimeColumn(GrammarModel):
    """A column of times in one declared encoding."""

    role: Literal["time"]
    time: TimeEncoding


class ValueColumn(GrammarModel):
    """A numeric column read against the time column at ``time_column``.

    ``series`` labels the series the column belongs to, where a file writes several side by
    side; the label need not appear in the header text.
    """

    role: Literal["value"]
    time_column: int = Field(ge=0)
    # Absent from the dump when undeclared, so a profile without labels keeps its digest.
    series: str | None = Field(
        default=None,
        min_length=1,
        max_length=SERIES_LABEL_CHARS,
        exclude_if=lambda series: series is None,
    )

    @field_validator("series")
    @classmethod
    def _trimmed(cls, series: str | None) -> str | None:
        if series is not None and series != series.strip():
            raise ValueError("the series label has surrounding whitespace")
        return series


class IdentifierColumn(GrammarModel):
    """A column that holds one value in the whole file."""

    role: Literal["identifier"]


class SeriesKeyColumn(GrammarModel):
    """A column whose value names the series a row belongs to."""

    role: Literal["series_key"]

    parts: tuple[Annotated[int, Field(ge=0)], ...] = Field(default=(), exclude_if=lambda v: not v)
    restarts: tuple[Annotated[int, Field(ge=0)], ...] = Field(
        default=(), exclude_if=lambda v: not v
    )


class TagColumn(GrammarModel):
    """In a long table, the column that names each row's channel."""

    role: Literal["tag"]


class UnitColumn(GrammarModel):
    """In a long table, the column that holds each row's unit."""

    role: Literal["unit"]


class SampleCodeColumn(GrammarModel):
    """In a samples table, the column that names each row's sample."""

    role: Literal["sample_code"]


class AssayRepeatColumn(GrammarModel):
    """An aliquot, injection or repeat identifier for the row's assay results."""

    role: Literal["aliquot", "injection", "repeat"]


class AnalyteColumn(GrammarModel):
    """In a samples table, a numeric column of one metric, with the unit the file omits."""

    role: Literal["analyte"]
    metric: str = Field(min_length=1, max_length=METRIC_CODE_CHARS)
    unit: str | None = Field(default=None, min_length=1, max_length=UNIT_CHARS)

    @field_validator("metric", "unit")
    @classmethod
    def _trimmed(cls, text: str | None) -> str | None:
        if text is not None and text != text.strip():
            raise ValueError("has surrounding whitespace")
        return text


class SampleVolumeColumn(GrammarModel):
    """A column of volumes removed from the vessel."""

    role: Literal["sample_volume"]
    unit: Literal["L", "mL", "uL", "µL", "μL"]


class WithdrawalKindColumn(GrammarModel):
    """A column of withdrawal codes or labels declared by the profile."""

    role: Literal["withdrawal_kind"]
    labels: dict[str, WithdrawalKind] = Field(default_factory=dict)

    @field_validator("labels")
    @classmethod
    def _normalized(cls, labels: dict[str, WithdrawalKind]) -> dict[str, WithdrawalKind]:
        normalized = {label.strip().casefold(): code for label, code in labels.items()}
        if "" in normalized or len(normalized) != len(labels):
            raise ValueError(
                "withdrawal kind labels must be nonblank and unique after normalization"
            )
        return normalized


class SampleStorageColumn(GrammarModel):
    """A storage label column or a Celsius column with a declared value origin."""

    role: Annotated[Literal["sample_storage"], NotAChoice("Maps the sample storage column.")]
    origin: Annotated[
        StorageOrigin | None, NotAChoice("Declares the source of Celsius values.")
    ] = None


UNREAD_TEXTS = 100
UNREAD_TEXT_CHARS = 100


class RowLabels(GrammarModel):
    """Skip rows whose trimmed ``columns[column]`` cell matches ``texts`` (case-sensitive)."""

    column: int = Field(ge=0)
    texts: tuple[Annotated[str, Field(min_length=1, max_length=UNREAD_TEXT_CHARS)], ...] = Field(
        min_length=1, max_length=UNREAD_TEXTS
    )

    @field_validator("texts")
    @classmethod
    def _distinct_texts(cls, texts: tuple[str, ...]) -> tuple[str, ...]:
        padded = sorted(text for text in texts if text != text.strip())
        if padded:
            raise ValueError(f"unread texts {padded} have surrounding whitespace")
        repeated = sorted(text for text, count in Counter(texts).items() if count > 1)
        if repeated:
            raise ValueError(f"unread texts {repeated} repeat")
        return tuple(sorted(texts))

    def holds(self, text: str) -> bool:
        return text.strip() in self.texts


class UnreadColumn(GrammarModel):
    """A column that cannot be read as numbers, with the reason."""

    role: Literal["unread"]
    reason: UnreadReason
    unit_text: str | None = Field(default=None, exclude_if=lambda value: value is None)
    one_run: bool = Field(default=False, exclude_if=lambda value: not value)
    repeated: bool = Field(default=False, exclude_if=lambda value: not value)


Column = Annotated[
    TimeColumn
    | ValueColumn
    | IdentifierColumn
    | SeriesKeyColumn
    | TagColumn
    | UnitColumn
    | SampleCodeColumn
    | AssayRepeatColumn
    | AnalyteColumn
    | SampleVolumeColumn
    | WithdrawalKindColumn
    | SampleStorageColumn
    | UnreadColumn,
    Field(discriminator="role"),
]


def reads_numbers(column: Column) -> bool:
    """Return whether a column's cells are times or numbers, not labels."""
    if isinstance(column, SampleStorageColumn):
        return column.origin is not None
    return isinstance(column, TimeColumn | ValueColumn | AnalyteColumn | SampleVolumeColumn)


@dataclass(frozen=True)
class Selection:
    """Column positions left unread (exempt from cell rules) when reading selected series.

    Attributes:
        unread: Positions skipped in every row (unselected value/time columns under series labels).
        key: Series-key column position when filtering rows by key, or None.
        series: Series keys whose rows are read.
        elsewhere: Positions skipped in non-matching rows (all except key, identifier, unread_rows).
    """

    unread: frozenset[int] = frozenset()
    key: int | None = None
    series: frozenset[str] = frozenset()
    elsewhere: frozenset[int] = frozenset()

    def outside(self, key: str) -> frozenset[int]:
        """Return the positions unread in a row whose trimmed series key is ``key``."""
        return self.unread if key in self.series else self.elsewhere


class NumberFormat(GrammarModel):
    decimal: Literal[".", ","]
    grouping: bool = Field(default=False, exclude_if=lambda v: not v)
    missing: tuple[str, ...] = ()

    @field_validator("missing")
    @classmethod
    def _distinct_markers(cls, missing: tuple[str, ...]) -> tuple[str, ...]:
        if any(not marker or marker != marker.strip() for marker in missing):
            raise ValueError("a missing marker is blank or has surrounding whitespace")
        folded = Counter(marker.casefold() for marker in missing)
        if any(count > 1 for count in folded.values()):
            raise ValueError("missing markers repeat, ignoring case")
        return tuple(sorted(missing))


Position = Annotated[int, Field(ge=0)]


class SourceQuality(GrammarModel):
    pairs: tuple[tuple[Position, Position], ...] = ()
    exclude: tuple[tuple[Position, str], ...] = ()
    zero_good: tuple[tuple[Position, bool], ...] = ()
    uncertain_codes: tuple[Position, ...] = Field(default=(), exclude_if=lambda v: not v)
    unknown: Literal["questionable", "bad"] = "questionable"

    def validate_positions(self, width: int) -> None:
        if (
            any(q >= width for q in self.uncertain_codes)
            or any(max(p, q) >= width or p == q for p, q in self.pairs)
            or any(p >= width for p, _ in (*self.exclude, *self.zero_good))
        ):
            raise ValueError("a quality rule names an invalid column")
