"""What calamine reads from a cell: its cached value, the format Excel shows it in, its serial."""

import pytest

from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import HOURS, readings, value
from tests.workbook_fixtures import (
    DATE,
    DURATION,
    ELAPSED,
    MAIN,
    PERCENT,
    PERCENT_CUSTOM,
    PERCENT_HUNDREDTHS,
    PLAIN,
    THOUSANDS,
    Cell,
    one_sheet,
    part,
    read_ok,
    refusal,
    sheet_profile,
    with_part,
    worksheet,
)

SHEET = "xl/worksheets/sheet1.xml"
STYLES = "xl/styles.xml"
RELS = "xl/_rels/workbook.xml.rels"
ROWS = [["Time (h)", "pH"], [0, 7.0], [1, 7.1]]
FIRST = '<row r="2"><c r="A2"><v>0</v></c><c r="B2"><v>7</v></c></row>'
CHUNK = 1024 * 1024
LAST = '<row r="3"><c r="A3"><v>1</v></c><c r="B3"><v>7.1</v></c></row>'


def _cells(*rows: str, after: str = "") -> bytes:
    return with_part(one_sheet(ROWS), SHEET, worksheet("".join(rows), after))


def _styles(numbers: str, xfs: str) -> bytes:
    return (
        f'<styleSheet xmlns="{MAIN}"><numFmts>{numbers}</numFmts>'
        f"<cellXfs>{xfs}</cellXfs></styleSheet>"
    ).encode()


@pytest.mark.parametrize(
    "cell",
    [
        '<c r="B2"><f>1+6</f><v/></c>',
        '<c r="B2"><f>1+6</f><v> </v></c>',
        '<c r="B2"><v>7</v><f>1+6</f></c>',
        '<c r="B2" t="inlineStr"><f>1+6</f><v>7</v></c>',
    ],
    ids=["empty", "blank", "formula-last", "inline-string-value"],
)
def test_a_formula_whose_last_value_holds_no_result_refuses_as_uncached(cell):
    data = _cells(f'<row r="2"><c r="A2"><v>0</v></c>{cell}</row>', LAST)

    code, context = refusal(data, ELAPSED)

    assert (code, context["cell"]) == ("layout_formula_uncached", "'Vessel 1'!B2")


def test_a_formula_with_an_empty_cache_beside_the_table_refuses():
    data = _cells(FIRST, '<row r="3"><c r="D3"><f>1+6</f><v/></c></row>')

    code, context = refusal(data, ELAPSED)

    assert (code, context["cell"]) == ("layout_cell_outside_table", "'Vessel 1'!D3")


def test_a_formula_whose_cached_result_is_empty_text_is_a_blank_cell():
    data = _cells(
        '<row r="2"><c r="A2"><v>0</v></c><c r="B2" t="str"><f>""</f><v/></c></row>', LAST
    )

    assert readings(read_ok(data, ELAPSED)) == [(2, "pH", None, 1.0, None, 7.1)]


@pytest.mark.parametrize(
    "cell",
    [
        '<c r="B2"><v>7&#46;5</v></c>',
        '<c r="B2"><v>&#55;</v></c>',
        '<c r="B2" t="s"><v>1&#48;</v></c>',
        '<c r="B2"><f>1+6</f><v>&#55;</v></c>',
        '<c r="B2"><v><!--x-->7</v></c>',
        '<c r="B2"><v><![CDATA[7]]></v></c>',
        '<c r="B2"><v><?x y?>7</v></c>',
        '<c r="B2"><v><x/>7</v></c>',
    ],
    ids=["reference", "leading", "string-index", "cache", "comment", "cdata", "pi", "element"],
)
def test_a_value_calamine_reads_from_a_shorter_run_of_text_refuses(cell):
    data = _cells(f'<row r="2"><c r="A2"><v>0</v></c>{cell}</row>', LAST)

    code, context = refusal(data, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "structure")


