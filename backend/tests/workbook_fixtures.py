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
from app.core.layout_profile.xlsx_grid import read_grid
from tests.layout_profile_fixtures import HOURS, document, timestamp, value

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


SKELETON_MIDNIGHTS = (
    datetime.fromisoformat("2024-04-17T00:00"),
    datetime.fromisoformat("2024-04-18T00:00"),
)
_DATE_HEADERS = ["Time (h)", "pH", "DO", "Air", "Feed", "Base", "0001-01-01", "9999-12-31"]
_SHEET_PART = "xl/worksheets/sheet1.xml"
_STRINGS_PART = "xl/sharedStrings.xml"
_STYLES_PART = "xl/styles.xml"


def skeleton_date_headers() -> bytes:
    """Return a workbook with date-shaped text in its header."""
    return one_sheet([_DATE_HEADERS, list(range(8)), list(range(1, 9))])


def skeleton_stamps(date1904: bool, *, hidden: bool = False) -> bytes:
    """Return a workbook with fractional timestamps in the chosen date system."""
    start = datetime.fromisoformat("2026-03-01T08:00:00.250")
    return one_sheet(
        [["Stamp", "pH"], [start, 7.0], [start + timedelta(days=400), 7.2]],
        date1904=date1904,
        state="veryHidden" if hidden else "visible",
    )


def skeleton_value_storage(variant: str) -> bytes:
    """Return a workbook with a cached reading and the selected header storage."""
    rows = [["Time (h)", "pH"], [0.0, Cell(7.0, formula="3+4")], [1.0, 7.1]]
    source = one_sheet(rows, hidden_rows=[3], hidden_columns=[(2, 2)])
    if variant == "rich-text":
        xml = part(source, _STRINGS_PART).replace(
            b'<t xml:space="preserve">Time (h)</t>',
            b'<r><t>Time</t></r><r><t xml:space="preserve"> (h)</t></r>'
            b'<rPh sb="0" eb="4"><t>phonetic annotation</t></rPh>',
        )
        return with_part(source, _STRINGS_PART, xml)
    if variant == "inline-string":
        xml = part(source, _SHEET_PART).replace(
            b't="s"><v>0</v>', b't="inlineStr"><is><t>Time (h)</t></is>'
        )
        return with_part(source, _SHEET_PART, xml)
    return source


def _builtin_duration() -> bytes:
    rows = [["Clock", "pH"], [timedelta(hours=21), 7.0], [timedelta(hours=25), 7.1]]
    source = one_sheet(rows)
    styles = part(source, _STYLES_PART).replace(b'<xf numFmtId="165"', b'<xf numFmtId="46"')
    return with_part(source, _STYLES_PART, styles)


def skeleton_profile_cases() -> list[tuple[str, bytes, LayoutProfile, tuple[int, int, int, int]]]:
    """Return one-sheet skeleton inputs and their profiles and expected row counts."""
    stamps = sheet_profile(["Stamp", "pH"], [timestamp(), value()], units="none")
    hms = {"role": "time", "time": {"kind": "elapsed_hms"}}
    clocks = sheet_profile(["Clock", "pH"], [hms, value()], units="none")
    two_rows = (2, 0, 0, 0)
    return [
        ("1904-hidden-sheet", skeleton_stamps(True, hidden=True), stamps, two_rows),
        ("1900", skeleton_stamps(False), stamps, two_rows),
        (
            "midnight-dates",
            one_sheet(
                [["Stamp", "pH"], [SKELETON_MIDNIGHTS[0], 7.0], [SKELETON_MIDNIGHTS[1], 7.1]]
            ),
            stamps,
            two_rows,
        ),
        (
            "date-shaped-names",
            skeleton_date_headers(),
            sheet_profile(_DATE_HEADERS, [HOURS, *[value() for _ in range(7)]]),
            two_rows,
        ),
        (
            "plain",
            one_sheet([["A", "B", "C"], [0.0, 7.0, 1.0], [1.0, 7.1, 2.0]]),
            sheet_profile(["A", "B", "C"], [HOURS, value(), value()], units="none"),
            two_rows,
        ),
        (
            "boolean-name",
            one_sheet([["Time (h)", True], [0.0, 7.0], [1.0, 7.1]]),
            sheet_profile(["Time (h)", "TRUE"], [HOURS, value()], units="none"),
            two_rows,
        ),
        (
            "times-and-durations",
            one_sheet(
                [["Clock", "pH"], [time(20), 7.0], [timedelta(hours=21), 7.0], [time(22), 7.0]]
            ),
            clocks,
            (3, 0, 0, 0),
        ),
        (
            "late-times-of-day",
            one_sheet(
                [
                    ["Clock", "pH"],
                    *(
                        [time(h, m), 7.0]
                        for h, m in ((21, 45), (22, 15), (22, 45), (23, 15), (23, 45))
                    ),
                ]
            ),
            clocks,
            (5, 0, 0, 0),
        ),
        ("built-in-duration-format", _builtin_duration(), clocks, two_rows),
        (
            "bidirectional-name",
            one_sheet([["Time (h)", "pH\u202eHIDDEN"], [0.0, 7.0], [1.0, 7.1]]),
            sheet_profile(["Time (h)", "pH\u202eHIDDEN"], [HOURS, value()], units="none"),
            two_rows,
        ),
        (
            "terminal-escaped-names",
            one_sheet([["marker\ntext", "'marker\\ntext'", "pH"], [0, 1, 7], [1, 2, 7.1]]),
            sheet_profile(["marker\ntext", "'marker\\ntext'", "pH"], [HOURS, value(), value()]),
            two_rows,
        ),
        (
            "cli-workbook",
            one_sheet([["Time (h)", "pH"], [0.0, 7.0], [1.0, 7.1]]),
            ELAPSED,
            two_rows,
        ),
        *(
            (variant, skeleton_value_storage(variant), ELAPSED, two_rows)
            for variant in ("cached-formula", "rich-text", "inline-string")
        ),
    ]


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


def grid_cells(data: bytes, sheet: str = "Vessel 1") -> tuple[Any, dict[tuple[int, int], Any]]:
    """Read a workbook sheet as its parts and its non-empty cells by position."""
    parts, grid = read_grid(data, sheet)
    cells: dict[tuple[int, int], Any] = {
        (row, grid.offset + index): cell
        for row, values in enumerate(grid.rows)
        for index, cell in enumerate(values)
        if cell != ""
    }
    cells |= {position: ("error", text) for position, text in parts.facts.errors.items()}
    cells |= {position: ("uncached",) for position in parts.facts.uncached}
    return parts, cells
