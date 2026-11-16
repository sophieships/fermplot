"""Workbooks written part by part with the standard library, for the layout profile tests."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from tests.layout_profile_fixtures import HOURS, document, value

GENERAL, DATE, DATETIME, TIME, DURATION, PERCENT, THOUSANDS, GROUPED = range(8)
PLAIN, PERCENT_HUNDREDTHS, PERCENT_CUSTOM = range(8, 11)
_FORMATS = (0, 167, 164, 21, 165, 9, 166, 3, 0, 10, 168)
_CUSTOM = {
    164: "yyyy-mm-dd hh:mm:ss",
    165: "[h]:mm:ss",
    166: '#,##0,"k"',
    167: "yyyy-mm-dd",
    168: '0.0" pct"%',
}
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
HEADER = (
    '<row r="1"><c r="A1" t="inlineStr"><is><t>Time (h)</t></is></c>'
    '<c r="B1" t="inlineStr"><is><t>pH</t></is></c></row>'
)
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_DOC = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_PROLOG = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


@dataclass(frozen=True)
class Cell:
    """A cell beyond a plain value: a formula, an error, or a value in a given style."""

    value: Any = None
    style: int = GENERAL
    formula: str | None = None
    error: bool = False


@dataclass(frozen=True)
class Sheet:
    """A worksheet's rows from its top-left cell, and what it merges, hides and styles.

    ``rows[i][j]`` is the cell ``top + i`` rows and ``left + j`` columns from A1; None is
    an empty cell. Hidden rows and columns are one-based, and so are the rows and the
    first and last columns that ``row_styles`` and ``column_styles`` give a style.
    """

    rows: Sequence[Sequence[Any]]
    top: int = 0
    left: int = 0
    merges: Sequence[str] = ()
    hidden_rows: Sequence[int] = ()
    hidden_columns: Sequence[tuple[int, int]] = ()
    state: str = "visible"
    row_styles: Sequence[tuple[int, int]] = ()
    column_styles: Sequence[tuple[int, int, int]] = ()


def letters(column: int) -> str:
    """Return the letters of a zero-based column."""
    text, column = "", column + 1
    while column:
        column, rest = divmod(column - 1, 26)
        text = chr(65 + rest) + text
    return text


def serial(moment: date | time | timedelta, *, date1904: bool = False) -> float:
    """Return the number a workbook stores for a date, a time of day or a duration."""
    if isinstance(moment, timedelta):
        return moment / timedelta(days=1)
    if isinstance(moment, time):
        return serial(
            timedelta(
                hours=moment.hour,
                minutes=moment.minute,
                seconds=moment.second,
                microseconds=moment.microsecond,
            )
        )
    day = moment.date() if isinstance(moment, datetime) else moment
    days = (day - (date(1904, 1, 1) if date1904 else date(1899, 12, 30))).days
    clock = moment.time() if isinstance(moment, datetime) else time()
    return days + serial(clock)


def _typed(value: Any, date1904: bool) -> Cell:
    if isinstance(value, Cell):
        return value
    if isinstance(value, datetime):
        return Cell(serial(value, date1904=date1904), DATETIME)
    if isinstance(value, date):
        return Cell(serial(value, date1904=date1904), DATE)
    if isinstance(value, timedelta):
        return Cell(serial(value), DURATION)
    if isinstance(value, time):
        return Cell(serial(value), TIME)
    return Cell(value)


def _cell(reference: str, cell: Cell, strings: dict[str, int]) -> str:
    style = f' s="{cell.style}"' if cell.style else ""
    formula = "" if cell.formula is None else f"<f>{escape(cell.formula)}</f>"
    value = cell.value
    if cell.error:
        return f'<c r="{reference}" t="e"{style}>{formula}<v>{escape(value)}</v></c>'
    if value is None:
        return f'<c r="{reference}"{style}>{formula}</c>'
    if isinstance(value, bool):
        return f'<c r="{reference}" t="b"{style}>{formula}<v>{int(value)}</v></c>'
    if isinstance(value, str) and cell.formula is not None:
        return f'<c r="{reference}" t="str"{style}>{formula}<v>{escape(value)}</v></c>'
    if isinstance(value, str):
        index = strings.setdefault(value, len(strings))
        return f'<c r="{reference}" t="s"{style}><v>{index}</v></c>'
    return f'<c r="{reference}"{style}>{formula}<v>{value!r}</v></c>'


def _worksheet(sheet: Sheet, strings: dict[str, int], date1904: bool) -> str:
    rows: dict[int, list[str]] = {number: [] for number in sheet.hidden_rows}
    for i, cells in enumerate(sheet.rows):
        number = sheet.top + i + 1
        for j, content in enumerate(cells):
            if content is not None:
                reference = f"{letters(sheet.left + j)}{number}"
                rows.setdefault(number, []).append(
                    _cell(reference, _typed(content, date1904), strings)
                )
    attributes = {number: ' hidden="1"' for number in sheet.hidden_rows}
    for number, style in sheet.row_styles:
        rows.setdefault(number, [])
        attributes[number] = attributes.get(number, "") + f' s="{style}" customFormat="1"'
    body = "".join(
        f'<row r="{n}"{attributes.get(n, "")}>{"".join(rows[n])}</row>' for n in sorted(rows)
    )
    cols = "".join(f'<col min="{a}" max="{b}" hidden="1"/>' for a, b in sheet.hidden_columns)
    cols += "".join(f'<col min="{a}" max="{b}" style="{s}"/>' for a, b, s in sheet.column_styles)
    merges = "".join(f'<mergeCell ref="{ref}"/>' for ref in sheet.merges)
    return (
        f'{_PROLOG}<worksheet xmlns="{MAIN}" xmlns:r="{_REL}">'
        + (f"<cols>{cols}</cols>" if cols else "")
        + f"<sheetData>{body}</sheetData>"
        + (f'<mergeCells count="{len(sheet.merges)}">{merges}</mergeCells>' if merges else "")
        + "</worksheet>"
    )


def _styles() -> str:
    formats = "".join(
        f"<numFmt numFmtId={quoteattr(str(n))} formatCode={quoteattr(code)}/>"
        for n, code in _CUSTOM.items()
    )
    xfs = "".join(f'<xf numFmtId="{n}" applyNumberFormat="1"/>' for n in _FORMATS)
    return (
        f'{_PROLOG}<styleSheet xmlns="{MAIN}"><numFmts count="{len(_CUSTOM)}">{formats}</numFmts>'
        '<fonts count="1"><font/></fonts><fills count="1"><fill/></fills>'
        '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0"/>'
        f'</cellStyleXfs><cellXfs count="{len(_FORMATS)}">{xfs}</cellXfs></styleSheet>'
    )


def workbook(sheets: Mapping[str, Sheet], *, date1904: bool = False) -> bytes:
    """Return the bytes of an xlsx workbook holding ``sheets`` in order."""
    strings: dict[str, int] = {}
    parts = {
        f"xl/worksheets/sheet{i}.xml": _worksheet(sheet, strings, date1904)
        for i, sheet in enumerate(sheets.values(), start=1)
    }
    entries = "".join(
        f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"'
        + (f' state="{sheet.state}"' if sheet.state != "visible" else "")
        + "/>"
        for i, (name, sheet) in enumerate(sheets.items(), start=1)
    )
    pr = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    relations = "".join(
        f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    n = len(sheets)
    relations += f'<Relationship Id="rId{n + 1}" Type="{_REL}/styles" Target="styles.xml"/>'
    relations += (
        f'<Relationship Id="rId{n + 2}" Type="{_REL}/sharedStrings" Target="sharedStrings.xml"/>'
    )
    shared = "".join(f'<si><t xml:space="preserve">{escape(text)}</t></si>' for text in strings)
    overrides = "".join(
        f'<Override PartName="/{name}" ContentType="{_DOC}.worksheet+xml"/>' for name in parts
    )
    parts |= {
        "[Content_Types].xml": (
            f'{_PROLOG}<Types xmlns="{_TYPES}">'
            f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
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
            f'{_PROLOG}<workbook xmlns="{MAIN}" xmlns:r="{_REL}">{pr}<sheets>{entries}</sheets>'
            "</workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{_PROLOG}<Relationships xmlns="{_PKG}">{relations}</Relationships>'
        ),
        "xl/styles.xml": _styles(),
        "xl/sharedStrings.xml": (
            f'{_PROLOG}<sst xmlns="{MAIN}" count="{len(strings)}" '
            f'uniqueCount="{len(strings)}">{shared}</sst>'
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def one_sheet(rows: Sequence[Sequence[Any]], name: str = "Vessel 1", **fields: Any) -> bytes:
    """Return a workbook of one sheet named ``name``."""
    date1904 = fields.pop("date1904", False)
    return workbook({name: Sheet(rows, **fields)}, date1904=date1904)


def worksheet(rows: str, after: str = "") -> bytes:
    """Return a worksheet part of ``HEADER`` and ``rows``, with ``after`` past its sheet data."""
    return (
        f'<worksheet xmlns="{MAIN}"><sheetData>{HEADER}{rows}</sheetData>{after}</worksheet>'
    ).encode()


def part(data: bytes, name: str) -> bytes:
    """Return one part of a workbook."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.read(name)


