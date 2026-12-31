"""A workbook read for one value of its series key: the rows of other series are not read."""

import pytest

from tests.layout_profile_fixtures import HOURS, SERIES_KEY, TAG, value
from tests.workbook_fixtures import PERCENT, Cell, one_sheet, read_ok, refusal, sheet_profile

FIND = ["Time (h)", "Well", "Channel", "OD 600"]
ERROR = Cell("#DIV/0!", formula="1/0", error=True)
PLATE = [
    FIND,
    [0, "A", "OD", 0.1],
    [0, "B", "OD", ERROR],
    [1, "A", "OD", 0.3],
    [1, "B", Cell(None, formula="C4"), 0.4],
    [Cell(0.5, PERCENT), "B", "OD", 0.5],
]


def _layout(series=None, **fields):
    columns = [HOURS, SERIES_KEY, TAG, value()]
    return sheet_profile(FIND, columns, shape="long", units="none", series=series, **fields)


def test_a_cell_in_a_row_of_another_series_is_never_read():
    data = one_sheet(PLATE)

    first = read_ok(data, _layout("A"))
    absent = read_ok(data, _layout("C"))
    code, context = refusal(data, _layout("B"))

    assert [(r["row_index"], r["value_numeric"]) for r in first["raw_records"]] == [
        (1, 0.1),
        (3, 0.3),
    ]
    assert {k: first["metadata"]["accounting"][k] for k in ("rows_read", "rows_excluded")} == {
        "rows_read": 2,
        "rows_excluded": 3,
    }
    assert absent["raw_records"] == []
    assert absent["metadata"]["accounting"]["rows_excluded"] == 5
    assert (code, context["cell"]) == ("layout_formula_uncached", "'Vessel 1'!C5")


@pytest.mark.parametrize(
    ("key", "code"), [(None, "layout_series_key_missing"), (ERROR, "layout_cell_error")]
)
def test_a_row_whose_key_is_blank_or_an_error_refuses_at_its_key_cell(key, code):
    data = one_sheet([*PLATE[:2], [None, key, None, ERROR], *PLATE[3:4]])

    refused, context = refusal(data, _layout("A"))

    assert (refused, context["cell"]) == (code, "'Vessel 1'!B3")


def test_a_reading_that_selects_no_series_checks_every_cell():
    code, context = refusal(one_sheet(PLATE), _layout())

    assert (code, context["cell"]) == ("layout_several_series", "'Vessel 1'!B3")


def test_an_error_unread_rows_lists_leaves_a_row_of_another_series_unread():
    find = [*FIND, "Note"]
    columns = [HOURS, SERIES_KEY, TAG, value(), {"role": "unread", "reason": "comment"}]
    marked = [1, "B", "OD", 0.2, Cell("#N/A", error=True)]
    data = one_sheet([find, PLATE[1], marked, PLATE[3]])
    rule = {"column": 4, "texts": ["#N/A"]}
    layout = sheet_profile(find, columns, shape="long", units="none", series="A", unread_rows=rule)

    result = read_ok(data, layout)

    assert [(r["row_index"], r["value_numeric"]) for r in result["raw_records"]] == [
        (1, 0.1),
        (3, 0.3),
    ]
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [3]


@pytest.mark.parametrize("series", ["A", "B"])
def test_a_key_the_profile_declares_missing_refuses_at_its_key_cell(series):
    data = one_sheet([*PLATE[:3]])

    code, context = refusal(data, _layout(series, missing=("B",)))

    assert (code, context["cell"]) == ("layout_series_key_missing", "'Vessel 1'!B3")
