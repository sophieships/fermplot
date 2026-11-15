"""The layout skeleton script (scripts/layout_skeleton.py) against the intake stress fixtures.

A value "appears" in the skeleton when, after both files are decoded with the input's
encoding and split on its delimiter, it equals an output cell or the value part of an
output `Key: value` cell. The values are every table cell and preamble value that holds
a letter or digit; header cells, units cells and preamble keys are structure and kept.
"""

import csv
import importlib.util
import itertools
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "layout_skeleton.py"
SPEC = importlib.util.spec_from_file_location("layout_skeleton", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
layout_skeleton = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = layout_skeleton
SPEC.loader.exec_module(layout_skeleton)

FIXTURES = Path(__file__).parent / "fixtures" / "intake_stress"
SEEDS = (0, 1, 2, 3, 4)


@dataclass(frozen=True)
class Expected:
    """The layout a person reads in a fixture."""

    delimiter: str = ","
    encoding: str = "utf-8"
    bom: bytes = b""
    header: int = 0
    units: int | None = None


EXPECTED = {
    "control_tidy": Expected(),
    "decimal_comma_partial": Expected(),
    "elapsed_decimal_days": Expected(),
    "elapsed_hms": Expected(),
    "elapsed_hms_partial": Expected(),
    "long_distinct_times": Expected(),
    "long_same_time": Expected(),
    "metadata_6_lines": Expected(header=6),
    "metadata_6_rectangular": Expected(header=6),
    "semicolon_decimal_comma": Expected(delimiter=";"),
    "several_vessels_numeric": Expected(),
    "several_vessels_relative": Expected(),
    "several_vessels_timestamp": Expected(),
    "side_by_side": Expected(),
    "timestamp_german": Expected(),
    "timestamp_us_ampm": Expected(),
    "units_row": Expected(units=1),
    "utf16le_bom_tab": Expected(delimiter="\t", encoding="utf-16-le", bom=b"\xff\xfe"),
    "utf8_tab": Expected(delimiter="\t"),
    "vendor_headers": Expected(),
}


def _rows(data: bytes, expected: Expected) -> list[list[str]]:
    assert data.startswith(expected.bom)
    text = data[len(expected.bom) :].decode(expected.encoding)
    return list(csv.reader(text.splitlines(), delimiter=expected.delimiter))


def _key_value(cell: str) -> tuple[str, str] | None:
    key, separator, value = cell.partition(": ")
    return (key, value) if separator else None


def _values(rows: list[list[str]], expected: Expected) -> set[str]:
    values = set()
    for index, row in enumerate(rows):
        if index in (expected.header, expected.units):
            continue
        cells = row
        if index < expected.header:
            split = _key_value(row[0]) if len(row) == 1 else None
            cells = [split[1]] if split else row[1:]
        values.update(cell for cell in cells if any(char.isalnum() for char in cell))
    return values


def _visible(rows: list[list[str]]) -> set[str]:
    cells = {cell for row in rows for cell in row}
    return cells | {split[1] for cell in cells if (split := _key_value(cell))}


def _skeleton(name: str, seed: int, mask_headers: bool = False) -> tuple[bytes, bytes]:
    data = (FIXTURES / f"{name}.csv").read_bytes()
    result = layout_skeleton.skeletonize(data, mask_headers=mask_headers, seed=seed)
    return data, result.data


def _numeric(cell: str) -> Decimal:
    return Decimal(cell.replace(",", "."))


def test_every_stress_fixture_has_an_expected_layout():
    assert sorted(EXPECTED) == sorted(path.stem for path in FIXTURES.glob("*.csv"))


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_skeleton_keeps_the_layout_and_no_value(name, seed):
    expected = EXPECTED[name]
    data, skeleton = _skeleton(name, seed)
    before, after = _rows(data, expected), _rows(skeleton, expected)

    assert _values(before, expected).isdisjoint(_visible(after))
    assert [len(row) for row in after] == [len(row) for row in before]
    assert re.findall(rb"\r\n|\n|\r", skeleton) == re.findall(rb"\r\n|\n|\r", data)
    assert skeleton.count(b'"') == data.count(b'"')
    assert after[expected.header] == before[expected.header]
    if expected.units is not None:
        assert after[expected.units] == before[expected.units]
    for old, new in zip(before[: expected.header], after[: expected.header], strict=True):
        if len(old) == 1:
            assert _key_value(new[0])[0] == _key_value(old[0])[0]
        else:
            assert new[0] == old[0]
    for old_row, new_row in zip(before, after, strict=True):
        for old, new in zip(old_row, new_row, strict=True):
            assert re.sub(r"\w", "", old) == re.sub(r"\w", "", new)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_mask_headers_replaces_every_header_cell(name):
    expected = EXPECTED[name]
    data, skeleton = _skeleton(name, seed=7, mask_headers=True)
    before, after = _rows(data, expected), _rows(skeleton, expected)

    old_header, new_header = before[expected.header], after[expected.header]
    assert len(new_header) == len(old_header)
    assert not set(old_header) & set(new_header)
    assert len(set(new_header)) == len(set(old_header))
    assert [len(row) for row in after] == [len(row) for row in before]


@pytest.mark.parametrize("seed", SEEDS)
def test_vessel_and_time_columns_keep_their_patterns(seed):
    for name in ("several_vessels_numeric", "several_vessels_relative"):
        _, skeleton = _skeleton(name, seed)
        rows = _rows(skeleton, EXPECTED[name])[1:]
        times = [row[0] for row in rows]
        vessels = [row[1] for row in rows]
        assert times[0] == times[1] and times[2] == times[3]
        assert _numeric(times[0]) < _numeric(times[2])
        assert vessels[0] == vessels[2] and vessels[1] == vessels[3]
        assert vessels[0] != vessels[1]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_sorted_numeric_column_stays_sorted(name, seed):
    expected = EXPECTED[name]
    data, skeleton = _skeleton(name, seed)
    before = _rows(data, expected)[expected.header + 1 + (expected.units is not None) :]
    after = _rows(skeleton, expected)[expected.header + 1 + (expected.units is not None) :]
    pattern = re.compile(r"\d+(?:[.,]\d+)?")
    for column in range(len(before[0])):
        old = [row[column] for row in before if row[column]]
        if not all(pattern.fullmatch(cell) for cell in old):
            continue
        old_values = [_numeric(cell) for cell in old]
        if old_values != sorted(old_values):
            continue
        new_values = [_numeric(row[column]) for row in after if row[column]]
        assert new_values == sorted(new_values)
        assert [a == b for a, b in itertools.pairwise(old_values)] == [
            a == b for a, b in itertools.pairwise(new_values)
        ]


@pytest.mark.parametrize("seed", SEEDS)
def test_timestamps_keep_their_format_and_order(seed):
    for name, pattern in (
        ("long_distinct_times", r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"),
        ("timestamp_german", r"\d{2}\.\d{2}\.\d{4} \d{1,2}:\d{2}:\d{2}"),
        ("timestamp_us_ampm", r"11/1/\d{4} \d{1,2}:\d{2}:\d{2} [AP]M"),
        ("elapsed_hms", r"\d{2}:\d{2}:\d{2}"),
    ):
        _, skeleton = _skeleton(name, seed)
        stamps = [row[0] for row in _rows(skeleton, EXPECTED[name])[1:]]
        assert all(re.fullmatch(pattern, stamp) for stamp in stamps), stamps
        assert stamps[0] != stamps[1]
    _, skeleton = _skeleton("long_same_time", seed)
    stamps = [row[0] for row in _rows(skeleton, EXPECTED["long_same_time"])[1:]]
    assert stamps[0] == stamps[1]


def test_numbers_keep_their_decimal_separator_and_digit_counts():
    _, skeleton = _skeleton("semicolon_decimal_comma", seed=3)
    rows = _rows(skeleton, EXPECTED["semicolon_decimal_comma"])
    assert [re.sub(r"\d", "9", cell) for row in rows[1:] for cell in row] == ["9", "99,9"] * 2


def test_same_seed_gives_the_same_skeleton_and_another_seed_does_not():
    assert _skeleton("metadata_6_lines", 11)[1] == _skeleton("metadata_6_lines", 11)[1]
    assert _skeleton("metadata_6_lines", 11)[1] != _skeleton("metadata_6_lines", 12)[1]


def test_command_writes_next_to_the_input_and_prints_the_kept_text(tmp_path, capsys):
    source = tmp_path / "export.csv"
    shutil.copyfile(FIXTURES / "metadata_6_rectangular.csv", source)
    original = source.read_bytes()

    assert layout_skeleton.main([str(source), "--seed", "5"]) == 0

    assert source.read_bytes() == original
    written = tmp_path / "export.skeleton.csv"
    assert written.read_bytes() != original
    printed = capsys.readouterr().out
    assert str(written) in printed
    assert "preamble key: Instrument | Batch | Operator | Export | Date | Mode" in printed
    assert "header: Time (h) | Temperature (°C) | DO (%)" in printed
    assert "B42" not in printed


def test_command_refuses_to_overwrite_its_input(tmp_path, capsys):
    source = tmp_path / "export.csv"
    shutil.copyfile(FIXTURES / "control_tidy.csv", source)
    original = source.read_bytes()

    assert layout_skeleton.main([str(source), "-o", str(source)]) == 2

    assert source.read_bytes() == original
    assert "overwrite" in capsys.readouterr().err


def test_preamble_text_holding_a_digit_is_never_kept_as_a_key():
    data = (
        "Started 2026-11-01 08:00\nBatch B-117: Lot 4\nOperator: Test\nB-117,Lab\n"
        "Time (h),Temp\n0,37\n1,37.5\n"
    ).encode()

    skeleton = layout_skeleton.skeletonize(data, seed=0)
    preamble = skeleton.data.decode().splitlines()[:4]

    assert not {"2026", "08", "117", "B-117"} & set(re.findall(r"[\w-]+", "\n".join(preamble)))
    assert preamble[2].startswith("Operator: ")
    assert [text for role, text in skeleton.report.kept if role == "preamble key"] == ["Operator"]


def _unlisted_survivors(
    data: bytes, encoding: str, delimiter: str, seed: int = 0, mask_headers: bool = False
) -> tuple[set[str], list[list[str]]]:
    skeleton = layout_skeleton.skeletonize(data, mask_headers=mask_headers, seed=seed)
    listed = {text for _, text in skeleton.report.kept}
    before = list(csv.reader(data.decode(encoding).splitlines(), delimiter=delimiter))
    after = list(csv.reader(skeleton.data.decode(encoding).splitlines(), delimiter=delimiter))
    values = {cell for row in before for cell in row if any(c.isalnum() for c in cell)}
    return (values - listed) & _visible(after), after


@pytest.mark.parametrize("seed", SEEDS)
def test_a_crowded_text_column_never_keeps_an_input_code(seed):
    letters = "abcdefghijklmnopqrstuvwxyz"
    codes = [*letters, *(a + b for a in letters for b in letters)]
    data = ("Time,Sample\n" + "".join(f"0,{code}\n" for code in codes)).encode()

    survivors, after = _unlisted_survivors(data, "utf-8", ",", seed)

    assert not survivors
    assert len({row[1] for row in after[1:]}) == len(codes)


@pytest.mark.parametrize("seed", SEEDS)
def test_a_placeholder_changes_every_letter_and_digit(seed):
    tokens = [f"B{n:02d}x" for n in range(40)]
    data = ("Time,Sample\n" + "".join(f"0,{token}\n" for token in tokens)).encode()

    skeleton = layout_skeleton.skeletonize(data, seed=seed)
    outputs = [line.split(",")[1] for line in skeleton.data.decode().splitlines()[1:]]

    for token, output in zip(tokens, outputs, strict=True):
        assert all(old != new for old, new in zip(token, output, strict=False))


def test_a_ragged_semicolon_file_is_split_on_semicolons():
    data = b"Time;Vessel;Value\n0;Atlas;37,5\n1;Atlas;38,2;extra\n2;Atlas;39,2;extra;more\n"

    survivors, after = _unlisted_survivors(data, "utf-8", ";")

    assert not survivors
    assert [len(row) for row in after] == [3, 3, 4, 5]


def test_a_preamble_with_semicolons_does_not_steal_the_delimiter():
    data = (
        b"Operator: Smith; Alice\nProject: Falcon; East\nInstrument: Controller; Alpha\n"
        b'"Time","Temp"\n"0","37"\n"1","38"\n'
    )

    text = layout_skeleton.skeletonize(data, seed=0).data.decode()

    words = set(re.findall(r"\w+", text))
    assert not {"Smith", "Alice", "Falcon", "East", "Controller", "Alpha"} & words
    assert text.splitlines()[3] == '"Time","Temp"'
    assert [len(row) for row in csv.reader(text.splitlines())][3:] == [2, 2, 2]
    assert not _unlisted_survivors(data, "utf-8", ",")[0]


def test_utf16_without_a_bom_is_read_as_utf16():
    data = "Time\tVessel\n0\tĀ\n1\tĀ\n".encode("utf-16-le")

    survivors, after = _unlisted_survivors(data, "utf-16-le", "\t")

    assert not survivors
    assert after[0] == ["Time", "Vessel"]
    assert [len(row) for row in after] == [2, 2, 2]


def test_a_file_that_still_holds_nul_characters_is_refused(tmp_path, capsys):
    source = tmp_path / "export.csv"
    source.write_bytes(b"Time,Vessel\x00\n0,1\n")

    assert layout_skeleton.main([str(source)]) == 2

    assert not (tmp_path / "export.skeleton.csv").exists()
    assert "UTF-8" in capsys.readouterr().err


def test_vulgar_fractions_are_replaced_by_digits():
    data = b"Time,Volume\n0,\xbd\n1,\xbc\n"

    survivors, after = _unlisted_survivors(data, "cp1252", ",")

    assert not survivors
    assert all(row[1].isdigit() for row in after[1:])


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


def test_a_footer_is_not_taken_for_the_header():
    data = b"Vessel,Time,Temp\nAtlas,0,37\nAtlas,1,38\nOperator,Alice,\nElapsed,12,\n"

    skeleton = layout_skeleton.skeletonize(data, seed=0)
    survivors, after = _unlisted_survivors(data, "utf-8", ",")

    assert after[0] == ["Vessel", "Time", "Temp"]
    assert not survivors
    assert {text for _, text in skeleton.report.kept} == {"Vessel", "Time", "Temp"}


def test_a_sparse_table_row_is_not_taken_for_the_header():
    data = b"Vessel,Time,Temp\nAtlas,0,37\nAtlas,,\nAtlas,1,38\n"

    skeleton = layout_skeleton.skeletonize(data, mask_headers=True, seed=0)
    survivors, after = _unlisted_survivors(data, "utf-8", ",", mask_headers=True)

    assert not survivors
    assert not skeleton.report.kept
    assert [len(row) for row in after] == [3, 3, 3, 3]


def test_numbers_longer_than_the_default_decimal_precision_are_replaced():
    data = (
        b"Time,Sample\n0,123456789012345678901234567890123\n1,123456789012345678901234567890124\n"
    )

    survivors, after = _unlisted_survivors(data, "utf-8", ",")

    assert not survivors
    assert [len(row[1]) for row in after[1:]] == [33, 33]


def test_date_shaped_identifiers_that_name_no_date_are_replaced_as_text():
    data = b"Time,Lot\n0,2026-13-01\n1,2026-14-01\n"

    survivors, after = _unlisted_survivors(data, "utf-8", ",")

    assert not survivors
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[1]) for row in after[1:])


