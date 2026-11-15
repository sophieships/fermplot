"""The bounded gate runs the backend tests that load a changed root script or script directory."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import test_sets  # noqa: E402


def test_a_module_in_a_script_directory_selects_the_tests_that_load_the_directory():
    selected = test_sets.script_tests(["scripts/layout_skeleton/skeleton_times.py"])

    assert "backend/tests/test_layout_skeleton.py" in selected
    assert "backend/tests/test_layout_skeleton_non_ascii.py" in selected


def test_a_root_script_still_selects_the_tests_that_name_its_file():
    assert "backend/tests/test_pack_ambr_station.py" in test_sets.script_tests(
        ["scripts/pack_ambr_station.py"]
    )
