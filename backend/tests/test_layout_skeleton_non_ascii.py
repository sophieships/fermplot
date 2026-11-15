"""The layout skeleton script (scripts/layout_skeleton.py) on text that is not ASCII.

Every replacement the script writes is ASCII, so no character at or above U+0080 may
reach the skeleton outside the text it lists, under any codec a reader might use.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "layout_skeleton.py"
SPEC = importlib.util.spec_from_file_location("layout_skeleton", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
layout_skeleton = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = layout_skeleton
SPEC.loader.exec_module(layout_skeleton)

SEEDS = (0, 1, 2, 3, 4)


@pytest.mark.parametrize(
    "cell",
    [
        pytest.param(b"\x8d\x82a", id="shift_jis_in_a_text_cell"),
        pytest.param(b"\x91\x85\x8a\x90\x85\x92", id="cp866_read_as_controls"),
        pytest.param(b"\x82\x84\x85", id="cp866_read_as_cp1252_punctuation"),
    ],
)
def test_legacy_text_that_reads_as_symbols_is_replaced(cell):
    data = b"Time,Vessel\n0," + cell + b"\n1," + cell + b"\n"

    skeleton = layout_skeleton.skeletonize(data, seed=0)

    assert all(byte < 0x80 for byte in skeleton.data)
    assert "unchanged cell" not in {role for role, _ in skeleton.report.kept}


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize(
    ("data", "mask_headers"),
    [
        pytest.param(
            b"Time,Vessel\n0,\xa0Secret\n1,\xa0Secret\n", False, id="cp866_letter_as_space"
        ),
        pytest.param(b"Time,\xa0Secret\xa0\n0,Atlas\n1,Atlas\n", True, id="masked_header_padding"),
        pytest.param(b"Time,Vessel\n0,\xc2\xa0\n1,\xc2\xa0\n", False, id="utf8_nbsp_only_cell"),
        pytest.param(
            "Time,Vessel\n2026-11-01T13:00:00+٠١:٠٠,A\n2026-11-01T14:00:00+٠١:٠٠,A\n".encode(),
            False,
            id="non_ascii_offset_digits",
        ),
        pytest.param(
            "Time,Vessel\n١١/١/2026 13:00:00,A\n١١/٢/2026 14:00:00,A\n".encode(),
            False,
            id="non_ascii_date_digits",
        ),
    ],
)
def test_non_ascii_spaces_and_digits_are_replaced(data, mask_headers, seed):
    skeleton = layout_skeleton.skeletonize(data, mask_headers=mask_headers, seed=seed)

    assert skeleton.data.isascii()


def test_non_ascii_text_left_in_a_changed_field_is_refused(monkeypatch):
    monkeypatch.setattr(layout_skeleton.TextColumn, "get", lambda self, token: token + "x")

    with pytest.raises(layout_skeleton.SkeletonRefused):
        layout_skeleton.skeletonize("Time,Vessel\n0,Ätlas\n1,Ätlas\n".encode(), seed=0)