@pytest.mark.parametrize("codec", ["utf-16-le", "utf-16-be"])
def test_utf16_without_a_bom_is_read_in_the_byte_order_that_has_line_breaks(codec):
    note = "一" * 80
    data = f"Time\tNote\tTemp\n0\t{note}\t32\n1\t{note}\t33\n".encode(codec)

    survivors, after = _unlisted_survivors(data, codec, "\t")

    assert not survivors
    assert after[0] == ["Time", "Note", "Temp"]
    assert [len(row) for row in after] == [3, 3, 3]


@pytest.mark.parametrize(
    ("data", "delimiter"),
    [
        (b"Time,Note,Temp\n0,Recipe;11;22;33;44,37\n1,Recipe;11;22;33;44,38\n", ","),
        (
            (
                b'"Time"\t"Note"\t"Temp"\n"0"\t"Recipe;11;22;33;44"\t"37"\n'
                b'"1"\t"Recipe;11;22;33;44"\t"38"\n'
            ),
            "\t",
        ),
        (b"Time|Note|Temp\n0|Recipe,11,22,33,44|37\n1|Recipe,11,22,33,44|38\n", "|"),
    ],
)
def test_digits_inside_text_do_not_choose_the_delimiter(data, delimiter):
    survivors, after = _unlisted_survivors(data, "utf-8", delimiter)

    assert not survivors
    assert after[0] == ["Time", "Note", "Temp"]
    assert [len(row) for row in after] == [3, 3, 3]


