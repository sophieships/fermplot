"""Workbooks written as Excel saves them: shared strings, built-in formats and merges."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from xml.sax.saxutils import escape, quoteattr

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_DOC = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_PROLOG = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
_EPOCHS = {False: datetime.fromisoformat("1899-12-30"), True: datetime.fromisoformat("1904-01-01")}
_DAY = timedelta(days=1)
_DATETIME_STYLE = 1
_DURATION_STYLE = 2
_BUILT_IN_FORMATS = (0, 22, 46)
_SAVED = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class Formula:
    """A formula cell and the number Excel cached for it when it last calculated.

    Attributes:
        text: The formula without its leading ``=``.
        cached: The cached result.
    """

    text: str
    cached: float


Value = str | float | datetime | timedelta | Formula | None


@dataclass(frozen=True)
class Worksheet:
    """One sheet's rows from A1, None for an empty cell, and its merged ranges.

    Attributes:
        name: The sheet's tab name.
        rows: The sheet's rows; a datetime is a naive wall time.
        merges: Each merged range as its zero-based top row, left column, bottom row and
            right column.
    """

    name: str
    rows: Sequence[Sequence[Value]]
    merges: Sequence[tuple[int, int, int, int]] = ()


def column_letters(column: int) -> str:
    """Return the letters of a zero-based column."""
    text, column = "", column + 1
    while column:
        column, rest = divmod(column - 1, 26)
        text = chr(65 + rest) + text
    return text


def serial(value: datetime, *, date1904: bool) -> float:
    """Return the serial number a workbook with the epoch ``date1904`` stores for a datetime."""
    return (value - _EPOCHS[date1904]) / _DAY


def _reference(row: int, column: int) -> str:
    return f"{column_letters(column)}{row + 1}"


def _cell(reference: str, value: Value, strings: dict[str, int], date1904: bool) -> str:
    if isinstance(value, str):
        index = strings.setdefault(value, len(strings))
        return f'<c r="{reference}" t="s"><v>{index}</v></c>'
    if isinstance(value, Formula):
        return f'<c r="{reference}"><f>{escape(value.text)}</f><v>{value.cached!r}</v></c>'
    if isinstance(value, datetime):
        stored = serial(value, date1904=date1904)
        return f'<c r="{reference}" s="{_DATETIME_STYLE}"><v>{stored!r}</v></c>'
    if isinstance(value, timedelta):
        return f'<c r="{reference}" s="{_DURATION_STYLE}"><v>{value / _DAY!r}</v></c>'
    return f'<c r="{reference}"><v>{value!r}</v></c>'


def _worksheet(sheet: Worksheet, strings: dict[str, int], date1904: bool) -> str:
    body = []
    last, width = 0, 0
    for row, values in enumerate(sheet.rows):
        cells = [
            _cell(_reference(row, column), value, strings, date1904)
            for column, value in enumerate(values)
            if value is not None
        ]
        if cells:
            last, width = row, max(width, len(values))
            spans = f"1:{len(values)}"
            body.append(f'<row r="{row + 1}" spans="{spans}">{"".join(cells)}</row>')
    extent = f"A1:{_reference(last, width - 1)}" if body else "A1"
    merges = "".join(
        f'<mergeCell ref="{_reference(top, left)}:{_reference(bottom, right)}"/>'
        for top, left, bottom, right in sheet.merges
    )
    return (
        f'{_PROLOG}<worksheet xmlns="{_MAIN}" xmlns:r="{_REL}"><dimension ref="{extent}"/>'
        '<sheetViews><sheetView workbookViewId="0"/></sheetViews>'
        f'<sheetFormatPr defaultRowHeight="15"/><sheetData>{"".join(body)}</sheetData>'
        + (f'<mergeCells count="{len(sheet.merges)}">{merges}</mergeCells>' if merges else "")
        + '<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3"'
        ' footer="0.3"/></worksheet>'
    )


def _styles() -> str:
    xfs = "".join(
        f'<xf numFmtId="{n}" fontId="0" fillId="0" borderId="0" xfId="0"'
        + (' applyNumberFormat="1"/>' if n else "/>")
        for n in _BUILT_IN_FORMATS
    )
    return (
        f'{_PROLOG}<styleSheet xmlns="{_MAIN}">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        f'</cellStyleXfs><cellXfs count="{len(_BUILT_IN_FORMATS)}">{xfs}</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )


def _package(sheets: Sequence[Worksheet], date1904: bool) -> dict[str, str]:
    strings: dict[str, int] = {}
    parts = {
        f"xl/worksheets/sheet{i}.xml": _worksheet(sheet, strings, date1904)
        for i, sheet in enumerate(sheets, start=1)
    }
    n = len(sheets)
    entries = "".join(
        f'<sheet name={quoteattr(sheet.name)} sheetId="{i}" r:id="rId{i}"/>'
        for i, sheet in enumerate(sheets, start=1)
    )
    relations = "".join(
        f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, n + 1)
    )
    relations += f'<Relationship Id="rId{n + 1}" Type="{_REL}/styles" Target="styles.xml"/>'
    relations += (
        f'<Relationship Id="rId{n + 2}" Type="{_REL}/sharedStrings" Target="sharedStrings.xml"/>'
    )
    shared = "".join(f"<si><t>{escape(text)}</t></si>" for text in strings)
    overrides = "".join(
        f'<Override PartName="/{name}" ContentType="{_DOC}.worksheet+xml"/>' for name in parts
    )
    epoch = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    return {
        "[Content_Types].xml": (
            f'{_PROLOG}<Types xmlns="{_TYPES}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_DOC}.sheet.main+xml"/>'
            f'<Override PartName="/xl/styles.xml" ContentType="{_DOC}.styles+xml"/>'
            f'<Override PartName="/xl/sharedStrings.xml" ContentType="{_DOC}.sharedStrings+xml"/>'
            f"{overrides}</Types>"
        ),
        "_rels/.rels": (
            f'{_PROLOG}<Relationships xmlns="{_PKG}"><Relationship Id="rId1" '
            f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'{_PROLOG}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}">{epoch}'
            "<bookViews><workbookView/></bookViews>"
            f"<sheets>{entries}</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{_PROLOG}<Relationships xmlns="{_PKG}">{relations}</Relationships>'
        ),
        "xl/styles.xml": _styles(),
        "xl/sharedStrings.xml": (
            f'{_PROLOG}<sst xmlns="{_MAIN}" count="{len(strings)}" '
            f'uniqueCount="{len(strings)}">{shared}</sst>'
        ),
        **parts,
    }


def workbook(sheets: Sequence[Worksheet], *, date1904: bool = False) -> bytes:
    """Return the bytes of an xlsx workbook holding ``sheets`` in tab order.

    Numbers are written in general format, a datetime in the built-in ``m/d/yyyy h:mm``
    and a duration in the built-in ``[h]:mm:ss``, each as a serial from the workbook's
    epoch. The bytes are the same on every call.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in _package(sheets, date1904).items():
            archive.writestr(zipfile.ZipInfo(name, _SAVED), text.encode(), zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
