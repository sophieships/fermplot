"""Assay reader for ChemoMetec NucleoView NC-200 result reports (``fermplot_nucleoview_v2``)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import ClassVar, Literal

from app.core.assay_rows import AssayRead, ReaderKey
from app.core.report_lines import (
    REPORT_FORMAT_UNKNOWN,
    REPORT_LINE_INVALID,
    REPORT_VALUE_UNEXPECTED,
    Line,
    ReportOptions,
    ReportSpec,
    any_text,
    checked_number,
    line_refusal,
    read_report,
    report_keys,
    report_refusal,
    time_refusal,
)
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import ParsedTimestamp, place_timestamp

PARSER_VERSION = "fermplot_nucleoview_v2"
V1_PARSER_VERSION = "fermplot_nucleoview_v1"
TIMESTAMP_POLICY = "nucleoview_offset_time_v1"
MARKERS = {"Instrument type": "NucleoView NC-200", "csv file version": "2"}
MAX_OFFSET_HOURS = 14

_TRAILER = re.compile(r"//\[[0-9A-F]{8}\]", re.ASCII)
_DATE_TIME = re.compile(r"(\d{4})(\d{2})(\d{2}) (\d{2})(\d{2})(\d{2})", re.ASCII)
_OFFSET = re.compile(r"[+-]?\d{1,2}", re.ASCII)
_DATE_TIME_KEY = "Date time"
_OFFSET_KEY = "Time zone offset"


def _fields(raw: str) -> list[str] | None:
    fields = raw.split(";")
    if len(fields) == 3 and not fields[2].strip():
        fields.pop()
    return fields if len(fields) == 2 else None


def _lines(text: list[str]) -> list[Line]:
    title = text[0] if text else ""
    fields = _fields(title)
    if fields is None or not fields[0].strip() or fields[1].strip():
        raise line_refusal(
            REPORT_FORMAT_UNKNOWN,
            "is not a protocol title and a blank value, so the file is not a NucleoView "
            "NC-200 report",
            0,
            title,
        )
    last = max((index for index, raw in enumerate(text) if raw.strip()), default=0)
    lines: list[Line] = []
    for index, raw in enumerate(text[1:], start=1):
        if not raw.strip() or (index == last and _TRAILER.fullmatch(raw.strip())):
            continue
        fields = _fields(raw)
        if fields is None:
            raise line_refusal(
                REPORT_LINE_INVALID, "is not a key and a value split by ';'", index, raw
            )
        if fields[0].strip() or fields[1].strip():
            lines.append(Line(index, fields[0], fields[1]))
    return lines


def _measured(lines: Mapping[str, Line], zone: str | None) -> ParsedTimestamp:
    stamp, offset = lines[_DATE_TIME_KEY], lines[_OFFSET_KEY]
    raw = stamp.value.strip()
    hours = offset.value.strip()
    if _OFFSET.fullmatch(hours) is None or abs(int(hours)) > MAX_OFFSET_HOURS:
        raise report_refusal(
            REPORT_VALUE_UNEXPECTED,
            f"is not a whole number of hours from UTC, at most {MAX_OFFSET_HOURS} either way",
            offset,
        )
    match = _DATE_TIME.fullmatch(raw)
    if match is None:
        raise time_refusal(stamp, "is not a time written as 'yyyymmdd hhmmss'")
    try:
        local = datetime(
            *(int(part) for part in match.groups()),
            tzinfo=timezone(timedelta(hours=int(hours))),
        )
    except ValueError as exc:
        raise time_refusal(stamp, "is not a calendar date and time") from exc
    return place_timestamp(local, zone, raw=raw, row_number=stamp.index + 1, column_name=stamp.key)


_UNREAD_TEXT = (
    "Operator",
    "cm filename",
    "Protocol template title",
    "Protocol template purpose",
    "Protocol template filename",
    "Protocol adaptation title",
    "Protocol adaptation purpose",
    "Protocol adaptation filename",
    "Instrument s/n",
    "Login ID",
    "PC",
    "Application SW version",
    "21 CFR Part 11",
    "Event log format",
)
SPEC = ReportSpec(
    name="NucleoView",
    lines=_lines,
    results={
        "Viability (%)": "%",
        "Live (cells/ml)": "cells/mL",
        "Dead (cells/ml)": "cells/mL",
        "Total (cells/ml)": "cells/mL",
        "Estimated cell diameter (um)": "um",
        "Estimated cell diameter [um]": "um",
        "Cell diameter standard deviation (um)": "um",
        "(%) of cells in aggregates with five or more cells": "%",
    },
    known={
        **dict.fromkeys(_UNREAD_TEXT, any_text),
        "Sample Volume (ul)": checked_number,
        "Dilution Volume (ul)": checked_number,
    },
    sample="Image",
    time=(_DATE_TIME_KEY, _OFFSET_KEY),
    measured=_measured,
    markers=MARKERS,
    dilution="Multiplication factor",
)


class NucleoViewOptions(ReportOptions):
    """The ``assay_reader`` form field that selects this reader."""

    parser_version: ClassVar[str] = PARSER_VERSION
    timestamp_policy: ClassVar[str] = TIMESTAMP_POLICY
    extensions: ClassVar[tuple[str, ...]] = (".csv",)
    spec: ClassVar[ReportSpec] = SPEC

    reader: Literal["nucleoview"]


class _V1Options(NucleoViewOptions):
    parser_version: ClassVar[str] = V1_PARSER_VERSION


class NucleoViewReader:
    """Read a NucleoView NC-200 result report, one sample's results, under its analyte map."""

    parser_version = PARSER_VERSION
    timestamp_policy = TIMESTAMP_POLICY
    options: ClassVar[type[NucleoViewOptions]] = NucleoViewOptions
    censored: ClassVar[bool] = True

    @classmethod
    def read(cls, data: bytes, interpretation: SourceInterpretation) -> AssayRead:
        """Read one assay row per result line whose key maps to a metric.

        The report states no draw time, so no row carries a sample time; each keeps its
        ``Date time`` as the instant it was measured, at the report's own UTC offset.

        Raises:
            LayoutRefusal: ``source_interpretation_unsupported`` when the stored
                interpretation is not one this reader reproduces, or the code of the
                first rule the file breaks.
            TimestampParseError: The ``Date time`` does not read.
        """
        return read_report(data, interpretation, cls.options, censored=cls.censored)

    @classmethod
    def keys(cls, data: bytes) -> list[ReaderKey]:
        """Return each result line the report holds, with the unit its key states.

        Raises:
            LayoutRefusal: The file is not a report this reader supports.
        """
        return report_keys(data, cls.options.spec)


class NucleoViewV1Reader(NucleoViewReader):
    """Read a source stored under ``fermplot_nucleoview_v1``, which refuses ``<8``."""

    parser_version = V1_PARSER_VERSION
    options = _V1Options
    censored = False
