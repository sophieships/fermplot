"""A hostile workbook refuses at a bound or a structure rule before it costs more than a bound."""

import io
import struct
import zipfile
from time import perf_counter

import pytest

from app.core.layout_profile import workbook as workbook_reader
from app.core.layout_profile import xlsx_bounds, xlsx_sheet
from app.core.layout_profile.grammar import MAX_COLUMNS
from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import HOURS, value
from tests.workbook_fixtures import (
    ELAPSED,
    HEADER,
    MAIN,
    Sheet,
    one_sheet,
    part,
    read_ok,
    refusal,
    sheet_profile,
    with_part,
    workbook,
    worksheet,
)

SHEET = "xl/worksheets/sheet1.xml"
STRINGS = "xl/sharedStrings.xml"
ROWS = [["Time (h)", "pH"], [0, 7.0], [1, 7.1]]
NAMES = (
    b'</sheets><definedNames><definedName name="a">1</definedName>'
    b'<definedName name="b">2</definedName></definedNames>'
)


class _Unread:
    @staticmethod
    def from_filelike(_):
        raise AssertionError("calamine read a workbook the scan refuses")


@pytest.fixture
def unread(monkeypatch):
    """Fail the test if calamine opens the workbook."""
    monkeypatch.setattr(workbook_reader, "CalamineWorkbook", _Unread)


def _edited(member: str, old: bytes, new: bytes) -> bytes:
    data = one_sheet(ROWS)
    return with_part(data, member, part(data, member).replace(old, new))


BOUND_CASES = [
    ("directory_bytes", 100, one_sheet(ROWS)),
    ("members", 3, one_sheet(ROWS)),
    ("member_bytes", 200, one_sheet(ROWS)),
    ("read_bytes", 2_000, one_sheet(ROWS)),
    ("depth", 3, one_sheet(ROWS)),
    ("sheets", 1, workbook({"Vessel 1": Sheet(ROWS), "Vessel 2": Sheet(ROWS)})),
    ("relationships", 2, one_sheet(ROWS)),
    ("defined_names", 1, _edited("xl/workbook.xml", b"</sheets>", NAMES)),
    ("number_formats", 3, one_sheet(ROWS)),
    ("format_chars", 10, one_sheet(ROWS)),
    ("styles", 7, one_sheet(ROWS)),
    ("shared_strings", 1, one_sheet(ROWS)),
    ("shared_text", 5, one_sheet(ROWS)),
    ("rows", 2, one_sheet(ROWS)),
    ("cell_elements", 5, one_sheet(ROWS)),
    ("cells", 5, one_sheet(ROWS)),
    ("merges", 2, one_sheet(ROWS, merges=["D5:E5", "D6:E6", "D7:E7"])),
    ("column_spans", 1, one_sheet(ROWS, hidden_columns=[(4, 4)], column_styles=[(6, 6, 1)])),
]


@pytest.mark.parametrize(
    ("bound", "limit", "data"), BOUND_CASES, ids=[case[0] for case in BOUND_CASES]
)
def test_a_workbook_past_a_bound_refuses_before_calamine_reads_it(
    monkeypatch, unread, bound, limit, data
):
    monkeypatch.setitem(xlsx_bounds.LIMITS, bound, limit)

    code, context = refusal(data, ELAPSED)

    assert (code, context["bound"], context["limit"]) == ("layout_bound_exceeded", bound, limit)
    assert context["found"] > limit
    assert str(limit) in safe_failure_message(code, context)


def test_a_file_past_the_byte_bound_refuses(monkeypatch, unread):
    monkeypatch.setattr(workbook_reader, "MAX_BYTES", 100)

    code, context = refusal(one_sheet(ROWS), ELAPSED)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "bytes",
        len(one_sheet(ROWS)),
    )