def test_a_value_split_across_read_chunks_or_a_text_value_with_a_reference_reads():
    rows = (
        '<row r="2"><c r="A2"><v>0</v></c><c r="B2"><v>7.123456</v></c></row>'
        '<row r="3"><c r="A3"><v>1</v></c><c r="B3" t="str"><f>"7"&amp;".1"</f><v>7&#46;1</v></c>'
        "</row>"
    )
    at = worksheet("<!---->" + rows).index(b"7.123456")
    padded = worksheet(f"<!--{'x' * (CHUNK - 4 - at)}-->" + rows)

    result = read_ok(with_part(one_sheet(ROWS), SHEET, padded), ELAPSED)

    assert padded.index(b"7.123456") == CHUNK - 4
    assert [record[-1] for record in readings(result)] == [7.123456, 7.1]


@pytest.mark.parametrize("style", [PERCENT, PERCENT_HUNDREDTHS, PERCENT_CUSTOM])
@pytest.mark.parametrize("source", ["row", "column"])
def test_a_percent_format_a_cell_takes_from_its_row_or_column_reads_percent_points(style, source):
    header = ["Time (h)", "DO"]
    rows = [header, [Cell(0, PLAIN), 0.45]]
    data = (
        one_sheet(rows, row_styles=[(2, style)])
        if source == "row"
        else one_sheet(rows, column_styles=[(2, 2, style)])
    )
    (record,) = read_ok(data, sheet_profile(header, [HOURS, value()]))["raw_records"]
    assert (record["value_raw"], record["value_numeric"], record["unit_raw"]) == ("0.45", 45, "%")


def test_an_inherited_thousands_scale_still_refuses():
    data = one_sheet(ROWS, column_styles=[(2, 2, THOUSANDS)])
    code, context = refusal(data, ELAPSED)
    assert (code, context["cell"]) == ("layout_display_scaled", "'Vessel 1'!B2")


def test_a_cell_s_own_style_wins_over_its_row_s_and_a_row_without_custom_format_has_none():
    rows = [["Time (h)", "pH"], [Cell(0, PLAIN), Cell(0.45, PLAIN)]]
    unflagged = _cells(
        f'<row r="2" s="{PERCENT}"><c r="A2"><v>0</v></c><c r="B2"><v>0.45</v></c></row>'
    )

    for data in (one_sheet(rows, row_styles=[(2, PERCENT)]), unflagged):
        assert readings(read_ok(data, ELAPSED)) == [(1, "pH", None, 0.0, None, 0.45)]


def test_a_duration_format_a_cell_takes_from_its_column_refuses():
    data = one_sheet([["Time (h)", "pH"], [1.5, 7.0]], column_styles=[(1, 1, DURATION)])

    code, context = refusal(data, ELAPSED)

    assert (code, context["cell"], context["format"]) == (
        "layout_display_scaled",
        "'Vessel 1'!A2",
        "[h]:mm:ss",
    )
    assert "row or column" in safe_failure_message(code, context)


def test_a_styles_part_moved_by_its_relationship_still_formats_its_cells():
    data = one_sheet([["Time (h)", "pH"], [0, Cell(0.45, PERCENT)]])
    rels = part(data, RELS).replace(b'Target="styles.xml"', b'Target="theme/moved.xml"')
    plain = _styles("", '<xf numFmtId="0"/>' * 11)
    moved = with_part(with_part(data, "xl/theme/moved.xml", part(data, STYLES)), RELS, rels)

    result = read_ok(with_part(moved, STYLES, plain), ELAPSED)
    assert readings(result) == [(1, "pH", "%", 0.0, None, 45)]


def test_a_part_the_workbook_reads_twice_refuses():
    data = one_sheet(ROWS)
    rels = part(data, RELS).replace(b'Target="worksheets/sheet1.xml"', b'Target="styles.xml"')

    code, context = refusal(with_part(data, RELS, rels), ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "member_duplicate")


SERIALS = [
    (DURATION, "1000000000", "duration", "[h]:mm:ss"),
    (DURATION, "NaN", "duration", "[h]:mm:ss"),
    (DURATION, "-1e300", "duration", "[h]:mm:ss"),
    (DATE, "NaN", "date", "yyyy-mm-dd"),
    (DATE, "-1", "date", "yyyy-mm-dd"),
    (DATE, "-1e300", "date", "yyyy-mm-dd"),
    (DATE, "2957004", "date", "yyyy-mm-dd"),
    (DATE, "inf", "date", "yyyy-mm-dd"),
    (DATE, "1e+", "date", "yyyy-mm-dd"),
]


