"""Skeletons of linked controller and assay exports."""

import csv
import re
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.xlsx_grid import read_grid
from tests.layout_profile_fixtures import SAMPLE_CODE, analyte, profile, timestamp, value
from tests.test_layout_skeleton import skeleton_cli, skeleton_values
from tests.workbook_fixtures import one_sheet

CONTROLLER = (
    "Timestamp,Vessel,pH,Note,Run time\n"
    "2025-03-17T08:00:00,B01,7.01,Calibration complete,00:00:00\n"
    "2025-03-17T09:00:00,C02,7.03,Calibration complete,01:00:00\n"
    "\n"
    "2025-03-17T10:00:00,B01,7.05,Calibration complete,02:00:00\n"
)
ASSAY = (
    "Draw,Sample,Glucose (g/L),Note,Run time\n"
    "2025-03-17T08:05:00,B01-S03,5.1,Calibration complete,00:05:00\n"
    "2025-03-17T09:10:00,C02-S03,5.2,Calibration complete,01:10:00\n"
    "2025-03-17T10:15:00,B01-S04,5.3,Calibration complete,02:15:00\n"
)
ELAPSED_EXPORT = (
    "Time,Air flow (mL/min),Time,DO,Time,pH\n"
    '" 0.00 ",250, 0.00 ,43.2,0.00\t,7.01\n'
    '" 1.50 ",252, 1.50 ,41.3,1.50\t,7.03\n'
    '" 2.00 ",255, 2.00 ,40.1,2.00\t,7.05\n'
    '" 3.75 ",258, 3.75 ,39.9,3.75\t,7.06\n'
)
ELAPSED_OFFLINE = (
    "Vessel,EFT (hr),Glucose (g/L)\nHT1, 1.5 ,5.1\nHT1,2,5.2\nHT1,2.9,5.0\nHT1, 3.5 ,4.9\n"
)
ELAPSED_ARGS = ["--elapsed-column", "Time", "--elapsed-column", "EFT (hr)"]
UNREAD = {"role": "unread", "reason": "other"}


def _inputs(tmp_path, *exports):
    paths = [tmp_path / name for name, _ in exports]
    for path, (_, data) in zip(paths, exports, strict=True):
        path.write_text(data)
    return [str(path) for path in paths]


def _rows(text):
    return [row for row in csv.reader(text.splitlines()) if row][1:]


def _duration(text):
    hours, minutes, seconds = map(int, text.split(":"))
    return timedelta(hours=hours, minutes=minutes, seconds=seconds)


def test_a_set_shares_vessel_runs_text_and_time_shifts(tmp_path):
    args = _inputs(tmp_path, ("controller.csv", CONTROLLER), ("assay.csv", ASSAY))

    assert skeleton_cli.main([*args, "--seed", "12"]) == 0

    controller = _rows((tmp_path / "controller.skeleton.csv").read_text())
    assay = _rows((tmp_path / "assay.skeleton.csv").read_text())
    assert [row[1] for row in controller] == [row[1].split("-")[0] for row in assay]
    assert controller[0][1] == controller[2][1] != controller[1][1]
    assert assay[0][1].split("-")[1] == assay[1][1].split("-")[1] != assay[2][1].split("-")[1]
    assert all(re.fullmatch(r"[A-Z]\d\d-[A-Z]\d\d", row[1]) for row in assay)
    old_runs = {"B01", "C02", "S03", "S04", "Calibration", "complete"}
    assert old_runs.isdisjoint(
        run
        for row in controller + assay
        for cell in (row[1], row[3])
        for run in re.findall(r"\w+", cell)
    )
    assert {row[3] for row in controller + assay} == {controller[0][3]}
    for index, parse in ((0, datetime.fromisoformat), (4, _duration)):
        before = zip(_rows(CONTROLLER), _rows(ASSAY), strict=True)
        after = zip(controller, assay, strict=True)
        for (old_a, old_b), (new_a, new_b) in zip(before, after, strict=True):
            assert parse(new_a[index]) != parse(old_a[index])
            assert parse(new_b[index]) - parse(new_a[index]) == parse(old_b[index]) - parse(
                old_a[index]
            )


def test_a_profile_reads_each_skeleton_as_it_reads_its_input(tmp_path):
    args = _inputs(tmp_path, ("controller.csv", CONTROLLER), ("assay.csv", ASSAY))
    controller = profile(
        ["Timestamp", "Vessel", "pH", "Note", "Run time"],
        [timestamp(), UNREAD, value(), UNREAD, UNREAD],
    )
    assay = profile(
        ["Draw", "Sample", "Glucose (g/L)", "Note", "Run time"],
        [timestamp(), SAMPLE_CODE, analyte("glucose"), UNREAD, UNREAD],
        target="samples",
    )

    assert skeleton_cli.main([*args, "--seed", "12"]) == 0

    for stem, layout in (("controller", controller), ("assay", assay)):
        before, after = (
            execute((tmp_path / f"{stem}{suffix}.csv").read_bytes(), layout, timezone="UTC")
            for suffix in ("", ".skeleton")
        )
        assert before["success"], before.get("error")
        assert after["success"], after.get("error")
        assert before["metadata"]["accounting"] == after["metadata"]["accounting"]