@pytest.mark.parametrize(
    ("member", "content", "failure"),
    [
        (
            SHEET,
            worksheet('<row r="2"><c r="FAN1000000"><c r="A2"/><v>1</v></c></row>'),
            "structure",
        ),
        (
            SHEET,
            worksheet('<row r="2"><c r="A2"><extLst><v>9</v></extLst></c></row>'),
            "structure",
        ),
        (SHEET, worksheet('<row r="2"><c r="A2"><row r="9"/></c></row>'), "structure"),
        (SHEET, worksheet('<c r="A2"><v>0</v></c>'), "structure"),
        (SHEET, worksheet("", '<row r="3"><c r="A3"><v>0</v></c></row>'), "structure"),
        (SHEET, worksheet("", "<sheetData/>"), "structure"),
        (SHEET, worksheet('<row r="2"><c><v>0</v></c></row>'), "reference"),
        (SHEET, worksheet('<row r="2"><c r="a2"><v>0</v></c></row>'), "reference"),
        (SHEET, worksheet('<row r="1234567890"/>'), "attribute"),
        (SHEET, worksheet('<row r="2"><c r="A2" s="x"><v>0</v></c></row>'), "attribute"),
        (SHEET, worksheet('<row r="2"><c r="A2" t="s"><v>x</v></c></row>'), "attribute"),
        (SHEET, worksheet("", '<cols><col min="0" max="2" hidden="1"/></cols>'), "reference"),
        (STRINGS, f'<sst xmlns="{MAIN}"><si><si><t>a</t></si></si></sst>'.encode(), "structure"),
    ],
    ids=[
        "cell-in-cell",
        "value-in-extension",
        "row-in-cell",
        "cell-in-sheet-data",
        "row-after-sheet-data",
        "second-sheet-data",
        "cell-without-reference",
        "lowercase-reference",
        "ten-digit-row",
        "style-not-a-number",
        "string-index-not-a-number",
        "column-zero",
        "string-in-string",
    ],
)
def test_a_part_calamine_could_read_otherwise_refuses_before_it_does(
    unread, member, content, failure
):
    code, context = refusal(with_part(one_sheet(ROWS), member, content), ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", failure)


@pytest.mark.parametrize("encoding", ["X-UNKNOWN-ENCODING", "UTF-7", "UTF-32", "shift_jis"])
@pytest.mark.parametrize("member", ["xl/workbook.xml", "xl/styles.xml", SHEET])
def test_a_part_in_an_encoding_expat_cannot_read_refuses_naming_the_part(unread, member, encoding):
    declared = f'encoding="{encoding}"'.encode()

    code, context = refusal(_edited(member, b'encoding="UTF-8"', declared), ELAPSED)

    assert (code, context["failure"], context["member"]) == (
        "layout_workbook_invalid",
        "xml",
        member,
    )


def test_a_part_nested_past_the_depth_bound_refuses_before_calamine_reads_it(unread):
    nested = b"<Types>" + b"<x>" * 300 + b"</x>" * 300 + b"</Types>"

    code, context = refusal(with_part(one_sheet(ROWS), "[Content_Types].xml", nested), ELAPSED)

    assert (code, context["bound"], context["member"]) == (
        "layout_bound_exceeded",
        "depth",
        "[Content_Types].xml",
    )
    assert context["found"] == xlsx_bounds.LIMITS["depth"] + 1


def test_one_far_cell_bounds_the_area_the_reader_walks_before_calamine_reads_it(unread):
    data = with_part(
        one_sheet(ROWS), SHEET, worksheet('<row r="977"><c r="FAN977"><v>1</v></c></row>')
    )

    code, context = refusal(data, ELAPSED)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "cells",
        977 * MAX_COLUMNS,
    )


def test_one_shared_string_copied_into_many_cells_refuses_before_calamine_copies_it(unread):
    long = "x" * (1 << 20)
    data = one_sheet([["Time (h)", "pH"], *[[long] for _ in range(65)]])

    code, context = refusal(data, ELAPSED)

    assert (code, context["bound"]) == ("layout_bound_exceeded", "shared_text")
    assert context["found"] == 64 * len(long) + len("Time (h)") + len("pH")


def test_a_zip64_archive_refuses_before_its_directory_is_listed(unread):
    data = one_sheet(ROWS)
    end = data.rfind(b"PK\x05\x06")

    code, context = refusal(data[:end] + b"PK\x06\x07" + bytes(16) + data[end:], ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "zip64")


def test_a_central_directory_past_its_bound_refuses_before_its_entries_are_listed(unread):
    entry = struct.pack(
        "<4s6H3L5H2L", b"PK\x01\x02", 20, 20, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0
    )
    directory = (entry + b"a") * 25_000
    end = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 5, 5, len(directory), 0, 0)

    code, context = refusal(directory + end, ELAPSED)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "directory_bytes",
        len(directory),
    )


def test_an_end_record_a_zip_reader_finds_past_the_bound_search_refuses_the_file(monkeypatch):
    data = one_sheet(ROWS) + bytes(1 << 16)
    monkeypatch.setattr(zipfile, "ZIP_MAX_COMMENT", 1 << 16)

    code, context = refusal(data, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "zip")


