"""Tables stacked in one file, each from a marker line to an empty line or the next marker."""

import json

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import (
    canonical_json,
    parse_profile,
    profile_digest,
    require_splittable,
    select_series,
)
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.series_listing import list_series
from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import DAYS, document

UNREAD = ["[End]", "[Events]", "[Info]", "[Profiles]", "[TrackData]"]
COLUMNS = [
    {"role": "unread", "reason": "text"},
    {"role": "time", "time": DAYS},
    {"role": "unread", "reason": "other"},
    {"role": "value", "time_column": 1},
    {"role": "value", "time_column": 1},
    {"role": "unread", "reason": "other"},
]


PROFILES = [
    '"[Profiles]"',
    '"Identifier";"Unit";"Kind";"Source"',
    '"Stirrer";"rpm";"Calculated";"Runtime";',
    '"";"";"";"";"";"";',
    '"Airflow";"sL/h";"Calculated";"Runtime";',
    '"";"";"";"";"";"";',
]


def _header(unit: int) -> list[str]:
    return [
        "Timestamp",
        "Duration",
        f"Unit {unit}.Inoculation Time []",
        f"Unit {unit}.V{unit}.PV [mL]",
        f"Unit {unit}.pH{unit}.PV [pH]",
        "",
    ]


def _quoted(cells: list[str]) -> str:
    return ";".join(f'"{cell}"' for cell in cells)


def _vessel(unit: int, ph: tuple[str, str] = ("7.01", "7.11")) -> list[str]:
    return [
        f'"[TrackData{unit}]"',
        _quoted(_header(unit)),
        f'2024-03-11 09:02:00; 1.38888888888889E-03;1899-12-30 00:00:00; 0;{ph[0]};""',
        f'2024-03-11 10:02:00; .0430555555555556;""; 1.5;{ph[1]};""',
    ]


def _file(*blocks: list[str]) -> bytes:
    lines = ['"[Info]"', '"Version";"5.3"', "", '"[TrackData]"', ""]
    for block in blocks:
        lines += [*block, ""]
    lines += [*PROFILES, "", '"[Profiles]"', '"Feed";"2"', ""]
    lines += ['"[Events]"', '"[End]"', "56615815", ""]
    return "\n".join(lines).encode()


DASWARE = _file(_vessel(1), _vessel(2))


def _blocks(read=None, unread=UNREAD) -> dict:
    if read is None:
        read = [
            {"marker": "[TrackData1]", "series": "1"},
            {"marker": "[TrackData2]", "series": "2", "header": _header(2)},
        ]
    return {"read": read, "unread": unread}


def _document(select: str | None = None, **blocks) -> dict:
    return document(
        _header(1),
        COLUMNS,
        delimiter="semicolon",
        series=select,
        blocks=_blocks(**blocks),
    )


def _profile(select: str | None = None, **blocks):
    return parse_profile(json.dumps(_document(select, **blocks)))


def _readings(result) -> list[tuple[int, str, str, float, float]]:
    assert result["success"], result.get("error")
    return [
        (
            r["row_index"],
            r["column_name"],
            r["unit_raw"],
            round(r["time_hours"], 6),
            r["value_numeric"],
        )
        for r in result["raw_records"]
    ]


def _refusal(data: bytes, layout) -> tuple[str, dict]:
    result = execute(data, layout, timezone=None)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


def test_each_read_block_is_read_as_its_series_under_its_own_header():
    first = execute(DASWARE, _profile("1"), timezone=None)
    second = execute(DASWARE, _profile("2"), timezone=None)

    assert _readings(first) == [
        (7, "Unit 1.V1.PV [mL]", "mL", 0.033333, 0.0),
        (7, "Unit 1.pH1.PV [pH]", "pH", 0.033333, 7.01),
        (8, "Unit 1.V1.PV [mL]", "mL", 1.033333, 1.5),
        (8, "Unit 1.pH1.PV [pH]", "pH", 1.033333, 7.11),
    ]
    assert [row[0] for row in _readings(second)] == [12, 12, 13, 13]
    assert {row[1] for row in _readings(second)} == {"Unit 2.V2.PV [mL]", "Unit 2.pH2.PV [pH]"}
    assert second["metadata"]["original_columns"] == _header(2)
    assert second["metadata"]["layout_signature"]["header"] == _header(2)