@pytest.mark.parametrize("start", ["0.00", "-5.0"])
def test_repeated_elapsed_columns_share_an_exact_decimal_offset(tmp_path, capsys, start):
    export = ELAPSED_EXPORT.replace("0.00", start)
    args = _inputs(tmp_path, ("controller.csv", export), ("offline.csv", ELAPSED_OFFLINE))

    assert skeleton_cli.main([*args, *ELAPSED_ARGS, "--seed", "18"]) == 0

    controller = tmp_path / "controller.skeleton.csv"
    offline = tmp_path / "offline.skeleton.csv"
    shifted_controller = _rows(controller.read_text())
    shifted_offline = _rows(offline.read_text())
    offsets = set()
    for old_rows, new_rows, columns in (
        (_rows(export), shifted_controller, (0, 2, 4)),
        (_rows(ELAPSED_OFFLINE), shifted_offline, (1,)),
    ):
        for old, new in zip(old_rows, new_rows, strict=True):
            for column in columns:
                old_match = re.fullmatch(r"(\s*)-?\d+(\.\d+)?(\s*)", old[column])
                new_match = re.fullmatch(r"(\s*)-?\d+(\.\d+)?(\s*)", new[column])
                assert old_match is not None and new_match is not None
                old_parts, new_parts = old_match.groups(), new_match.groups()
                assert (old_parts[0], len(old_parts[1] or ""), old_parts[2]) == (
                    new_parts[0],
                    len(new_parts[1] or ""),
                    new_parts[2],
                )
                offsets.add(Decimal(new[column]) - Decimal(old[column]))
                if start == "0.00":
                    assert Decimal(new[column]) >= 0
    (offset,) = offsets
    assert offset != 0 and offset % 1 == 0
    for row in shifted_controller:
        assert Decimal(row[0]) == Decimal(row[2]) == Decimal(row[4])
    assert Decimal(shifted_controller[1][0]) == Decimal(shifted_offline[0][1])
    assert Decimal(shifted_controller[2][0]) == Decimal(shifted_offline[1][1])
    lines = capsys.readouterr().out.splitlines()
    assert lines.count("Elapsed columns:") == 1
    assert lines[lines.index("Elapsed columns:") + 1 :] == [
        f"  {controller}, column 1: Time",
        f"  {controller}, column 3: Time",
        f"  {controller}, column 5: Time",
        f"  {offline}, column 2: EFT (hr)",
    ]
    assert f"Wrote {controller}" in lines and f"Wrote {offline}" in lines


@pytest.mark.parametrize(
    ("options", "error"),
    [(["--elapsed-column", "time"], "no header matches"), (["-o", "both.csv"], "-o requires")],
)
def test_a_set_refuses_invalid_options_without_writing(
    tmp_path, monkeypatch, capsys, options, error
):
    monkeypatch.chdir(tmp_path)
    args = _inputs(tmp_path, ("controller.csv", ELAPSED_EXPORT), ("offline.csv", ELAPSED_OFFLINE))

    assert skeleton_cli.main([*args, *options]) == 2

    assert error in capsys.readouterr().err
    assert {p.name for p in tmp_path.iterdir()} == {"controller.csv", "offline.csv"}


@pytest.mark.parametrize("keep", [False, True])
def test_a_vessel_label_is_shared_with_the_file_name(tmp_path, keep):
    args = _inputs(
        tmp_path,
        ("HT1.csv", ELAPSED_EXPORT),
        ("offline.csv", ELAPSED_OFFLINE.replace("HT1,2.9", "HT1-S03,2.9")),
    )

    options = ["--keep", "ht1"] if keep else []
    assert skeleton_cli.main([*args, *ELAPSED_ARGS, "--seed", "18", *options]) == 0

    rows = _rows((tmp_path / "offline.skeleton.csv").read_text())
    replaced = rows[0][0]
    assert (replaced == "HT1") is keep
    assert rows[2][0].split("-")[0] == replaced
    assert (tmp_path / f"{replaced}.skeleton.csv").is_file()
    assert {path.name for path in tmp_path.glob("*.skeleton.csv")} == {
        f"{replaced}.skeleton.csv",
        "offline.skeleton.csv",
    }


def test_one_failed_safety_check_leaves_the_whole_set_unwritten(tmp_path, capsys, monkeypatch):
    args = _inputs(
        tmp_path, ("controller.csv", CONTROLLER), ("assay.csv", ASSAY.replace("B01-S03", "S03"))
    )
    get = skeleton_values.TextColumn.get
    monkeypatch.setattr(
        skeleton_values.TextColumn,
        "get",
        lambda self, token: token if token == "S03" else get(self, token),
    )
    assert skeleton_cli.main([*args, "--seed", "12"]) == 2

    assert "assay.csv: line 2: a value could survive" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.skeleton.csv"))


def test_a_workbook_and_csv_share_the_same_labels_dates_and_elapsed_times(tmp_path):
    csv_path = tmp_path / "controller.csv"
    csv_path.write_text(
        "Stamp,Vessel,Time,pH\n2025-03-17T08:00:00,B01,0.0,7.01\n2025-03-17T09:00:00,B01,1.0,7.03\n"
    )
    book = tmp_path / "assay.xlsx"
    draw = datetime.fromisoformat("2025-03-17T09:05:00")
    book.write_bytes(
        one_sheet([["Draw", "Sample", "EFT (hr)"], [draw, "B01-S03", 1], [draw, "B01-S04", 1]])
    )

    assert skeleton_cli.main([str(csv_path), str(book), *ELAPSED_ARGS, "--seed", "12"]) == 0

    _, (stamp, vessel, elapsed, _) = _rows((tmp_path / "controller.skeleton.csv").read_text())
    _, grid = read_grid((tmp_path / "assay.skeleton.xlsx").read_bytes(), "Vessel 1")
    for new_draw, sample, new_elapsed in grid.rows[1:]:
        assert isinstance(sample, str) and isinstance(new_draw, datetime)
        assert sample.split("-")[0] == vessel != "B01"
        assert new_draw - datetime.fromisoformat(stamp) == timedelta(minutes=5)
        assert new_draw != draw
        assert Decimal(str(new_elapsed)) == Decimal(elapsed) != 1
