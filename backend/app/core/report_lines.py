"""Analyser reports written as one key and value per line, read under a per-format spec."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import ClassVar

from pydantic import Field, field_validator

from app.core.assay_reader_options import MetricCode, ReaderOptions, stored_options
from app.core.assay_rows import AssayRead, Censoring, ParsedAssayRow, ReaderKey
from app.core.layout_profile.cells import CellRejected, read_result, read_value
from app.core.layout_profile.container import NUL, decode, nul_refusal, split_lines
from app.core.layout_profile.refusal import (
    LAYOUT_SAMPLE_CODE_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.layout_profile.samples import SAMPLE_CODE_CHARS
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import (
    TIMESTAMP_FORMAT_INVALID,
    ParsedTimestamp,
    TimestampParseError,
)

REPORT_FORMAT_UNKNOWN = "report_format_unknown"
REPORT_LINE_INVALID = "report_line_invalid"
REPORT_KEY_UNKNOWN = "report_key_unknown"
REPORT_KEY_REPEATED = "report_key_repeated"
REPORT_KEY_MISSING = "report_key_missing"
REPORT_RESULT_UNMAPPED = "report_result_unmapped"
REPORT_UNIT_MISSING = "report_unit_missing"
REPORT_VALUE_UNEXPECTED = "report_value_unexpected"


@dataclass(frozen=True)
class Line:
    """One key and value line of a report, at its 0-based index among the file's lines."""

    index: int
    key: str
    value: str


Check = Callable[[Line], None]


@dataclass(frozen=True)
class ReportSpec:
    """What every key of one report format means to its reader.

    Attributes:
        name: The format's name in refusals.
        lines: Splits the file's text lines into key and value lines, checking the format's
            title, headings and blank lines on the way.
        results: Each result key, mapped to the catalogue symbol of the unit the key
            states, or to None when it states none.
        known: Each metadata key the reader does not read, mapped to its value's check.
        sample: The key whose value is the sample code.
        time: The keys the measurement time is read from, by ``measured``.
        measured: Reads the measurement time from the ``time`` lines and the declared zone.
        markers: Each key whose value names the format or its version, mapped to the one
            value the reader supports.
        dilution: The key whose value is the dilution factor, if the format states one.
    """

    name: str
    lines: Callable[[list[str]], list[Line]]
    results: Mapping[str, str | None]
    known: Mapping[str, Check]
    sample: str
    time: tuple[str, ...]
    measured: Callable[[Mapping[str, Line], str | None], ParsedTimestamp]
    markers: Mapping[str, str] = field(default_factory=dict)
    dilution: str | None = None


class ReportOptions(ReaderOptions):
    """The options of a report reader.

    ``analytes`` maps each result key the file may hold to the metric code its value
    becomes, or to null for a result that is not read.
    """

    spec: ClassVar[ReportSpec]

    analytes: dict[str, MetricCode | None] = Field(min_length=1)

    @field_validator("analytes")
    @classmethod
    def _results_of_the_format(cls, analytes: dict[str, str | None]) -> dict[str, str | None]:
        unknown = sorted(set(analytes) - set(cls.spec.results))
        if unknown:
            raise ValueError(f"{unknown} are not results of a {cls.spec.name} report")
        return analytes


def report_refusal(
    code: str, rule: str, line: Line, *, at_key: bool = False, **extra: object
) -> LayoutRefusal:
    """Refuse the file at one line's value, or at its key."""
    column, position, text = ("key", 0, line.key) if at_key else (line.key, 1, line.value)
    return cell_refusal(
        code,
        rule,
        row_index=line.index,
        column=column,
        column_position=position,
        field="key" if at_key else "value",
        text=text,
        cell=None,
        **extra,
    )


def line_refusal(code: str, rule: str, index: int, text: str, **extra: object) -> LayoutRefusal:
    """Refuse the file at a line that is not a key and a value."""
    return cell_refusal(
        code,
        rule,
        row_index=index,
        column="line",
        column_position=0,
        field="line",
        text=text,
        cell=None,
        **extra,
    )


def time_refusal(line: Line, rule: str) -> TimestampParseError:
    """Refuse the file at a line whose value is not a time in the format's own writing."""
    return TimestampParseError(
        code=TIMESTAMP_FORMAT_INVALID,
        raw=line.value.strip(),
        row_number=line.index + 1,
        column_name=line.key,
        rule=rule,
    )


def any_text(line: Line) -> None:
    """Accept any value: the key is known and its value is not read."""


def blank(line: Line) -> None:
    """Refuse a value that is not blank.

    Raises:
        LayoutRefusal: ``report_value_unexpected``.
    """
    if line.value.strip():
        raise report_refusal(
            REPORT_VALUE_UNEXPECTED, "is not blank, and the reader reads nothing there", line
        )


def number(line: Line) -> float:
    """Return the finite number a line's value writes.

    Raises:
        LayoutRefusal: ``value_not_numeric`` or ``non_finite_value``.
    """
    try:
        return read_value(line.value, ".")
    except CellRejected as exc:
        raise report_refusal(exc.code, exc.rule, line) from exc


def _result(line: Line, *, censored: bool) -> tuple[float, Censoring | None]:
    try:
        return read_result(line.value, ".", censored=censored)
    except CellRejected as exc:
        raise report_refusal(exc.code, exc.rule, line) from exc


def checked_number(line: Line) -> None:
    """Refuse a value that is not a finite number.

    Raises:
        LayoutRefusal: ``value_not_numeric`` or ``non_finite_value``.
    """
    number(line)


def _missing(code: str, key: str, rule: str, spec: ReportSpec) -> LayoutRefusal:
    return LayoutRefusal(
        code,
        f"The file has no {echo(key)!r} line, so {rule}",
        {"key": key, "format": spec.name, "rule": rule},
    )