def test_reading_a_value_against_the_inoculation_clock_beside_duration_refuses_the_profile():
    clock = {"kind": "elapsed_date", "epoch": "1899-12-30", "format": "iso8601"}
    ph = {**COLUMNS[4], "time_column": 2}
    body = _document("1")
    body["columns"] = [*COLUMNS[:2], {"role": "time", "time": clock}, COLUMNS[3], ph, COLUMNS[5]]

    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(body))

    assert caught.value.context["problems"][0]["message"] == (
        "Value error, time column 1 'Duration' holds elapsed time and time column 2 "
        "'Unit 1.Inoculation Time []' holds elapsed time from 1899-12-30, which share no zero"
    )


def test_every_line_outside_the_read_block_is_accounted_for():
    result = execute(DASWARE, _profile("2"), timezone=None)
    accounting = result["metadata"]["accounting"]

    sampled = {line["row"]: (line["scope"], line["marker"]) for line in accounting["block_sample"]}
    assert [sampled[row] for row in (2, 3, 8, 13)] == [
        ("unread", "[Info]"),
        ("outside", None),
        ("other", "[TrackData1]"),
        ("selected", "[TrackData2]"),
    ]
    assert accounting["preamble_rows"] == 1
    assert accounting["header_row"] == 12
    assert accounting["rows_read"] == 2
    assert accounting["blank_rows"] == 0
    assert accounting["rows_outside_block"] == result["metadata"]["total_rows"] - 4


def test_a_profile_that_reads_one_block_reads_it_without_select():
    layout = _profile(
        read=[{"marker": "[TrackData1]", "series": "1"}], unread=[*UNREAD, "[TrackData2]"]
    )

    assert len(_readings(execute(DASWARE, layout, timezone=None))) == 4


def test_several_read_blocks_without_select_refuse_at_the_second_marker():
    code, context = _refusal(DASWARE, _profile())

    assert code == "layout_several_series"
    assert context == {
        "row": 11,
        "row_index": 10,
        "value": "2",
        "first_row": 6,
        "first_value": "1",
    }
    assert safe_failure_message(code, context) == (
        "Row 11 starts the block of series '2' after series '1' from row 6, "
        "and the layout profile selects none."
    )


def test_the_series_listing_counts_each_read_blocks_rows_that_hold_a_cell_in_file_order():
    longer = _vessel(2) + ['"";"";"";"";"";""', '2024-03-11 11:02:00; .085;"";3;7.2;""']
    data = _file(_vessel(1), longer)
    layout = _profile()

    require_splittable(layout)
    assert list_series(data, layout) == [("1", 2), ("2", 3)]
    assert len(_readings(execute(data, select_series(layout, "2"), timezone=None))) == 6


def test_a_bad_cell_in_one_block_is_omitted_only_from_its_series():
    data = _file(_vessel(1), _vessel(2, ph=("7.02", "n.a.")))

    assert len(_readings(execute(data, _profile("1"), timezone=None))) == 4
    result = execute(data, _profile("2"), timezone=None)
    (group,) = result["metadata"]["accounting"]["omissions"]
    (item,) = group["items"]
    assert (item["row"], item["channel"], item["text"]) == (14, "Unit 2.pH2.PV [pH]", "n.a.")


def test_a_line_of_blank_cells_stays_in_its_block():
    vessel = [*_vessel(1)[:3], '"";"";"";"";"";""', _vessel(1)[3]]
    events = ['"[Events]"', '"No";"Timestamp"', '"";""', "1;2024-03-11 09:01:10"]
    result = execute(_file(vessel, _vessel(2), events), _profile("1"), timezone=None)

    assert len(_readings(result)) == 4
    assert result["metadata"]["accounting"]["blank_rows"] == 1


def test_a_block_ends_at_the_next_marker_line_without_an_empty_line():
    data = _file([*_vessel(1), '"[Events]"'], _vessel(2))

    assert len(_readings(execute(data, _profile("1"), timezone=None))) == 4


@pytest.mark.parametrize(
    ("data", "row", "value"),
    [
        (b'"Version";"5.3"\n"[Info]"\n', 1, "Version"),
        (_file(_vessel(1), _vessel(2), ['"[Calibration]"', '"pH";"7"']), 16, "[Calibration]"),
        (_file(_vessel(1), _vessel(2), ['"MTP_Type";"96"', '"MTP_Wells_X";"12"']), 16, "MTP_Type"),
    ],
    ids=["before_the_first_marker", "undeclared_marker", "unmarked_block"],
)
def test_a_line_outside_every_declared_block_refuses_naming_its_row(data, row, value):
    code, context = _refusal(data, _profile("1"))

    assert (code, context) == (
        "layout_block_undeclared",
        {"row": row, "row_index": row - 1, "value": value},
    )
    assert str(row) in safe_failure_message(code, context)


