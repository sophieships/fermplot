"""The layout skeleton script (scripts/layout_skeleton/) on timestamps and durations.

A shift moves every part of a time value, or the part is listed as kept text.
"""

import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/layout_skeleton"))
import skeleton_cli  # noqa: E402
import skeleton_rewrite  # noqa: E402
from skeleton_reading import SkeletonRefused  # noqa: E402

SEEDS = (0, 1, 2, 3, 4)
SLASHED = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)")


def _times(data: bytes, seed: int = 0) -> tuple[list[str], set[tuple[str, str]]]:
    skeleton = skeleton_rewrite.skeletonize(data, seed=seed)
    rows = skeleton.data.decode().splitlines()[1:]
    return [row.split(",")[0] for row in rows], set(skeleton.report.kept)


def _clock_key(clock: str) -> tuple[float, ...]:
    return tuple(float(part) for part in clock.split(":"))


def test_a_timestamp_offset_is_kept_and_listed():
    data = b"Time,Temp\n2026-11-01T13:00:00+09:00,37\n2026-11-01T14:00:00+09:00,38\n"

    skeleton = skeleton_rewrite.skeletonize(data, seed=0)

    assert skeleton.data.decode().splitlines()[1].split(",")[0].endswith("+09:00")
    assert ("UTC offset", "+09:00") in skeleton.report.kept


@pytest.mark.parametrize("seed", SEEDS)
def test_dates_that_read_both_ways_move_and_still_read_both_ways_in_order(seed):
    data = b"Time,Vessel\n11/1/2026 13:00:00.123456,Atlas\n11/2/2026 14:00:00.654321,Atlas\n"

    stamps, kept = _times(data, seed)

    parts = [SLASHED.fullmatch(stamp).groups() for stamp in stamps]
    for (a, b, _, clock), (old_a, old_b) in zip(parts, (("11", "1"), ("11", "2")), strict=True):
        assert int(a) <= 12 and int(b) <= 12
        assert a != old_a or ("date part", old_a) in kept
        assert b != old_b or ("date part", old_b) in kept
        assert clock.rsplit(".", 1)[1] not in ("123456", "654321")
    for first, second in ((0, 1), (1, 0)):
        early, late = ((int(p[2]), int(p[first]), int(p[second]), _clock_key(p[3])) for p in parts)
        assert early < late


def test_a_time_of_day_that_cannot_move_inside_its_day_is_listed(capsys):
    data = b"Time,Vessel\n11/1/2026 0:00,Atlas\n11/1/2026 23:59,Atlas\n"

    stamps, kept = _times(data)

    assert [stamp.split(" ")[1] for stamp in stamps] == ["0:00", "23:59"]
    assert {("time of day", "0:00"), ("time of day", "23:59")} <= kept
    skeleton_cli.print_report(Path("out.csv"), skeleton_rewrite.skeletonize(data, seed=0).report)
    assert "time of day: 0:00 | 23:59" in capsys.readouterr().out


def test_a_date_part_that_spans_one_to_twelve_is_listed():
    data = b"Time,Vessel\n" + b"".join(b"%d/11/2026 10:00,Atlas\n" % day for day in range(1, 13))

    stamps, kept = _times(data)

    assert [SLASHED.fullmatch(stamp).group(1) for stamp in stamps] == [str(d) for d in range(1, 13)]
    assert {("date part", str(day)) for day in range(1, 13)} <= kept
    assert all(SLASHED.fullmatch(stamp).group(2) != "11" for stamp in stamps)


def test_two_digit_date_parts_keep_two_digits_when_the_file_does_not_show_its_padding():
    data = b"Time,Vessel\n11/10/2026 10:00,Atlas\n12/11/2026 10:00,Atlas\n"

    for seed in SEEDS:
        stamps, _ = _times(data, seed)
        assert all(re.fullmatch(r"1[0-2]/1[0-2]/\d{4} \d{1,2}:\d{2}", stamp) for stamp in stamps)


@pytest.mark.parametrize("seed", SEEDS)
def test_a_duration_shift_held_to_the_hours_width_still_moves_the_fraction(seed):
    data = b"Time,Vessel\n99:58:58.123456,Atlas\n99:58:59.654321,Atlas\n"

    stamps, _ = _times(data, seed)

    assert all(re.fullmatch(r"\d{2}:\d{2}:\d{2}\.\d{6}", stamp) for stamp in stamps)
    assert {stamp.rsplit(".", 1)[1] for stamp in stamps}.isdisjoint({"123456", "654321"})


def test_a_lowercase_meridiem_keeps_its_case_and_an_unmoved_clock_is_listed():
    data = (
        b"Time,Vessel\n10/10/2026 12:00:00.000000 aM,Atlas\n12/12/2026 11:59:59.999999 pM,Atlas\n"
    )

    for seed in SEEDS:
        stamps, kept = _times(data, seed)
        assert [stamp.split(" ", 1)[1] for stamp in stamps] == [
            "12:00:00.000000 aM",
            "11:59:59.999999 pM",
        ]
        assert {
            ("time of day", "12:00:00.000000 aM"),
            ("time of day", "11:59:59.999999 pM"),
        } <= kept


@pytest.mark.parametrize("seed", SEEDS)
def test_both_ways_clocks_of_mixed_precision_keep_their_order(seed):
    data = b"Time,Vessel\n11/1/2026 13:00:00.123999,Atlas\n11/1/2026 13:00:00.124,Atlas\n"

    stamps, kept = _times(data, seed)

    parts = [SLASHED.fullmatch(stamp).groups() for stamp in stamps]
    for first, second in ((0, 1), (1, 0)):
        early, late = ((int(p[2]), int(p[first]), int(p[second]), _clock_key(p[3])) for p in parts)
        assert early < late
    assert ("fraction", "999") in kept


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize(
    ("earlier", "later", "listed"),
    [
        ("2026-11-01 13:00:59", "2026-11-01 13:01", ("seconds", "59")),
        ("2026-11-01 23:00", "2026-11-02", ("time of day", "23:00")),
        ("0:59:59.5", "1:00:00", ("fraction", "5")),
    ],
)
def test_times_of_mixed_precision_keep_their_order(seed, earlier, later, listed):
    data = f"Time,Vessel\n{earlier},Atlas\n{later},Atlas\n".encode()
    key = datetime.fromisoformat if "-" in earlier else _clock_key

    stamps, kept = _times(data, seed)

    assert stamps != [earlier, later]
    assert key(stamps[0]) < key(stamps[1])
    assert listed in kept


def test_a_duration_shift_inside_a_narrow_room_moves_the_seconds_under_some_seed():
    data = b"Time,Vessel\n99:58:57.999999,Atlas\n99:58:58,Atlas\n"

    seconds = {_times(data, seed)[0][0].split(":")[2].split(".")[0] for seed in SEEDS}

    assert seconds - {"57"}


def test_dates_no_shift_can_move_are_refused():
    data = b"Stamp,pH\n0001-01-01,7.0\n9999-12-31,7.1\n"

    with pytest.raises(SkeletonRefused, match="no shift moves every timestamp"):
        skeleton_rewrite.skeletonize(data, seed=0)