def _text_lines(data: bytes) -> list[str]:
    lines = split_lines(decode(data, "utf-8"))
    refusal = nul_refusal(((i, [line]) for i, line in enumerate(lines) if NUL in line), ())
    if refusal is not None:
        raise refusal
    return lines


class _Read:
    """One pass over a report's key and value lines under one analyte map."""

    def __init__(self, options: ReportOptions, *, censored: bool) -> None:
        self.spec = options.spec
        self.analytes = options.analytes
        self.censored = censored
        self.seen: dict[str, Line] = {}
        self.results: list[tuple[Line, str, str, tuple[float, Censoring | None]]] = []

    def line(self, line: Line) -> None:
        spec = self.spec
        first = self.seen.setdefault(line.key, line)
        if first is not line:
            raise report_refusal(
                REPORT_KEY_REPEATED,
                f"repeats the key of row {first.index + 1}",
                line,
                at_key=True,
                first_row=first.index + 1,
            )
        if line.key in spec.results:
            self.result(line)
        elif line.key in spec.known:
            spec.known[line.key](line)
        elif line.key not in (spec.sample, spec.dilution, *spec.time, *spec.markers):
            raise report_refusal(
                REPORT_KEY_UNKNOWN,
                f"is not a key the {spec.name} reader knows",
                line,
                at_key=True,
            )

    def result(self, line: Line) -> None:
        if line.key not in self.analytes:
            raise report_refusal(
                REPORT_RESULT_UNMAPPED,
                "is a result the reader's analyte map does not name",
                line,
                at_key=True,
            )
        metric = self.analytes[line.key]
        if metric is None:
            return
        unit = self.spec.results[line.key]
        if unit is None:
            raise report_refusal(
                REPORT_UNIT_MISSING,
                "states no unit, and the reader assumes none",
                line,
                at_key=True,
            )
        self.results.append((line, metric, unit, _result(line, censored=self.censored)))

    def rows(self, zone: str | None) -> list[ParsedAssayRow]:
        spec = self.spec
        needed = {spec.sample: "it names no sample"}
        needed |= dict.fromkeys(spec.time, "it states no measurement time")
        for key, rule in needed.items():
            if key not in self.seen:
                raise _missing(REPORT_KEY_MISSING, key, rule, spec)
        code = _sample_code(self.seen[spec.sample])
        when = spec.measured({key: self.seen[key] for key in spec.time}, zone)
        dilution = None if spec.dilution is None else self.seen.get(spec.dilution)
        factor = None if dilution is None else _dilution(dilution)
        return [
            ParsedAssayRow(
                row_number=line.index + 1,
                sample_code=code,
                analyte=metric,
                value=value,
                unit=unit,
                censoring=censoring,
                dilution_factor=factor,
                source_field=line.key,
                measured_at=when.utc,
            )
            for line, metric, unit, (value, censoring) in self.results
        ]


def _markers(lines: list[Line], spec: ReportSpec) -> None:
    report = f"a {spec.name} report this reader supports"
    for line in lines:
        supported = spec.markers.get(line.key)
        if supported is not None and line.value.strip() != supported:
            raise report_refusal(
                REPORT_FORMAT_UNKNOWN,
                f"is not {supported!r}, so the file is not {report}",
                line,
                expected=supported,
            )
    stated = {line.key for line in lines}
    for key in spec.markers:
        if key not in stated:
            raise _missing(REPORT_FORMAT_UNKNOWN, key, f"it is not {report}", spec)


def _sample_code(line: Line) -> str:
    code = line.value.strip()
    if not code:
        raise report_refusal(
            LAYOUT_SAMPLE_CODE_MISSING, "is blank, so the report names no sample", line
        )
    if len(code) > SAMPLE_CODE_CHARS:
        raise bound_refusal(
            "sample_code_chars",
            SAMPLE_CODE_CHARS,
            len(code),
            row=line.index + 1,
            column=line.key,
            column_position=1,
            value=echo(code),
        )
    return code


def _dilution(line: Line) -> float:
    factor = number(line)
    if factor <= 0:
        raise report_refusal(REPORT_VALUE_UNEXPECTED, "is not a dilution factor above 0", line)
    return factor


def read_report(
    data: bytes,
    interpretation: SourceInterpretation,
    options: type[ReportOptions],
    *,
    censored: bool,
) -> AssayRead:
    """Read a report under the analyte map its interpretation holds.

    Every line is accounted for: the format markers are checked before any value is read,
    a known metadata key is checked or read, a result key must be in the analyte map, and
    any other key refuses the file. With ``censored``, a read result written as a sign and
    a number, such as ``<8``, is that reporting bound with its censoring; a metadata
    number never is.

    Raises:
        LayoutRefusal: ``source_interpretation_unsupported`` when the stored
            interpretation is not one the reader reproduces, or the code of the first rule
            the file breaks.
        TimestampParseError: The measurement time does not read or place.
    """
    stored = stored_options(options, interpretation)
    lines = stored.spec.lines(_text_lines(data))
    _markers(lines, stored.spec)
    read = _Read(stored, censored=censored)
    for line in lines:
        read.line(line)
    return AssayRead(
        columns=tuple(line.key for line in lines), rows=read.rows(interpretation.timezone)
    )


def report_keys(data: bytes, spec: ReportSpec) -> list[ReaderKey]:
    """Return each result line a report holds, in file order, with the unit its spec states.

    Raises:
        LayoutRefusal: The file is not a report of the spec's format.
    """
    lines = spec.lines(_text_lines(data))
    _markers(lines, spec)
    keys = dict.fromkeys(line.key for line in lines if line.key in spec.results)
    return [ReaderKey(key, spec.results[key]) for key in keys]