@pytest.mark.parametrize(("style", "text", "kind", "code"), SERIALS)
@pytest.mark.parametrize("column", ["A", "D"])
def test_a_serial_its_date_or_duration_format_cannot_show_refuses_at_its_cell(
    style, text, kind, code, column
):
    data = _cells(FIRST, f'<row r="3"><c r="{column}3" s="{style}"><v>{text}</v></c></row>')

    refused, context = refusal(data, ELAPSED)

    assert (refused, context["cell"]) == ("non_finite_value", f"'Vessel 1'!{column}3")
    assert safe_failure_message(refused, context) == (
        f"Cell 'Vessel 1'!{column}3: '{text}' cannot be shown in the {kind} format '{code}'."
    )


def test_a_plain_number_that_is_not_finite_refuses_at_its_cell():
    data = _cells(FIRST, '<row r="3"><c r="A3"><v>1</v></c><c r="B3"><v>NaN</v></c></row>')

    code, context = refusal(data, ELAPSED)

    assert (code, context["cell"]) == ("non_finite_value", "'Vessel 1'!B3")


@pytest.mark.parametrize(
    ("numbers", "xfs", "style"),
    [
        (
            '<numFmt numFmtId="1&#52;" formatCode="0.0"/>',
            '<xf numFmtId="0"/><xf numFmtId="14"/>',
            "1",
        ),
        ("", '<xf numFmtId="14"/><xf numFmtId="0"/>', "&#49;"),
        (
            f'<numFmt numFmtId="164" formatCode="{"[" * 256}yyyy"/>',
            '<xf/><xf numFmtId="164"/>',
            "1",
        ),
        ('<cellXfs><xf numFmtId="0"/></cellXfs>', '<xf numFmtId="0"/><xf numFmtId="14"/>', "1"),
    ],
    ids=["escaped-format-id", "escaped-style-index", "wrapped-brackets", "nested-style-list"],
)
def test_a_style_calamine_reads_as_a_date_is_checked_as_one(numbers, xfs, style):
    data = _cells(FIRST, f'<row r="3"><c r="A3" s="{style}"><v>-1e300</v></c></row>')

    code, context = refusal(with_part(data, STYLES, _styles(numbers, xfs)), ELAPSED)

    assert (code, context["cell"]) == ("non_finite_value", "'Vessel 1'!A3")


def test_a_number_format_without_a_code_leaves_its_built_in_format():
    styles = _styles('<numFmt numFmtId="9"/>', '<xf numFmtId="0"/><xf numFmtId="9"/>')
    data = _cells('<row r="2"><c r="A2"><v>0</v></c><c r="B2" s="1"><v>0.45</v></c></row>')

    result = read_ok(with_part(data, STYLES, styles), ELAPSED)
    assert readings(result) == [(1, "pH", "%", 0.0, None, 45)]


def test_two_number_formats_with_one_id_refuse():
    formats = '<numFmt numFmtId="164" formatCode="0.0"/><numFmt numFmtId="164" formatCode="0%"/>'
    data = with_part(one_sheet(ROWS), STYLES, _styles(formats, '<xf numFmtId="164"/>'))

    code, context = refusal(data, ELAPSED)

    assert (code, context["failure"]) == ("layout_workbook_invalid", "structure")


def test_a_later_workbook_property_without_an_epoch_keeps_the_1904_epoch():
    data = one_sheet(ROWS, date1904=True)
    extension = (
        b'<extLst><ext uri="x"><x15:workbookPr xmlns:x15="urn:x15" chartTrackingRefBase="1"/>'
        b"</ext></extLst></workbook>"
    )
    book = part(data, "xl/workbook.xml").replace(b"</workbook>", extension)

    result = read_ok(with_part(data, "xl/workbook.xml", book), ELAPSED)

    assert result["metadata"]["accounting"]["date_epoch"] == 1904