def test_a_format_code_of_open_brackets_is_read_in_linear_time():
    styles = (
        f'<styleSheet xmlns="{MAIN}"><numFmts><numFmt numFmtId="164" formatCode="{"[" * 400_000}"/>'
        '</numFmts><cellXfs><xf numFmtId="164"/></cellXfs></styleSheet>'
    )
    data = with_part(one_sheet(ROWS), "xl/styles.xml", styles.encode())

    started = perf_counter()
    read_ok(data, ELAPSED)

    assert perf_counter() - started < 5


def test_a_number_format_counts_once_for_each_style_that_uses_it(monkeypatch, unread):
    monkeypatch.setitem(xlsx_bounds.LIMITS, "format_chars", 100)
    styles = (
        f'<styleSheet xmlns="{MAIN}"><numFmts><numFmt numFmtId="164" formatCode="{"0" * 60}"/>'
        '</numFmts><cellXfs><xf numFmtId="164"/><xf numFmtId="164"/></cellXfs></styleSheet>'
    )

    code, context = refusal(with_part(one_sheet(ROWS), "xl/styles.xml", styles.encode()), ELAPSED)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "format_chars",
        120,
    )


def test_a_hidden_span_past_the_last_column_counts_only_the_profile_columns():
    result = read_ok(one_sheet(ROWS, hidden_columns=[(2, 999_999_999)]), ELAPSED)

    assert result["metadata"]["accounting"]["hidden_columns"] == 1


def test_overlapping_merges_cannot_make_the_header_search_fill_more_cells_than_the_bound():
    far = f"{xlsx_sheet.column_letters(MAX_COLUMNS - 1)}1"
    data = one_sheet([["Time (h)", "pH"], [0, 7.0]], merges=[f"A1:{far}"] * 1_000)
    data = with_part(
        data,
        SHEET,
        part(data, SHEET).replace(b"</row>", f'<c r="{far}"><v>1</v></c></row>'.encode(), 1),
    )
    layout = sheet_profile(["Time (h)", "pH"], [HOURS, value()], header_rows=2)

    code, context = refusal(data, layout)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "merged_cells",
        1_000 * (MAX_COLUMNS - 1),
    )


OTHER_NAMESPACE = (
    f'<worksheet xmlns="{MAIN}" xmlns:o="urn:other"><sheetData>{HEADER}<o:row r="2">'
    '<o:c r="A2"><o:v>0</o:v></o:c>{cell}</o:row></sheetData></worksheet>'
)


@pytest.mark.parametrize(
    ("cell", "code"),
    [
        ('<o:c r="B2"><o:f>A2*2</o:f></o:c>', "layout_formula_uncached"),
        ('<o:c r="B2" t="e"><o:v>#N/A</o:v></o:c>', "layout_cell_error"),
    ],
)
def test_a_cell_in_another_namespace_is_checked_as_calamine_reads_it(cell, code):
    data = with_part(one_sheet([[]]), SHEET, OTHER_NAMESPACE.format(cell=cell).encode())

    refused, context = refusal(data, ELAPSED)

    assert (refused, context["cell"]) == (code, "'Vessel 1'!B2")


class _Unbuilt:
    def __init__(self, *_):
        raise AssertionError("the reader took rows from a range past the cell bound")


def test_the_range_calamine_reads_is_bounded_whatever_the_scan_counted(monkeypatch):
    monkeypatch.setitem(xlsx_bounds.LIMITS, "cells", 3)
    monkeypatch.setattr(xlsx_sheet.SheetScan, "_close_cell", lambda scan, cell: None)
    monkeypatch.setattr(workbook_reader, "SheetTable", _Unbuilt)

    code, context = refusal(one_sheet([["Time (h)", "pH"], [0, 7.0]]), ELAPSED)

    assert (code, context["bound"], context["found"]) == ("layout_bound_exceeded", "cells", 4)


def test_a_profile_wider_than_the_sheet_bounds_the_rows_the_reader_walks(monkeypatch):
    monkeypatch.setitem(xlsx_bounds.LIMITS, "cells", 7)
    unread = {"role": "unread", "reason": "other"}
    layout = sheet_profile(["Time (h)", "pH", ""], [HOURS, value(), unread])

    code, context = refusal(one_sheet(ROWS), layout)

    assert (code, context["bound"], context["found"]) == ("layout_bound_exceeded", "cells", 9)


def test_a_cell_past_the_column_bound_refuses(unread):
    data = workbook({"Vessel 1": Sheet([["x"]], left=MAX_COLUMNS)})

    code, context = refusal(data, ELAPSED)

    assert (code, context["bound"], context["found"]) == (
        "layout_bound_exceeded",
        "columns",
        MAX_COLUMNS + 1,
    )