def test_the_header_is_the_row_with_the_most_values_below_it():
    data = b"Operator,Alice\nCalibration,1\nCalibration,2\nTime,Temp\n0,37\n"

    skeleton = layout_skeleton.skeletonize(data, seed=0)
    survivors, after = _unlisted_survivors(data, "utf-8", ",")

    assert not survivors
    assert after[0][1] != "Alice"
    assert after[3] == ["Time", "Temp"]
    assert ("header", "Time") in skeleton.report.kept


@pytest.mark.parametrize("preamble", [b"", b"Operator: Alice\n"])
def test_a_header_over_an_index_column_is_kept(preamble):
    data = preamble + b",Temp\n0,37\n1,38\n"

    survivors, after = _unlisted_survivors(data, "utf-8", ",")

    assert not survivors
    assert ["", "Temp"] in after
    if preamble:
        assert after[0][0].startswith("Operator: ")


@pytest.mark.parametrize("year", ["1899-12-30", "2100-01-01"])
def test_timestamps_outside_the_common_years_are_shifted_as_timestamps(year):
    data = f"Time,Temp\n{year}T00:00:00Z,37\n{year}T01:00:00Z,38\n".encode()

    survivors, after = _unlisted_survivors(data, "utf-8", ",")

    assert not survivors
    stamps = [row[0] for row in after[1:]]
    moments = [datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z") for stamp in stamps]
    assert moments[1] - moments[0] == timedelta(hours=1)


def test_a_value_that_would_survive_is_refused_and_nothing_is_written(
    tmp_path, capsys, monkeypatch
):
    source = tmp_path / "export.csv"
    source.write_bytes(b"Time,Vessel\n0,Atlas\n1,Atlas\n")
    monkeypatch.setattr(layout_skeleton.TextColumn, "get", lambda self, token: token)

    assert layout_skeleton.main([str(source)]) == 2

    assert not (tmp_path / "export.skeleton.csv").exists()
    assert "could not be skeletonized safely" in capsys.readouterr().err
