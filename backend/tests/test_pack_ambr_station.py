"""The station packing script (scripts/pack_ambr_station.py) against the ambr250 adapter."""

import importlib.util
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from app.core.ambr.options import plan_interpretation

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "pack_ambr_station.py"
SPEC = importlib.util.spec_from_file_location("pack_ambr_station", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
pack_ambr_station = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = pack_ambr_station
SPEC.loader.exec_module(pack_ambr_station)

FIXTURES = Path(__file__).parent / "fixtures" / "ambr"
CATALOG = FIXTURES / "VariableIdentifiers.txt"
EXPERIMENT = FIXTURES / "ambr250 Experiment.txt"


@pytest.fixture
def station(tmp_path) -> Path:
    """Copy the fixture histories into `01/` under names that do not reveal their keys."""
    directory = tmp_path / "01"
    directory.mkdir()
    histories = sorted(path for path in FIXTURES.iterdir() if path.name.endswith(".all.csv"))
    for number, path in enumerate(histories):
        shutil.copyfile(path, directory / f"member {number}.all.csv")
    (directory / "notes.txt").write_text("not a history member\n", encoding="utf-8")
    (directory / "other.all.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    return directory


def _pack(station: Path, output: Path, *channels: str) -> int:
    argv = [str(station), str(CATALOG), str(EXPERIMENT), str(output)]
    if channels:
        argv += ["--channels", *channels]
    return pack_ambr_station.main(argv)


def test_default_pack_holds_the_core_channels_present_and_reports_the_rest(
    station, tmp_path, capsys
):
    output = tmp_path / "station.zip"

    assert _pack(station, output) == 0

    with zipfile.ZipFile(output) as archive:
        assert {info.compress_type for info in archive.infolist()} == {zipfile.ZIP_DEFLATED}
        names = archive.namelist()
    assert names[:2] == ["VariableIdentifiers.txt", "ambr250 Experiment.txt"]
    assert len(names) == 5
    options = json.loads(plan_interpretation(output, "UTC").options)
    assert options["channels"] == ["DO (% air sat.)", "Temperature (°C)", "pH (pH)"]
    assert {member["path"] for member in options["members"]} == set(names[2:])
    stderr = capsys.readouterr().err
    assert "not found" in stderr
    assert "Feed#4 volume pumped (mL)" in stderr
    assert "pH (pH)" not in stderr


def test_requested_channels_are_found_by_their_line_three_key(station, tmp_path):
    output = tmp_path / "station.zip"

    assert _pack(station, output, "OUR (simple) (mmol/L/h)", "Temperature_SP (°C)") == 0

    with zipfile.ZipFile(output) as archive:
        keys = {
            archive.read(name).decode("utf-8-sig").splitlines()[2]
            for name in archive.namelist()[2:]
        }
    assert keys == {"VariableKey,OUR (simple) (mmol/L/h)", "VariableKey,Temperature_SP (°C)"}


def test_a_requested_key_without_a_history_file_writes_nothing(station, tmp_path, capsys):
    output = tmp_path / "station.zip"

    assert _pack(station, output, "pH (pH)", "Feed#4 volume pumped (mL)") == 1

    assert not output.exists()
    assert list(tmp_path.glob("*.partial")) == []
    assert "Feed#4 volume pumped (mL)" in capsys.readouterr().err