def _under_every_bound() -> bytes:
    under = {bound: limit - 1 for bound, limit in xlsx_bounds.LIMITS.items()}
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    far, last = under["cells"] // MAX_COLUMNS, xlsx_sheet.column_letters(MAX_COLUMNS - 1)
    long = "x" * 16_384
    copies = under["shared_text"] // len(long)
    shared = "".join(
        f'<c r="{xlsx_sheet.column_letters(c)}3" t="s"><v>0</v></c>' for c in range(copies)
    )
    spans = f'<col min="1" max="{MAX_COLUMNS}" hidden="1" style="1"/>' * under["column_spans"]
    merges = "".join(f'<mergeCell ref="A{r}:{last}{r}"/>' for r in range(1, far))
    merges += '<mergeCell ref="A1:A1"/>' * (under["merges"] - far + 1)
    nesting = under["depth"] - 2
    sheet = (
        f'<worksheet xmlns="{MAIN}"><cols>{spans}</cols><sheetData>{HEADER}<row r="2">'
        + '<c r="A2"/>' * (under["cell_elements"] - copies - 3)
        + f'</row><row r="3">{shared}</row><row r="{far}"><c r="{last}{far}"><v>1</v></c></row>'
        + "<row/>" * (under["rows"] - 4)
        + f"</sheetData><mergeCells>{merges}</mergeCells><extLst>"
        + "<x>" * nesting
        + "</x>" * nesting
        + "</extLst></worksheet>"
    )
    strings = f'<sst xmlns="{MAIN}"><si><t>{long}</t></si>' + "<si><t>x</t></si>" * (
        under["shared_strings"] - 1
    )
    sheets = '<sheet name="Vessel 1" sheetId="1" r:id="rId1"/>' + "".join(
        f'<sheet name="S{i}" sheetId="{i}" r:id="rId{i}"/>' for i in range(2, under["sheets"] + 1)
    )
    names = "".join(
        f"<definedName name=\"n{i}\">'Vessel 1'!$A$1</definedName>"
        for i in range(under["defined_names"])
    )
    targets = [(f"{rel}/worksheet", "worksheets/sheet1.xml")] * under["sheets"]
    targets += [(f"{rel}/styles", "styles.xml"), (f"{rel}/sharedStrings", "sharedStrings.xml")]
    targets += [("urn:none", "none.xml")] * (under["relationships"] - len(targets))
    relations = "".join(
        f'<Relationship Id="rId{i}" Type="{kind}" Target="{target}"/>'
        for i, (kind, target) in enumerate(targets, start=1)
    )
    brackets = under["format_chars"] - 4 * (under["styles"] - 1) - 2
    formats = f'<numFmt numFmtId="164" formatCode="0%{"[" * brackets}"/>'
    formats += "".join(
        f'<numFmt numFmtId="{n}" formatCode="0.00"/>'
        for n in range(165, 164 + under["number_formats"])
    )
    base = one_sheet([[]])
    parts = {name: part(base, name) for name in ("[Content_Types].xml", "_rels/.rels")} | {
        "xl/workbook.xml": (
            f'<workbook xmlns="{MAIN}" xmlns:r="{rel}"><sheets>{sheets}</sheets>'
            f"<definedNames>{names}</definedNames></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{relations}</Relationships>"
        ),
        "xl/styles.xml": (
            f'<styleSheet xmlns="{MAIN}"><numFmts>{formats}</numFmts><cellXfs>'
            + '<xf numFmtId="165"/><xf numFmtId="164"/>'
            + '<xf numFmtId="165"/>' * (under["styles"] - 2)
            + "</cellXfs></styleSheet>"
        ),
        STRINGS: strings + "</sst>",
        SHEET: sheet,
    }
    room = (under["directory_bytes"] - sum(46 + len(name) for name in parts)) // (
        under["members"] - len(parts)
    )
    for i in range(under["members"] - len(parts)):
        parts[f"xl/media/{i:04}/".ljust(room - 46, "x")] = b""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.performance
def test_a_workbook_just_under_every_bound_at_once_refuses_within_a_fixed_time():
    data = _under_every_bound()
    layout = sheet_profile(["Absent", "pH"], [HOURS, value()], header_rows=2)

    started = perf_counter()
    code, context = refusal(data, layout)
    spent = perf_counter() - started

    assert (code, context["rows_searched"]) == (
        "layout_header_not_found",
        (xlsx_bounds.LIMITS["cells"] - 1) // MAX_COLUMNS,
    )
    assert spent < 60
