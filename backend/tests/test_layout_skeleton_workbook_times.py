"""The layout skeleton script (scripts/layout_skeleton/) on workbook times and durations."""

import contextlib
import sys
from datetime import time, timedelta
from pathlib import Path

import pytest

from tests.workbook_fixtures import SKELETON_MIDNIGHTS, grid_cells, one_sheet

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/layout_skeleton"))
from skeleton_reading import SkeletonRefused  # noqa: E402
from skeleton_sheet import as_span  # noqa: E402
from skeleton_workbook import skeletonize_workbook  # noqa: E402


@pytest.mark.parametrize("seed", range(400, 440))
def test_a_shifted_date_keeps_no_month_and_day(seed):
    source = one_sheet(
        [["Stamp", "pH"], [SKELETON_MIDNIGHTS[0], 7.0], [SKELETON_MIDNIGHTS[1], 7.1]]
    )

    skeleton = skeletonize_workbook(source, seed=seed)

    _, after = grid_cells(skeleton.data)
    assert {(after[(r, 0)].month, after[(r, 0)].day) for r in (1, 2)} & {(4, 17), (4, 18)} == set()


@pytest.mark.parametrize("seed", range(60))
def test_times_of_day_keep_their_order_across_midnight(seed):
    clocks = [time(21, 45), time(22, 15), time(22, 45), time(23, 15), time(23, 45)]
    source = one_sheet([["Clock", "pH"], *([clock, 7.0] for clock in clocks)])

    skeleton = skeletonize_workbook(source, seed=seed)

    _, after = grid_cells(skeleton.data)
    written = [after[(row, 0)] for row in range(1, 6)]
    assert written == sorted(written)


def test_times_and_durations_of_one_column_keep_their_order():
    times = [time(20), timedelta(hours=21), time(22)]
    source = one_sheet([["Clock", "pH"], *([cell, 7.0] for cell in times)])
    written = []

    for seed in range(80):
        with contextlib.suppress(SkeletonRefused):
            _, after = grid_cells(skeletonize_workbook(source, seed=seed).data)
            written.append([as_span(after[(row, 0)]) for row in (1, 2, 3)])

    assert written
    assert all(spans == sorted(spans) for spans in written)


def test_times_of_day_that_span_the_day_are_refused():
    rows = [["Clock", "pH"], [time(0, 1), 7.0], [], [time(12), 7.1], [time(23, 59), 7.2]]

    with pytest.raises(SkeletonRefused, match="span the day"):
        skeletonize_workbook(one_sheet(rows), seed=0)


def test_a_negative_duration_is_refused():
    source = one_sheet([["Run time", "pH"], [timedelta(hours=-1), 7.0], [timedelta(0), 7.1]])

    with pytest.raises(SkeletonRefused, match="negative duration"):
        skeletonize_workbook(source, seed=0)
