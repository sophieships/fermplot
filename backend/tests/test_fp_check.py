import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.portable.fermplot.cli import main
from tests.workbook_fixtures import one_sheet

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def check(monkeypatch, capsys):
    def run(path, *args, success=True):
        monkeypatch.setattr("sys.argv", ["fp", "check", str(path), "--json", *map(str, args)])
        if success:
            main()
        else:
            with pytest.raises(SystemExit) as exit_info:
                main()
            assert exit_info.value.code == 1
        captured = capsys.readouterr()
        assert not captured.err
        return json.loads(captured.out)

    return run


@pytest.mark.parametrize(("extension", "separator"), [("csv", ","), ("tsv", "\t")])
def test_local_timeseries_counts_source_rows_and_reports_units(
    tmp_path, check, extension, separator
):
    path = tmp_path / f"run.{extension}"
    path.write_text("Time (h),Glucose (g/L),pH\n0,45,6\n2.5,42,6.2\n".replace(",", separator))
    result = check(path)
    assert result["status"] == "read"
    assert result["kind"] == "timeseries"
    assert result["rows"] == 2
    assert result["channels"] == [
        {"name": "Glucose (g/L)", "unit": "g/L"},
        {"name": "pH", "unit": None},
    ]
    assert result["time_range"]["hours"] == [0, 2.5]


def test_trailing_blank_column_leaves_the_readings_intact(tmp_path, check):
    path = tmp_path / "run.csv"
    path.write_text("Time (h),pH,\n0,6.8,\n1,6.9,\n")
    result = check(path)
    assert result["status"] == "read"
    assert result["channels"] == [{"name": "pH", "unit": None}]
    assert result["rows"] == 2
    assert result["time_range"]["hours"] == [0, 1]


def test_mixed_clocks_ask_which_time_column_to_use(tmp_path, check):
    path = tmp_path / "run.csv"
    path.write_text(
        "Timestamp,Time (h),pH\n2026-01-01T00:00:00Z,0,6.8\n2026-01-01T01:00:00Z,1,6.9\n"
    )
    result = check(path, success=False)
    assert result["status"] == "preview"
    assert "time_column" in result["questions"]


def test_plain_assay_uses_analytes_as_channels(tmp_path, check):
    path = tmp_path / "samples.csv"
    path.write_text("sample_code,sample_time_hours,analyte,value,unit\nS1,3,glucose,45,g/L\n")
    result = check(path)
    assert result["kind"] == "assay"
    assert result["channels"] == [{"name": "glucose", "unit": "g/L"}]
    assert result["time_range"]["hours"] == [3, 3]


@pytest.mark.parametrize(
    ("profile", "file", "rows"),
    [
        ("vi-cell-blu", "skeleton.csv", 10),
        ("dasgip-53-columns", "skeleton.xlsx", 4),
    ],
)
def test_matches_library_by_layout_not_filename(check, profile, file, rows):
    result = check(APP / "profile_library" / profile / file)
    assert result["profile"] == profile
    assert result["rows"] == rows
    assert result["channels"]


def test_vi_cell_report_uses_measurement_time(tmp_path, check):
    path = tmp_path / "report.txt"
    path.write_text(
        "Vi-CELL XR 2.06.3\nSample ID : private\nRunDate : 29 Sep 2023  5:21:32 AM\n"
        "Results:\nViability (%) : 87.6\n"
    )
    result = check(path)
    assert result["profile"] == "vi_cell_xr"
    assert result["time_range"]["utc"][0] == "2023-09-29T05:21:32+00:00"
    assert result["channels"] == [{"name": "Viability (%)", "unit": "%"}]


def test_partial_file_requests_review_without_echoing_its_value(tmp_path, check):
    path = tmp_path / "partial.csv"
    path.write_text("Time (h),pH,DO (%),\n0,6.8,40,\n1,private-value,41,\n")
    assert check(path, success=False) == {
        "status": "preview",
        "questions": ["omissions"],
        "omitted_readings": 1,
        "cell": "R3C2",
    }


def test_refusal_names_the_cell_without_echoing_its_value(tmp_path, check):
    path = tmp_path / "bad.csv"
    path.write_text("Time (h),pH\n0,6.8\n1,private-value\n")
    assert check(path, success=False) == {
        "status": "refused",
        "code": "value_not_numeric",
        "row": 3,
        "column": "pH",
        "cell": "B3",
    }


def test_workbook_refusal_keeps_the_physical_sheet_coordinates(tmp_path, check):
    path = tmp_path / "bad.xlsx"
    path.write_bytes(one_sheet([["Time (h)", "pH"], [0, 6.8], [1, "private-value"]], left=2))
    result = check(path, success=False)
    assert result["code"] == "value_not_numeric"
    assert result["cell"] == "'Vessel 1'!D3"
    assert "private-value" not in json.dumps(result)


def test_unknown_layout_can_still_write_a_scrubbed_skeleton(tmp_path, check):
    path = tmp_path / "mystery.csv"
    path.write_text("Trial,Reading\n1234,984.555\n1235,887.568\n")
    output = tmp_path / "share.csv"
    result = check(path, "--skeleton", output, success=False)
    assert result["status"] == "preview"
    assert "time_column" in result["questions"]
    assert result["skeleton"] == "written"
    scrubbed = output.read_text()
    assert scrubbed.startswith("Trial,Reading\n")
    assert len(scrubbed.splitlines()) == 3
    for value in ("1234", "1235", "984.555", "887.568"):
        assert value not in scrubbed


def test_skeleton_does_not_overwrite_existing_data(tmp_path, check):
    path = tmp_path / "run.csv"
    path.write_text("Time (h),pH\n0,6.8\n")
    result = check(path, "--skeleton", path, success=False)
    assert result["skeleton"] == "output_exists"
    assert path.read_text() == "Time (h),pH\n0,6.8\n"


@pytest.mark.parametrize("command", ["inspect", "validate", "check"])
def test_cli_import_boundary_in_a_fresh_interpreter(tmp_path, command):
    path = tmp_path / "run.csv"
    path.write_text("Time (h),pH\n0,6.8\n")
    script = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from fermplot.cli import main
try:
    main()
finally:
    forbidden = ("sqlalchemy", "fastapi", "app.services", "app.db", "app.models", "app.api")
    if sys.argv[1] != "check":
        forbidden += ("app", "python_calamine")
    assert not any(m == f or m.startswith(f + ".") for f in forbidden for m in sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, APP / "portable", command, path],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (0 if command == "check" else 2), result.stderr
    assert "Traceback" not in result.stderr
