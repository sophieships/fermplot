"""The layout skeleton script (scripts/layout_skeleton/) on text that is not ASCII.

Every replacement the script writes is ASCII, so no character at or above U+0080 may
reach the skeleton outside the text it lists, under any codec a reader might use.
"""

import sys
from pathlib import Path

import pytest

from tests.test_layout_skeleton import _unlisted_survivors

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/layout_skeleton"))
import skeleton_cli  # noqa: E402
import skeleton_reading  # noqa: E402
import skeleton_rewrite  # noqa: E402
import skeleton_values  # noqa: E402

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

    skeleton = skeleton_rewrite.skeletonize(data, seed=0)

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
    skeleton = skeleton_rewrite.skeletonize(data, mask_headers=mask_headers, seed=seed)

    assert skeleton.data.isascii()


def test_non_ascii_text_left_in_a_changed_field_is_refused(monkeypatch):
    monkeypatch.setattr(skeleton_values.TextColumn, "get", lambda self, token: token + "x")

    with pytest.raises(skeleton_reading.SkeletonRefused):
        skeleton_rewrite.skeletonize("Time,Vessel\n0,Ätlas\n1,Ätlas\n".encode(), seed=0)


def test_utf16_without_a_bom_is_read_as_utf16():
    data = "Time\tVessel\n0\tĀ\n1\tĀ\n".encode("utf-16-le")

    survivors, after = _unlisted_survivors(data, "utf-16-le", "\t")

    assert not survivors
    assert after[0] == ["Time", "Vessel"]
    assert [len(row) for row in after] == [2, 2, 2]


@pytest.mark.parametrize("codec", ["utf-16-le", "utf-16-be"])
def test_utf16_without_a_bom_is_read_in_the_byte_order_that_has_line_breaks(codec):
    note = "一" * 80
    data = f"Time\tNote\tTemp\n0\t{note}\t32\n1\t{note}\t33\n".encode(codec)

    survivors, after = _unlisted_survivors(data, codec, "\t")

    assert not survivors
    assert after[0] == ["Time", "Note", "Temp"]
    assert [len(row) for row in after] == [3, 3, 3]


def test_a_file_that_still_holds_nul_characters_is_refused(tmp_path, capsys):
    source = tmp_path / "export.csv"
    source.write_bytes(b"Time,Vessel\x00\n0,1\n")

    assert skeleton_cli.main([str(source)]) == 2

    assert not (tmp_path / "export.skeleton.csv").exists()
    assert "UTF-8" in capsys.readouterr().err


def test_vulgar_fractions_are_replaced_by_digits():
    data = b"Time,Volume\n0,\xbd\n1,\xbc\n"

    survivors, after = _unlisted_survivors(data, "cp1252", ",")

    assert not survivors
    assert all(row[1].isdigit() for row in after[1:])
