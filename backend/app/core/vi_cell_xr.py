"""Assay reader for Beckman Coulter Vi-CELL XR text reports (``fermplot_vicell_xr_v2``)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import ClassVar, Literal

from app.core.assay_rows import AssayRead, ReaderKey
from app.core.report_lines import (
    REPORT_FORMAT_UNKNOWN,
    REPORT_LINE_INVALID,
    Line,
    ReportOptions,
    ReportSpec,
    any_text,
    blank,
    checked_number,
    line_refusal,
    read_report,
    report_keys,
    time_refusal,
)
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import ParsedTimestamp, place_timestamp

PARSER_VERSION = "fermplot_vicell_xr_v2"
V1_PARSER_VERSION = "fermplot_vicell_xr_v1"
TIMESTAMP_POLICY = "vi_cell_xr_local_time_v1"
TITLES = ("Vi-CELL XR 2.06.3",)

_HEADINGS = ("Results:", "Settings:")
_KEY_VALUE = re.compile(r"(?P<key>.+?) :(?: (?P<value>.*))?")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_TIME = re.compile(
    rf"(?P<day>\d{{1,2}}) (?P<month>{'|'.join(_MONTHS)}) (?P<year>\d{{4}}) {{1,2}}"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2}) (?P<half>AM|PM)",
    re.ASCII,
)
_RUN_DATE = "RunDate"


def _lines(text: list[str]) -> list[Line]:
    title = text[0] if text else ""
    if title not in TITLES:
        named = " or ".join(repr(known) for known in TITLES)
        raise line_refusal(
            REPORT_FORMAT_UNKNOWN,
            f"is not {named}, so the file is not a Vi-CELL XR report this reader supports",
            0,
            title,
            supported=list(TITLES),
        )
    lines: list[Line] = []
    headings = iter(_HEADINGS)
    for index, raw in enumerate(text[1:], start=1):
        if not raw.strip():
            continue
        if raw in _HEADINGS:
            if raw != next(headings, None):
                order = " then ".join(repr(heading) for heading in _HEADINGS)
                rule = f"is not a heading in the order {order}, each once"
                raise line_refusal(REPORT_LINE_INVALID, rule, index, raw)
            continue
        match = _KEY_VALUE.fullmatch(raw)
        if match is None:
            raise line_refusal(
                REPORT_LINE_INVALID, "is not a key and a value split by ' : '", index, raw
            )
        lines.append(Line(index, match["key"], match["value"] or ""))
    return lines


def _wall_time(line: Line) -> datetime:
    raw = line.value.strip()
    match = _TIME.fullmatch(raw)
    if match is None or not 1 <= int(match["hour"]) <= 12:
        raise time_refusal(line, "is not a time written as '29 Sep 2023  5:21:32 AM'")
    hour = int(match["hour"]) % 12 + (12 if match["half"] == "PM" else 0)
    try:
        return datetime(  # noqa: DTZ001 - a wall time the declared timezone places later
            int(match["year"]),
            _MONTHS.index(match["month"]) + 1,
            int(match["day"]),
            hour,
            int(match["minute"]),
            int(match["second"]),
        )
    except ValueError as exc:
        raise time_refusal(line, "is not a calendar date and time") from exc


def _checked_time(line: Line) -> None:
    _wall_time(line)


def _measured(lines: Mapping[str, Line], zone: str | None) -> ParsedTimestamp:
    line = lines[_RUN_DATE]
    return place_timestamp(
        _wall_time(line),
        zone,
        raw=line.value.strip(),
        row_number=line.index + 1,
        column_name=line.key,
    )


_UNREAD_TEXT = (
    "File name",
    "Unit S/N",
    "User",
    "Analysis version",
    "Cell type",
    "Field of view (microns)",
    "Image size",
    "Comment",
    "SizeData",
    "ViableSizeData",
    "CircData",
    "ViableCircData",
    "ViabilityData",
    "CountData",
    "ViableCellsData",
    "TotalPerMlData",
    "ViablePerMlData",
    "AvgDiamData",
    "AvgCircData",
    "BackgroundData",
    "ClusterSizeData",
    "ImageDirectory",
    "ImageBaseName",
)
_UNREAD_NUMBERS = (
    "Cell brightness (%)",
    "Viable cell spot brightness (%)",
    "Minimum diameter (microns)",
    "Maximum diameter (microns)",
    "Viable spot area",
    "Minimum circularity",
    "Frames",
    "Cell sharpness",
    "Aspirate cycles",
    "Trypan blue mixing cycles",
    "Internal Dilution",
    "Decluster degree",
    "Number of bins",
    "Microns/pixel ratio",
    "Sample depth (microns)",
    "Probe volume (ml x 10^-6)",
)
SPEC = ReportSpec(
    name="Vi-CELL XR",
    lines=_lines,
    results={
        "Images": None,
        "Saved images": None,
        "Total cells": None,
        "Viable cells": None,
        "Nonviable cells": None,
        "Viability (%)": "%",
        "Total cells / ml (x 10^6)": "10^6 cells/mL",
        "Total viable cells / ml (x 10^6)": "10^6 cells/mL",
        "Average diameter (microns)": "um",
        "Average circularity": None,
        "Average cells / image": None,
        "Total diameter sum": None,
        "Total circularity sum": None,
        "Background intensity sum": None,
    },
    known={
        **dict.fromkeys(_UNREAD_TEXT, any_text),
        **dict.fromkeys(_UNREAD_NUMBERS, checked_number),
        "Time": blank,
        "LogDate": _checked_time,
        "FileDate": _checked_time,
    },
    sample="Sample ID",
    time=(_RUN_DATE,),
    measured=_measured,
    dilution="Dilution",
)


class ViCellXrOptions(ReportOptions):
    """The ``assay_reader`` form field that selects this reader."""

    parser_version: ClassVar[str] = PARSER_VERSION
    timestamp_policy: ClassVar[str] = TIMESTAMP_POLICY
    extensions: ClassVar[tuple[str, ...]] = (".txt",)
    spec: ClassVar[ReportSpec] = SPEC

    reader: Literal["vi_cell_xr"]


class _V1Options(ViCellXrOptions):
    parser_version: ClassVar[str] = V1_PARSER_VERSION


class ViCellXrReader:
    """Read a Vi-CELL XR text report, one sample's results, under its analyte map."""

    parser_version = PARSER_VERSION
    timestamp_policy = TIMESTAMP_POLICY
    options: ClassVar[type[ViCellXrOptions]] = ViCellXrOptions
    censored: ClassVar[bool] = True

    @classmethod
    def read(cls, data: bytes, interpretation: SourceInterpretation) -> AssayRead:
        """Read one assay row per result line whose key maps to a metric.

        The report states no draw time, so no row carries a sample time; each keeps its
        ``RunDate`` as the instant it was measured, a wall time in the declared zone.

        Raises:
            LayoutRefusal: ``source_interpretation_unsupported`` when the stored
                interpretation is not one this reader reproduces, or the code of the
                first rule the file breaks.
            TimestampParseError: A ``RunDate``, ``LogDate`` or ``FileDate`` does not read,
                or a ``RunDate`` has no zone to place it in.
        """
        return read_report(data, interpretation, cls.options, censored=cls.censored)

    @classmethod
    def keys(cls, data: bytes) -> list[ReaderKey]:
        """Return each result line the report holds, with the unit its key states.

        Raises:
            LayoutRefusal: The file is not a report this reader supports.
        """
        return report_keys(data, cls.options.spec)


class ViCellXrV1Reader(ViCellXrReader):
    """Read a source stored under ``fermplot_vicell_xr_v1``, which refuses ``< 0.5``."""

    parser_version = V1_PARSER_VERSION
    options = _V1Options
    censored = False
