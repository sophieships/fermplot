"""Write a one-sheet xlsx workbook whose cells keep their source cells' kinds."""

from __future__ import annotations

import io
import math
import random
import zipfile
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from xml.sax.saxutils import escape, quoteattr

from app.core.layout_profile.grammar import MAX_COLUMNS
from app.core.layout_profile.xlsx_grid import Merge
from app.core.layout_profile.xlsx_sheet import INHERITED, SheetFacts, column_letters, reference
from skeleton_reading import SPACED_RE, SkeletonRefused
from skeleton_rewrite import Report
from skeleton_sheet import Sheet, as_moment, parse_span

DAY = timedelta(days=1)
FIRST_SERIAL_DAY = {False: date(1900, 3, 1), True: date(1904, 1, 1)}
EPOCH = {False: date(1899, 12, 30), True: date(1904, 1, 1)}
STYLES = {"general": 0, "date": 1, "datetime": 2, "time": 3, "duration": 4}
BASE_FORMATS = (
    (0, None),
    (164, "yyyy-mm-dd"),
    (165, "yyyy-mm-dd hh:mm:ss"),
    (21, None),
    (166, "[h]:mm:ss"),
)
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
SPREADSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml"
PROLOG = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
HIDDEN = ' hidden="1"'


class Writer:
    """The cells, strings and styles of the one-sheet workbook a skeleton is written as."""

    def __init__(self, source: Sheet, rng: random.Random, report: Report) -> None:
        """Start an empty sheet in the source's date system."""
        self.source = source
        self.rng = rng
        self.report = report
        self.strings: dict[str, int] = {}
        self.string_cells = 0
        self.scaled: list[str] = []

    def serial(self, moment: datetime, where: str) -> float:
        """Return the number a workbook stores for a date and time."""
        day = moment.date()
        if day < FIRST_SERIAL_DAY[self.source.date1904]:
            raise SkeletonRefused(f"{where}: a shifted date falls before the workbook's dates")
        return (day - EPOCH[self.source.date1904]).days + (moment - as_moment(day)) / DAY

    def style(self, row: int, column: int, kind: str) -> int:
        """Return the style of a cell: its scaling number format, else its kind's."""
        shown = self.source.facts.shown.get((row, column))
        if shown is None:
            return STYLES[kind]
        code, reason = shown
        if reason == INHERITED:
            where = reference(self.source.name, row, column)
            raise SkeletonRefused(f"{where}: a number format set on its row or column is not kept")
        self.report.keep("number format", code)
        if code not in self.scaled:
            self.scaled.append(code)
        return len(BASE_FORMATS) + self.scaled.index(code)

    def cell(self, row: int, column: int, new: str, keep: bool, at: str) -> str | None:
        """Return the cell the source cell at (row, column) is written as at `at`, if any.

        `new` is the planned text that replaces the cell's text; `keep` keeps a boolean.
        """
        facts, value = self.source.facts, self.source.rows[row][column]
        where = reference(self.source.name, row, column)
        if (row, column) in facts.errors:
            self.report.keep("unchanged cell", facts.errors[(row, column)])
            return f'<c r="{at}" t="e"><v>{escape(facts.errors[(row, column)])}</v></c>'
        if (row, column) in facts.uncached:
            return f'<c r="{at}"><f>NA()</f></c>'
        try:
            if isinstance(value, str):
                if not value:
                    return None
                lead, core, trail = SPACED_RE.fullmatch(value).groups()
                text = lead + new + trail if core else value
                index = self.strings.setdefault(text, len(self.strings))
                self.string_cells += 1
                return f'<c r="{at}" t="s"><v>{index}</v></c>'
            if isinstance(value, bool):
                flag = value if keep else self.rng.random() < 0.5
                if keep:
                    self.report.keep("unchanged cell", str(value).upper())
                return f'<c r="{at}" t="b"><v>{int(flag)}</v></c>'
            if isinstance(value, float):
                number, kind = float(new), "general"
            elif isinstance(value, date):
                moment = datetime.fromisoformat(new)
                number = self.serial(moment, where)
                kind = "datetime" if isinstance(value, datetime) else "date"
            elif isinstance(value, time):
                number, kind = (parse_span(new) % DAY) / DAY, "time"
            else:
                number, kind = parse_span(new) / DAY, "duration"
        except ValueError as error:
            raise SkeletonRefused(f"{where}: {new!r} cannot be written as its kind") from error
        if not math.isfinite(number):
            raise SkeletonRefused(f"{where}: a replacement number is out of range")
        return f'<c r="{at}" s="{self.style(row, column, kind)}"><v>{number!r}</v></c>'

    def styles_part(self) -> str:
        """Return the styles part: the base number formats and each scaling one kept."""
        formats = [*BASE_FORMATS, *((167 + i, code) for i, code in enumerate(self.scaled))]
        custom = [(number, code) for number, code in formats if code is not None]
        codes = "".join(
            f'<numFmt numFmtId="{number}" formatCode={quoteattr(code)}/>' for number, code in custom
        )
        xfs = "".join(
            f'<xf numFmtId="{number}" fontId="0" fillId="0" borderId="0" xfId="0"'
            ' applyNumberFormat="1"/>'
            for number, _ in formats
        )
        return (
            f'{PROLOG}<styleSheet xmlns="{MAIN}"><numFmts count="{len(custom)}">{codes}</numFmts>'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
            f'</cellStyleXfs><cellXfs count="{len(formats)}">{xfs}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            "</styleSheet>"
        )

    def strings_part(self) -> str:
        """Return the shared strings part."""
        items = "".join(
            f'<si><t xml:space="preserve">{escape(text)}</t></si>' for text in self.strings
        )
        return (
            f'{PROLOG}<sst xmlns="{MAIN}" count="{self.string_cells}"'
            f' uniqueCount="{len(self.strings)}">{items}</sst>'
        )


