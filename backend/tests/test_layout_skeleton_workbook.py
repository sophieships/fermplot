"""The layout skeleton script (scripts/layout_skeleton/) on xlsx workbooks.

A skeleton keeps each cell's kind and its reported text, including status words.
A layout profile reads the skeleton as it reads the source.
"""

import contextlib
import io
import os
import re
import subprocess
import sys
import zipapp
import zipfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.xlsx_grid import read_grid
from tests.layout_profile_fixtures import HOURS, value
from tests.workbook_fixtures import (
    PERCENT,
    SKELETON_MIDNIGHTS,
    Cell,
    Sheet,
    one_sheet,
    part,
    sheet_profile,
    skeleton_date_headers,
    skeleton_profile_cases,
    skeleton_stamps,
    skeleton_value_storage,
    with_part,
    workbook,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = REPO_ROOT / "scripts/layout_skeleton"
sys.path.insert(0, str(SCRIPT_DIR))
import skeleton_cli  # noqa: E402
import skeleton_workbook  # noqa: E402
import skeleton_xlsx_archive  # noqa: E402
from skeleton_reading import SkeletonRefused  # noqa: E402
from skeleton_sheet import as_span  # noqa: E402
from skeleton_workbook import skeletonize_workbook  # noqa: E402

SEEDS = (0, 1, 2, 3, 4)
SHEET = "Vessel 1"
START = datetime.fromisoformat("2026-03-01T08:00:00.250")
UNREAD = {"role": "unread", "reason": "other"}
HEADER = ["Time (h)", "Stamp", "pH", "DO", "Air", "Sample", "Clock", "Run time", "Valve", "Sat"]
STRUCTURE = (3, 4, 5)
KEY = (1, 0)
FIND = ["Time (h)", "Stamp", "Culture / pH", "Culture / DO", "Gas / Air", *HEADER[5:]]
WORKSHEET = "xl/worksheets/sheet1.xml"


def _reading(hour: float, sample: Any = "", valve: bool = False, ph: Any = None) -> list[Any]:
    return [
        hour,
        START + timedelta(hours=hour),
        7.01 + hour / 100 if ph is None else ph,
        41.5 - hour,
        1.25,
        sample,
        time(8 + int(hour), 15),
        timedelta(hours=hour, milliseconds=125),
        valve,
        Cell(0.5 - hour / 10, PERCENT),
    ]


def _rows(sample: Any = Cell("#DIV/0!", error=True), ph: Any = None) -> list[list[Any]]:
    return [
        ["Batch report B-117"],
        ["Operator", "Alice Smith"],
        [],
        [None, None, "Culture", None, "Gas"],
        HEADER,
        ["h", None, "pH", "%", "sL/h"],
        _reading(0.0, "S-01", True),
        _reading(0.5),
        _reading(1.0, sample, ph=ph),
        [],
        _reading(1.5, valve=True),
        _reading(2.0, "S-03"),
        _reading(2.5),
        [None] * 10 + [Cell(None)],
        [],
        [Cell(None)],
    ]


def _workbook(rows: list[list[Any]] | None = None) -> bytes:
    vessel = Sheet(rows or _rows(), merges=["C4:D4"], hidden_rows=[9], hidden_columns=[(9, 9)])
    return workbook({"Notes": Sheet([["Readme"], ["Exported by hand"]]), SHEET: vessel})


def _profile(saturation: dict[str, Any] = UNREAD) -> Any:
    columns = [HOURS, UNREAD, value(), value(), value(), UNREAD, UNREAD, UNREAD, UNREAD, saturation]
    return sheet_profile(FIND, columns, header_rows=2, units="row_below_header")


def _cells(data: bytes, sheet: str = SHEET) -> tuple[Any, dict[tuple[int, int], Any]]:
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


def _kind(cell: Any) -> str:
    if isinstance(cell, tuple):
        return cell[0]
    if isinstance(cell, date):
        return "moment"
    return type(cell).__name__


def _values(cells: dict[tuple[int, int], Any]) -> set[Any]:
    found = set()
    for (row, column), cell in cells.items():
        if row in STRUCTURE or (row, column) == KEY or isinstance(cell, bool | tuple):
            continue
        if isinstance(cell, date) and not isinstance(cell, datetime):
            cell = datetime.combine(cell, time())
        found.add(cell.strip() if isinstance(cell, str) else cell)
    return found


def _shape(record: dict[str, Any]) -> tuple[Any, ...]:
    return (
        record["row_index"],
        record["column_name"],
        record["unit_raw"],
        record["value_condition"],
        record["value_numeric"] is None,
        record["ts_utc"] is None,
    )


@pytest.mark.parametrize("seed", SEEDS)
def test_a_skeleton_keeps_each_cell_kind_and_no_value(seed):
    source = _workbook()

    skeleton = skeletonize_workbook(source, sheet=SHEET, seed=seed)

    (before_parts, before), (after_parts, after) = _cells(source), _cells(skeleton.data)
    assert {position: _kind(cell) for position, cell in after.items()} == {
        position: _kind(cell) for position, cell in before.items()
    }
    assert {p: c for p, c in after.items() if p[0] in STRUCTURE} == {
        p: c for p, c in before.items() if p[0] in STRUCTURE
    }
    assert after[KEY] == before[KEY]
    assert _values(after).isdisjoint(_values(before))
    assert after_parts.facts.shown == before_parts.facts.shown
    assert after_parts.facts.extent == before_parts.facts.extent
    assert after_parts.facts.hidden_rows == before_parts.facts.hidden_rows
    assert after_parts.facts.hidden_columns == before_parts.facts.hidden_columns
    assert read_grid(skeleton.data, SHEET)[1].merges == read_grid(source, SHEET)[1].merges


@pytest.mark.parametrize(
    ("source", "profile", "counts"),
    [
        pytest.param(_workbook(), _profile(), (6, 0, 0, 4), id="grouped"),
        *(
            pytest.param(source, profile, counts, id=label)
            for label, source, profile, counts in skeleton_profile_cases()
        ),
    ],
)
def test_a_profile_reads_the_skeleton_as_it_reads_the_source(source, profile, counts):
    skeleton = skeletonize_workbook(source, sheet=SHEET, seed=3)

    before, after = (execute(data, profile, timezone="UTC") for data in (source, skeleton.data))

    assert before["success"], before.get("error")
    assert after["success"], after.get("error")
    fields = ("rows_read", "rows_excluded", "rows_unread", "blank_rows")
    assert tuple(before["metadata"]["accounting"][key] for key in fields) == counts
    assert tuple(after["metadata"]["accounting"][key] for key in fields) == counts
    assert [_shape(r) for r in after["raw_records"]] == [_shape(r) for r in before["raw_records"]]
    assert {r["value_numeric"] for r in after["raw_records"]}.isdisjoint(
        {r["value_numeric"] for r in before["raw_records"]}
    )


def test_a_profile_reads_the_skeleton_with_a_declared_missing_marker():
    header = ["Time (h)", "pH"]
    source = one_sheet([header, [0, 7.0], [1, "BAD"], [], [2, 7.2], [3, "BAD"], [4, 7.4]])
    layout = sheet_profile(header, [HOURS, value()], missing=("bad",))
    skeleton = skeletonize_workbook(source, seed=0)

    for data in (source, skeleton.data):
        result = execute(data, layout, timezone="UTC")
        assert result["success"], result.get("error")
        accounting = result["metadata"]["accounting"]
        assert (
            accounting["rows_read"],
            accounting["rows_excluded"],
            accounting["rows_unread"],
            accounting["blank_rows"],
        ) == (5, 0, 0, 1)
        assert len(result["raw_records"]) == 3

    cropped = skeletonize_workbook(source, rows=2, seed=0)
    assert _cells(cropped.data)[1][(2, 1)] == "BAD"


@pytest.mark.parametrize(
    ("source", "row"),
    [
        pytest.param(_workbook(), 4, id="grouped"),
        pytest.param(_workbook(_rows(ph=Cell("#DIV/0!", error=True))), 4, id="error-reading"),
        pytest.param(_workbook(_rows(sample=Cell(None, formula="C7*2"))), 4, id="uncached-formula"),
        pytest.param(skeleton_date_headers(), 0, id="date-shaped-names"),
    ],
)
def test_the_skeleton_keeps_the_header_at_its_source_row(source, row):
    skeleton = skeletonize_workbook(source, sheet=SHEET, seed=0)

    _, cells = _cells(skeleton.data)
    assert cells[row, 0] == "Time (h)"
    assert ("header", "Time (h)") in skeleton.report.kept


@pytest.mark.parametrize(
    ("rows", "profile"),
    [
        (_rows(), _profile(value())),
        (_rows(ph=Cell("#DIV/0!", error=True)), _profile()),
        (_rows(sample=Cell(None, formula="C7*2")), _profile()),
    ],
    ids=["scaled-number", "error-reading", "uncached-formula"],
)
def test_a_profile_refuses_the_skeleton_where_it_refuses_the_source(rows, profile):
    source = _workbook(rows)
    skeleton = skeletonize_workbook(source, sheet=SHEET, seed=0)

    before, after = (execute(data, profile, timezone="UTC") for data in (source, skeleton.data))

    assert not before["success"]
    assert after["error_code"] == before["error_code"]
    assert after["error_context"]["cell"] == before["error_context"]["cell"]


def test_rows_keeps_that_many_table_rows_and_every_blank_row():
    source = _workbook()
    skeleton = skeletonize_workbook(source, sheet=SHEET, rows=2, seed=0)

    before, after = (execute(data, _profile(), timezone="UTC") for data in (source, skeleton.data))

    counts = ("rows_excluded", "rows_unread", "blank_rows", "header_row", "units_row")
    old, new = before["metadata"]["accounting"], after["metadata"]["accounting"]
    assert new["rows_read"] == 2 < old["rows_read"]
    assert {key: new[key] for key in counts} == {key: old[key] for key in counts}
    assert [_shape(r) for r in after["raw_records"]] == [
        _shape(r) for r in before["raw_records"] if r["row_index"] < 8
    ]


@pytest.mark.parametrize("seed", SEEDS)
def test_sorted_time_columns_stay_sorted(seed):
    skeleton = skeletonize_workbook(_workbook(), sheet=SHEET, seed=seed)

    _, cells = _cells(skeleton.data)
    for column in (0, 1, 7):
        times = [cell for (row, at), cell in sorted(cells.items()) if at == column and row > 5]
        assert times == sorted(times)
        assert len(set(times)) == len(times)


def test_the_date_system_is_kept_and_a_hidden_sheet_is_written_visible():
    source = skeleton_stamps(True, hidden=True)

    skeleton = skeletonize_workbook(source, seed=0)

    (_, before), (after_parts, after) = _cells(source), _cells(skeleton.data)
    assert (after_parts.date1904, after_parts.sheet_hidden) == (True, False)
    assert [type(after[(row, 0)]) for row in (1, 2)] == [datetime, datetime]
    assert after[(2, 0)] - after[(1, 0)] == before[(2, 0)] - before[(1, 0)]
    assert {after[(1, 0)], after[(2, 0)]}.isdisjoint({before[(1, 0)], before[(2, 0)]})


def test_mask_headers_replaces_the_header_and_group_labels_and_keeps_the_units():
    source = _workbook()

    skeleton = skeletonize_workbook(source, sheet=SHEET, mask_headers=True, seed=0)

    _, before = _cells(source)
    _, after = _cells(skeleton.data)
    for row in (3, 4):
        texts = {column: cell for (at, column), cell in before.items() if at == row}
        assert all(after[(row, column)] != text for column, text in texts.items())
    assert {p: c for p, c in after.items() if p[0] == 5} == {
        p: c for p, c in before.items() if p[0] == 5
    }


@pytest.mark.parametrize("seed", range(20))
def test_a_masked_header_never_takes_another_header_text(seed):
    source = one_sheet([["A", "B", "C"], [0.0, 7.0, 1.0], [1.0, 7.1, 2.0]])

    skeleton = skeletonize_workbook(source, mask_headers=True, seed=seed)

    _, after = _cells(skeleton.data)
    assert {after[(0, column)] for column in range(3)}.isdisjoint({"A", "B", "C"})


def test_masked_date_shaped_headers_are_replaced_as_text():
    source = skeleton_date_headers()

    skeleton = skeletonize_workbook(source, mask_headers=True, seed=0)

    _, after = _cells(skeleton.data)
    assert {after[(0, 6)], after[(0, 7)]}.isdisjoint({"0001-01-01", "9999-12-31"})


def test_a_kept_boolean_header_cell_is_reported():
    source = one_sheet([["Time (h)", True], [0.0, 7.0], [1.0, 7.1]])

    skeleton = skeletonize_workbook(source, seed=0)

    assert _cells(skeleton.data)[1][(0, 1)] is True
    assert ("unchanged cell", "TRUE") in skeleton.report.kept


@pytest.mark.parametrize("seed", range(400, 440))
def test_a_shifted_date_keeps_no_month_and_day(seed):
    source = one_sheet(
        [["Stamp", "pH"], [SKELETON_MIDNIGHTS[0], 7.0], [SKELETON_MIDNIGHTS[1], 7.1]]
    )

    skeleton = skeletonize_workbook(source, seed=seed)

    _, after = _cells(skeleton.data)
    assert {(after[(r, 0)].month, after[(r, 0)].day) for r in (1, 2)} & {(4, 17), (4, 18)} == set()


@pytest.mark.parametrize("seed", range(60))
def test_times_of_day_keep_their_order_across_midnight(seed):
    clocks = [time(21, 45), time(22, 15), time(22, 45), time(23, 15), time(23, 45)]
    source = one_sheet([["Clock", "pH"], *([clock, 7.0] for clock in clocks)])

    skeleton = skeletonize_workbook(source, seed=seed)

    _, after = _cells(skeleton.data)
    written = [after[(row, 0)] for row in range(1, 6)]
    assert written == sorted(written)


def test_times_and_durations_of_one_column_keep_their_order():
    times = [time(20), timedelta(hours=21), time(22)]
    source = one_sheet([["Clock", "pH"], *([cell, 7.0] for cell in times)])
    written = []

    for seed in range(80):
        with contextlib.suppress(SkeletonRefused):
            _, after = _cells(skeletonize_workbook(source, seed=seed).data)
            written.append([as_span(after[(row, 0)]) for row in (1, 2, 3)])

    assert written
    assert all(spans == sorted(spans) for spans in written)


def test_times_of_day_that_span_the_day_are_refused():
    rows = [["Clock", "pH"], [time(0, 1), 7.0], [], [time(12), 7.1], [time(23, 59), 7.2]]

    with pytest.raises(SkeletonRefused, match="span the day"):
        skeletonize_workbook(one_sheet(rows), seed=0)


def test_the_shared_strings_count_every_text_cell():
    rows = [["Sample", "pH"], *(["S-01", 7.0 + i / 10] for i in range(3))]

    data = skeletonize_workbook(one_sheet(rows), seed=0).data

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        strings = archive.read("xl/sharedStrings.xml").decode()
    assert re.search(r'<sst [^>]*count="(\d+)"', strings)[1] == str(sheet.count('t="s"'))


def test_the_same_seed_gives_the_same_workbook_and_another_seed_does_not():
    source = _workbook()

    first, again, other = (
        skeletonize_workbook(source, sheet=SHEET, seed=seed).data for seed in (11, 11, 12)
    )

    assert first == again
    assert first != other


def test_a_negative_duration_is_refused():
    source = one_sheet([["Run time", "pH"], [timedelta(hours=-1), 7.0], [timedelta(0), 7.1]])

    with pytest.raises(SkeletonRefused, match="negative duration"):
        skeletonize_workbook(source, seed=0)


def test_command_writes_the_sheet_next_to_the_input_and_prints_the_kept_text(tmp_path, capsys):
    source = tmp_path / "export.xlsx"
    source.write_bytes(_workbook())

    assert skeleton_cli.main([str(source), "--sheet", SHEET, "--seed", "5"]) == 0

    written = tmp_path / "export.skeleton.xlsx"
    assert read_grid(written.read_bytes(), SHEET)[1].rows[4][:2] == ["Time (h)", "Stamp"]
    printed = capsys.readouterr().out
    assert str(written) in printed
    assert "sheet: Vessel 1" in printed
    assert "group label: Culture | Gas" in printed
    assert "preamble key: Operator" in printed
    assert "Alice" not in printed


def test_command_keeps_declared_status_words_in_string_cells(tmp_path, capsys):
    source = tmp_path / "export.xlsx"
    rows = [
        ["State", "  I/O Timeout  "],
        [],
        ["Time (h)", "NaN", "T"],
        [0, "-999", -999],
        [1, 6, 7],
        [2, " None ", 8],
    ]
    source.write_bytes(one_sheet(rows))

    args = ["--mask-headers", "--keep", "i/o timeout", "--keep=-999"]
    assert skeleton_cli.main([str(source), "--seed", "0", *args]) == 0

    _, cells = _cells((tmp_path / "export.skeleton.xlsx").read_bytes())
    assert cells[(0, 1)] == "  I/O Timeout  "
    assert cells[(2, 1)] != "NaN"
    assert cells[(3, 1)] == "-999"
    assert cells[(3, 2)] != -999
    assert cells[(5, 1)] == " None "
    assert "  status word: I/O Timeout | -999 | None" in capsys.readouterr().out.splitlines()


def test_command_escapes_kept_text_a_terminal_would_act_on(tmp_path, capsys):
    source = tmp_path / "export.xlsx"
    source.write_bytes(one_sheet([["Time (h)", "pH\u202eHIDDEN"], [0.0, 7.0], [1.0, 7.1]]))

    assert skeleton_cli.main([str(source), "--seed", "0"]) == 0

    printed = capsys.readouterr().out
    assert "\u202e" not in printed
    assert "'pH\\u202eHIDDEN'" in printed


def test_command_reports_each_kept_text_that_prints_alike(tmp_path, capsys):
    source = tmp_path / "export.xlsx"
    rows = [["marker\ntext", "'marker\\ntext'", "pH"], [0.0, 1.0, 7.0], [1.0, 2.0, 7.1]]
    source.write_bytes(one_sheet(rows))

    assert skeleton_cli.main([str(source), "--seed", "0"]) == 0

    assert capsys.readouterr().out.count("'marker\\ntext'") == 2


def test_command_refuses_a_workbook_over_the_bound_before_reading_it(tmp_path, capsys, monkeypatch):
    source = tmp_path / "export.xlsx"
    source.write_bytes(one_sheet([["Time (h)", "pH"], [0.0, 7.0], [1.0, 7.1]]))
    monkeypatch.setattr(skeleton_workbook, "MAX_BYTES", 100)
    monkeypatch.setattr(Path, "read_bytes", lambda path: pytest.fail(f"read {path}"))

    assert skeleton_cli.main([str(source), "--seed", "0"]) == 2

    assert "at most 100 are read" in capsys.readouterr().err
    assert not (tmp_path / "export.skeleton.xlsx").exists()


@pytest.mark.parametrize(
    ("bound", "limit"),
    [
        ("members", 1),
        ("member_bytes", 100),
        ("read_bytes", 800),
        ("compression_ratio", 1),
        ("cells", 4),
        ("columns", 2),
    ],
)
def test_a_workbook_bound_refuses_before_decoding_any_cell(bound, limit, monkeypatch):
    source = one_sheet([["Time (h)", "pH"], [float("nan"), 7.0], [1.0, 7.1, 4.0]])
    monkeypatch.setitem(skeleton_xlsx_archive.LIMITS, bound, limit)

    with pytest.raises(SkeletonRefused, match=rf"workbook {bound} bound exceeded"):
        skeletonize_workbook(source, sheet=SHEET)


def test_a_worksheet_dtd_is_refused():
    source = one_sheet([["Time (h)", "pH"], [0.0, 7.0]])
    xml = part(source, WORKSHEET).replace(b"<worksheet", b"<!DOCTYPE worksheet><worksheet")

    with pytest.raises(SkeletonRefused, match="declares a DTD"):
        skeletonize_workbook(with_part(source, WORKSHEET, xml))


def test_a_formula_result_is_replaced_and_the_hidden_row_and_column_are_kept():
    skeleton = skeletonize_workbook(skeleton_value_storage("cached-formula"), seed=0)

    parts, cells = _cells(skeleton.data)
    assert isinstance(cells[1, 1], float) and cells[1, 1] != 7.0
    assert parts.facts.hidden_rows == {2}
    assert parts.facts.column_hidden(1)


def test_command_names_the_worksheets_when_a_workbook_holds_several(tmp_path, capsys):
    source = tmp_path / "export.xlsx"
    source.write_bytes(_workbook())

    assert skeleton_cli.main([str(source)]) == 2

    assert not (tmp_path / "export.skeleton.xlsx").exists()
    assert "'Notes', 'Vessel 1'" in capsys.readouterr().err


def test_command_refuses_sheet_and_rows_for_a_delimited_export(tmp_path, capsys):
    source = tmp_path / "export.csv"
    source.write_text("Time (h),pH\n0,7.0\n1,7.1\n")

    assert skeleton_cli.main([str(source), "--rows", "1"]) == 2

    assert not (tmp_path / "export.skeleton.csv").exists()
    assert "--rows" in capsys.readouterr().err


def _run(script: Path, source: Path, *flags: str, env: dict[str, str] | None = None) -> Any:
    return subprocess.run(
        [sys.executable, *flags, str(script), str(source), "--seed", "0"],
        capture_output=True,
        check=False,
        cwd=source.parent,
        env=env,
        text=True,
    )


def test_the_directory_reads_a_workbook_in_isolation(tmp_path):
    source = tmp_path / "export.xlsx"
    source.write_bytes(one_sheet([["Time (h)", "pH"], [0.0, 7.0], [1.0, 7.1]]))

    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    result = _run(SCRIPT_DIR, source, "-I", env=env)

    assert result.returncode == 0, result.stderr
    assert "header: Time (h) | pH" in result.stdout
    assert (tmp_path / "export.skeleton.xlsx").is_file()


def test_the_archive_never_imports_a_backend_found_beside_it(tmp_path):
    site = tmp_path / "Downloads"
    site.mkdir()
    script = site / "layout_skeleton.pyz"
    zipapp.create_archive(SCRIPT_DIR, script, filter=lambda path: path.suffix == ".py")
    planted = tmp_path / "backend/app"
    planted.mkdir(parents=True)
    (planted / "__init__.py").write_text("raise RuntimeError('planted backend imported')\n")
    source = site / "export.xlsx"
    source.write_bytes(one_sheet([["Time (h)", "pH"], [0.0, 7.0], [1.0, 7.1]]))

    result = _run(script, source, "-I")

    assert result.returncode == 0, result.stderr
    assert "header: Time (h) | pH" in result.stdout
    assert (site / "export.skeleton.xlsx").is_file()
