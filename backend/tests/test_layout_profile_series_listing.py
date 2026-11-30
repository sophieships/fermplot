"""The series a file holds under a profile that selects none, as a split reads them (#2049)."""

import json

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.series_listing import list_series
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, TAG, document, labelled, value
from tests.workbook_fixtures import Cell, one_sheet, sheet_profile

LONG = ["Time (h)", "Well", "Channel", "Value"]
LONG_COLUMNS = [HOURS, SERIES_KEY, TAG, value()]
PLATE = (
    b"Time (h),Well,Channel,Value\n"
    b"0,B03,OD,0.1\n0,A01,OD,0.2\n\n1,B03,OD,0.3\n1,A01,OD,x\n1,C12,OD,0.5\n"
)


def _profile(find, columns, **fields):
    return parse_profile(json.dumps(document(find, columns, **fields)))


def test_a_series_key_lists_each_value_in_file_order_with_its_rows_and_reads_no_value():
    layout = _profile(LONG, LONG_COLUMNS, shape="long", units="none")

    assert list_series(PLATE, layout) == [("B03", 2), ("A01", 2), ("C12", 1)]


def test_a_row_with_no_series_key_refuses_the_listing_at_its_cell_as_ingestion_would():
    layout = _profile(LONG, LONG_COLUMNS, shape="long", units="none")
    data = b"Time (h),Well,Channel,Value\n0,B03,OD,0.1\n1,,OD,0.2\n"

    with pytest.raises(LayoutRefusal) as caught:
        list_series(data, layout)
    selected = _profile(LONG, LONG_COLUMNS, shape="long", units="none", series="B03")
    read = execute(data, selected, timezone=None)

    assert caught.value.code == read["error_code"] == "layout_series_key_missing"
    assert caught.value.context == read["error_context"]
    assert (caught.value.context["row"], caught.value.context["column"]) == (3, "Well")


def test_labels_list_every_declared_series_with_the_rows_their_columns_fill():
    find = ["Time (h)", "pH R1", "DO R1", "pH R2", "pH R3"]
    columns = [HOURS, labelled("R1"), labelled("R1"), labelled("R2"), labelled("R3")]
    layout = _profile(find, columns, units="none", missing=("-",))
    data = b"Time (h),pH R1,DO R1,pH R2,pH R3\n0,7,-,6.8,\n1,,50,6.9,\n2,-,-,7.0,-\n"

    assert list_series(data, layout) == [("R1", 2), ("R2", 3), ("R3", 0)]


def test_a_workbook_cell_is_checked_only_in_the_columns_of_a_series_the_listing_reads():
    rows = [
        ["Time (h)", "pH R1", "pH R2"],
        [0, 7.0, Cell("#DIV/0!", formula="1/0", error=True)],
        [1, 7.1, 6.9],
    ]
    layout = sheet_profile(rows[0], [HOURS, labelled("R1"), labelled("R2")], units="none")
    data = one_sheet(rows)

    unread = list_series(data, layout)
    one = list_series(data, layout, {"R1"})
    with pytest.raises(LayoutRefusal) as caught:
        list_series(data, layout, {"R1", "R2"})

    assert unread == one == [("R1", 2), ("R2", 2)]
    assert (caught.value.code, caught.value.context["cell"]) == (
        "layout_cell_error",
        "'Vessel 1'!C2",
    )


def test_a_workbook_cell_is_checked_only_in_the_rows_of_a_series_the_listing_reads():
    error = Cell("#DIV/0!", formula="1/0", error=True)
    rows = [LONG, [0, "A", "OD", 0.1], [0, "B", "OD", error], [1, "A", "OD", 0.3]]
    layout = sheet_profile(LONG, LONG_COLUMNS, shape="long", units="none")
    data = one_sheet(rows)

    unread = list_series(data, layout)
    one = list_series(data, layout, {"A"})
    with pytest.raises(LayoutRefusal) as caught:
        list_series(data, layout, {"A", "B"})

    assert unread == one == [("A", 2), ("B", 1)]
    assert (caught.value.code, caught.value.context["cell"]) == (
        "layout_cell_error",
        "'Vessel 1'!D3",
    )


def test_labels_without_a_selection_refuse_execution_as_several_series():
    find = ["Time (h)", "pH R1", "pH R2"]
    layout = _profile(find, [HOURS, labelled("R1"), labelled("R2")], units="none")

    result = execute(b"Time (h),pH R1,pH R2\n0,7,6.8\n", layout, timezone=None)
    one = _profile(["Time (h)", "pH R1"], [HOURS, labelled("R1")], units="none")

    assert (result["error_code"], result["error_context"]["column"]) == (
        "layout_several_series",
        "pH R2",
    )
    assert execute(b"Time (h),pH R1\n0,7\n", one, timezone=None)["success"]