def with_part(data: bytes, name: str, content: bytes) -> bytes:
    """Return the workbook with one part replaced or added."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as copy,
    ):
        for info in source.infolist():
            if info.filename != name:
                copy.writestr(info.filename, source.read(info))
        copy.writestr(name, content)
    return buffer.getvalue()


def chart_tab(data: bytes, number: int) -> bytes:
    """Return the workbook with its one-based ``number``-th sheet made a chart tab."""
    rels = "xl/_rels/workbook.xml.rels"
    worksheet = f'Id="rId{number}" Type="{_REL}/worksheet"'.encode()
    chart = worksheet.replace(b"/worksheet", b"/chartsheet")
    return with_part(data, rels, part(data, rels).replace(worksheet, chart))


def sheet_profile(
    find: list[str],
    columns: list[dict[str, Any]],
    *,
    sheet: str = "Vessel 1",
    header_rows: int = 1,
    **fields: Any,
) -> LayoutProfile:
    """Return a grammar 1 profile of one worksheet."""
    body = document(find, columns, **fields)
    body["container"] = {"kind": "workbook", "sheet": sheet, "header_rows": header_rows}
    return parse_profile(json.dumps(body))


ELAPSED = sheet_profile(["Time (h)", "pH"], [HOURS, value()], units="none")


def read_ok(data: bytes, layout: LayoutProfile, timezone: str | None = None) -> dict[str, Any]:
    """Return the executor's result for a workbook it reads."""
    result = execute(data, layout, timezone=timezone)
    assert result["success"], result.get("error")
    return result


def refusal(
    data: bytes, layout: LayoutProfile, timezone: str | None = None
) -> tuple[str, dict[str, Any]]:
    """Return the code and context of a workbook the executor refuses without a record."""
    result = execute(data, layout, timezone=timezone)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]
