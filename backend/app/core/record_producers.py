"""The record contract every parser family implements for the ingestion parse step."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, ClassVar, Literal, NotRequired, Protocol, Self, TypedDict

from app.core.assay_rows import AssayRead
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import SOURCE_INTERPRETATION_UNSUPPORTED

OriginKind = Literal["declared", "derived"]
HeaderResolution = tuple[
    str, Literal["resolved", "fuzzy", "ambiguous", "unresolved"], list[str] | None
]

REACTOR_TERMS = (
    "br",
    "cstr",
    "r",
    "v",
    "f",
    "run",
    "vessel",
    "reactor",
    "bioreactor",
    "fermenter",
    "tank",
    "ferm",
    "unit",
)

TRAILING_HEADER_UNIT = re.compile(r"\s*(?:\([^)]*\)|\[[^\]]*\])\s*$")
_BRACKET = re.compile(r"\[([^\[\]]*)\]|\(([^()]*)\)")
_LOOSE_UNIT = re.compile(r"(?:\s+(°C|rpm|RPM|%|g/L|mg/L|mM|mL|L)|_(C))$")
NEUTRAL = frozenset({"offline", "online", "pv", "ist", "actual", "value", "probe", "measured", "-"})
UNIT_RAW_LIMIT = 50


def stated_unit(text: str | None) -> str | None:
    """Return a source's stated unit as every reader keeps it in ``unit_raw``.

    Surrounding whitespace is no part of a unit, so it is trimmed before the cut at
    ``UNIT_RAW_LIMIT``, and blank text states no unit.
    """
    return (text or "").strip()[:UNIT_RAW_LIMIT] or None


def header_parts(header: str, *, keep_qualifiers: bool = False) -> tuple[str, list[str]]:
    """Keep every annotation for validation, including consecutive brackets."""
    parts = []

    def extract(match: re.Match[str]) -> str:
        parts.append((match[1] or match[2] or "").strip())
        return " "

    name, *comma = _BRACKET.sub(extract, header).split(",")
    name = _LOOSE_UNIT.sub(extract, name.strip()).strip()
    parts.extend(item.strip() for item in comma)
    if name.casefold().endswith("cells/ml"):
        parts = ["10^6 cells/mL" if part == "x10^6" else part for part in parts]
    return name, [
        part for part in parts if part and (keep_qualifiers or part.casefold() not in NEUTRAL)
    ]


def is_wavelength(name: str, part: str) -> bool:
    return bool(
        re.fullmatch(r"600\s*(?:nm)?", part, re.I)
        and re.search(
            r"(?:^|[ ./_:-])(?:od(?: ?600)?|do|optical density|optische dichte|"
            r"densidad óptica|absorbance|d\.o\.)$",
            name,
            re.I,
        )
    )


def header_unit(header: str) -> str | None:
    """Read the unit text separately from channel qualifiers and OD wavelengths."""
    name, parts = header_parts(header)
    if not parts and re.search(r"(?:\[\s*-\s*\]|\(\s*-\s*\)|,\s*-)\s*$", header):
        return "-"
    for part in parts:
        if is_wavelength(name, part):
            continue
        return stated_unit(part)
    return None


def unit_may_be_cut(unit_raw: str | None) -> bool:
    """Whether the reader's cut may have changed a stated unit, so it names no unit."""
    return unit_raw is not None and len(unit_raw) >= UNIT_RAW_LIMIT


class RawRecord(TypedDict):
    """One source observation parsed from an uploaded file."""

    row_index: int
    column_name: str
    column_position: int
    time_column_position: int
    coordinate_frame: Literal["absolute_utc", "source_relative"]
    time_raw: str
    time_hours: float
    ts_utc: datetime | None
    value_raw: str
    value_numeric: float | None
    value_condition: str
    unit_raw: str | None
    timestamp_timezone: NotRequired[str | None]
    source_offset: NotRequired[str | None]
    time_source: NotRequired[str]
    raw_metadata: dict[str, Any] | None
    channel_descriptor: NotRequired[dict[str, str | None]]


class ParseResult(TypedDict):
    """The outcome of parsing one source file; a failure carries a coded error."""

    success: bool
    raw_records: list[RawRecord]
    metadata: dict[str, Any]
    error: NotRequired[str]
    error_code: NotRequired[str]
    error_context: NotRequired[dict[str, Any]]


class RecordProducer(Protocol):
    """A parser family registered under the ``parser_version`` it implements.

    Attributes:
        parser_version: The stored ``data_sources.parser_version`` this producer reads.
        timestamp_policy: The only ``timestamp_policy`` this producer reproduces.
        source_format: The source format's name in messages, such as ``CSV``.
        column_noun: The plural name messages give the source's columns.
    """

    parser_version: str
    timestamp_policy: str
    source_format: ClassVar[str]
    column_noun: ClassVar[str]

    @classmethod
    def for_interpretation(
        cls,
        interpretation: SourceInterpretation,
        origin_ts_utc: datetime | None,
        origin_kind: OriginKind | None,
    ) -> Self:
        """Build a producer for one stored source interpretation and run origin."""
        ...

    def parse_to_raw(self, file_path: str, *, expected_checksum: str | None = None) -> ParseResult:
        """Parse the stored source file into raw records without metric resolution.

        A file whose SHA-256 is not ``expected_checksum`` is refused before it is parsed.
        """
        ...

    def column_label(self, column_name: str) -> str:
        """Return the source's own name for a record's ``column_name``."""
        ...


class SampleReader(Protocol):
    """An assay export format registered under the ``parser_version`` it implements.

    Attributes:
        parser_version: The stored ``data_sources.parser_version`` this reader reads.
        timestamp_policy: The only ``timestamp_policy`` this reader reproduces.
    """

    parser_version: str
    timestamp_policy: str

    @classmethod
    def read(cls, data: bytes, interpretation: SourceInterpretation) -> AssayRead:
        """Read a stored file into assay rows, or raise a coded refusal that names the cell."""
        ...


class _Implementation(Protocol):
    parser_version: str
    timestamp_policy: str


def implements(implementation: _Implementation, interpretation: SourceInterpretation) -> bool:
    """Return whether ``interpretation`` is the exact profile ``implementation`` reproduces."""
    return (
        interpretation.parser_version == implementation.parser_version
        and interpretation.timestamp_policy == implementation.timestamp_policy
    )


def unsupported_interpretation_result(interpretation: SourceInterpretation) -> ParseResult:
    """Reject a stored parser profile this runtime cannot reproduce."""
    return {
        "success": False,
        "error": (
            "Stored source interpretation requires unavailable parser profile "
            f"{interpretation.parser_version!r}/"
            f"{interpretation.timestamp_policy!r}"
        ),
        "error_code": SOURCE_INTERPRETATION_UNSUPPORTED,
        "error_context": {
            "parser_version": interpretation.parser_version,
            "timestamp_policy": interpretation.timestamp_policy,
        },
        "metadata": {},
        "raw_records": [],
    }