def test_a_declared_block_the_file_lacks_refuses_naming_its_marker():
    code, context = _refusal(_file(_vessel(1)), _profile("1"))

    assert (code, context) == ("layout_block_absent", {"marker": "[TrackData2]"})
    assert safe_failure_message(code, context) == (
        "No line of the file marks the block '[TrackData2]'."
    )


def test_a_read_block_marked_twice_refuses_while_an_unread_one_may_repeat():
    code, context = _refusal(_file(_vessel(1), _vessel(2), _vessel(1)), _profile("2"))

    assert code == "layout_block_repeated"
    assert context == {"marker": "[TrackData1]", "rows": [6, 16], "row_count": 2}


def test_every_read_block_holds_its_header_whichever_series_is_read():
    renamed = [_vessel(2)[0], _quoted(_header(3)), *_vessel(2)[2:]]
    data = _file(_vessel(1), renamed)

    code, context = _refusal(data, _profile("1"))

    assert (code, context["marker"]) == ("layout_header_not_found", "[TrackData2]")
    assert safe_failure_message(code, context) == (
        "No row of the block '[TrackData2]' matches the layout profile's header."
    )


@pytest.mark.parametrize(
    ("changed", "problem"),
    [
        ({"read": [{"marker": "[TrackData1]", "series": "9"}]}, "is not part of the marker"),
        ({"read": [{"marker": " [TrackData1]"}]}, "surrounding whitespace"),
        ({"unread": ["[Info]", "[Info] "]}, "surrounding whitespace"),
        ({"unread": ["[TrackData1]"]}, "declared more than once"),
        (
            {"read": [{"marker": "[A1]", "series": "1"}, {"marker": "[B1]", "series": "1"}]},
            "more than once",
        ),
        ({"read": []}, "at least 1 item"),
        (
            {"read": [{"marker": "[TrackData1]", "header": ["Timestamp"]}]},
            "read block '[TrackData1]': columns gives 6 roles for 1 header cells",
        ),
        (
            {"read": [{"marker": "[TrackData1]", "header": ["T", "D", "I", "", "pH", ""]}]},
            "read block '[TrackData1]': blank header cells [3] are not unread",
        ),
        (
            {"read": [{"marker": "[TrackData1]", "header": ["T", "D", "I", "pH", "pH", ""]}]},
            "read block '[TrackData1]': value columns of one series repeat the header text ['pH']",
        ),
    ],
)
def test_blocks_that_do_not_hold_together_refuse_the_profile(changed, problem):
    body = _document()
    body["blocks"] = {**body["blocks"], **changed}

    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(body))

    assert caught.value.code == "layout_profile_invalid"
    assert problem in str(caught.value.context)


@pytest.mark.parametrize(
    ("changed", "problem"),
    [
        ({"container": {"kind": "workbook", "sheet": "S", "header_rows": 1}}, "delimited"),
        ({"series": {"select": "3"}}, "which no block names"),
        ({"unread_rows": {"column": 0, "texts": ["Feed"]}}, "no unread_rows"),
        ({"columns": [{"role": "series_key"}, *COLUMNS[1:]]}, "series_key"),
        ({"columns": [*COLUMNS[:3], {**COLUMNS[3], "series": "1"}, *COLUMNS[4:]]}, "label"),
    ],
)
def test_a_profile_whose_fields_the_blocks_do_not_fit_is_refused(changed, problem):
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps({**_document(), **changed}))

    assert problem in str(caught.value.context)


def test_the_canonical_form_stores_blocks_in_marker_order():
    forward = _profile()
    body = _document()
    body["blocks"] = {"read": body["blocks"]["read"][::-1], "unread": UNREAD[::-1]}
    backward = parse_profile(json.dumps(body))

    assert canonical_json(forward) == canonical_json(backward)
    assert parse_profile(canonical_json(forward)) == forward


def test_a_profile_without_blocks_keeps_its_canonical_form_and_digest():
    body = _document()
    del body["blocks"]
    plain = parse_profile(json.dumps(body))

    assert "blocks" not in json.loads(canonical_json(plain))
    assert profile_digest(plain) != profile_digest(_profile())