def kept_merges(source: Sheet, moved: dict[int, int]) -> list[Merge]:
    """Return the merged ranges whose rows are all kept, on the rows they moved to."""
    merges = []
    for (top, first), (bottom, last) in source.merges:
        rows = range(top, bottom + 1)
        if all(row in moved for row in rows) and moved[bottom] - moved[top] == bottom - top:
            merges.append(((moved[top], first), (moved[bottom], last)))
    return merges


def hidden_spans(facts: SheetFacts) -> list[tuple[int, int]]:
    """Return each run of hidden columns as its zero-based first and last column."""
    spans: list[tuple[int, int]] = []
    for column in range(MAX_COLUMNS):
        if facts.column_hidden(column):
            if spans and spans[-1][1] == column - 1:
                spans[-1] = (spans[-1][0], column)
            else:
                spans.append((column, column))
    return spans


def worksheet_part(
    rows: dict[int, list[str]], hidden: set[int], source: Sheet, merges: Sequence[Merge]
) -> str:
    """Return a worksheet part of these written rows, hidden rows, merges and hidden columns."""
    body = "".join(
        f'<row r="{row + 1}"{HIDDEN if row in hidden else ""}>{"".join(rows.get(row, []))}</row>'
        for row in sorted(set(rows) | hidden)
    )
    columns = "".join(
        f'<col min="{first + 1}" max="{last + 1}" hidden="1"/>'
        for first, last in hidden_spans(source.facts)
    )
    ranges = "".join(
        f'<mergeCell ref="{column_letters(first)}{top + 1}:{column_letters(last)}{bottom + 1}"/>'
        for (top, first), (bottom, last) in merges
    )
    return (
        f'{PROLOG}<worksheet xmlns="{MAIN}" xmlns:r="{RELATIONS}">'
        + (f"<cols>{columns}</cols>" if columns else "")
        + f"<sheetData>{body}</sheetData>"
        + (f'<mergeCells count="{len(merges)}">{ranges}</mergeCells>' if merges else "")
        + "</worksheet>"
    )


def package(source: Sheet, worksheet: str, writer: Writer) -> bytes:
    """Return the workbook archive of one worksheet, the same bytes for the same parts.

    The sheet keeps its name, which a layout profile finds it by. It is visible even when
    the source hides it, because a workbook's only sheet cannot be hidden.
    """
    writer.report.keep("sheet", source.name)
    date1904 = ' date1904="1"' if source.date1904 else ""
    parts = {
        "[Content_Types].xml": (
            f'{PROLOG}<Types xmlns="{TYPES}">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{SPREADSHEET}.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{SPREADSHEET}.worksheet+xml"/>'
            f'<Override PartName="/xl/styles.xml" ContentType="{SPREADSHEET}.styles+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" '
            f'ContentType="{SPREADSHEET}.sharedStrings+xml"/></Types>'
        ),
        "_rels/.rels": (
            f'{PROLOG}<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
            f'Type="{RELATIONS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'{PROLOG}<workbook xmlns="{MAIN}" xmlns:r="{RELATIONS}"><workbookPr{date1904}/>'
            f'<sheets><sheet name={quoteattr(source.name)} sheetId="1" r:id="rId1"/>'
            "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            f'{PROLOG}<Relationships xmlns="{PACKAGE}">'
            f'<Relationship Id="rId1" Type="{RELATIONS}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{RELATIONS}/styles" Target="styles.xml"/>'
            f'<Relationship Id="rId3" Type="{RELATIONS}/sharedStrings" Target="sharedStrings.xml"/>'
            "</Relationships>"
        ),
        "xl/worksheets/sheet1.xml": worksheet,
        "xl/styles.xml": writer.styles_part(),
        "xl/sharedStrings.xml": writer.strings_part(),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text)
    return buffer.getvalue()
