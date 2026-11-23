"""Generated runs rendered as twin files of one layout, and a file's draft and matches offline."""

import dataclasses
from datetime import timedelta
from pathlib import Path

import pytest

from app.core.layout_profile.matching import Known, Matches, match
from app.core.layout_profile.proposer import propose_sheet
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.sniff import read_sheet
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, render
from scripts.synth_data.run_table import RunTable, read_corpus

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


@pytest.fixture(scope="module")
def preview() -> list[RunTable]:
    """Return the known values of the committed preview corpus."""
    return read_corpus(PREVIEW_DIR)


def twin(run: RunTable) -> RunTable:
    """Return the run with other readings and a later start, under the same names and times."""
    clocks = tuple(
        dataclasses.replace(
            clock,
            rows=tuple(
                tuple(None if value is None else round(value * 1.07 + 0.013, 6) for value in row)
                for row in clock.rows
            ),
        )
        for clock in run.clocks
    )
    return dataclasses.replace(run, start=run.start + timedelta(days=9, hours=5), clocks=clocks)


def renamed(run: RunTable) -> RunTable:
    """Return the run with its first clock's second metric named ``<name> probe``."""
    clock = run.clocks[0]
    metrics = (clock.metrics[0], f"{clock.metrics[1]} probe", *clock.metrics[2:])
    return dataclasses.replace(
        run, clocks=(dataclasses.replace(clock, metrics=metrics), *run.clocks[1:])
    )


def twin_files(held: list[RunTable], layout: Layout) -> tuple[bytes, bytes]:
    """Return a layout's file of the runs, and the file of their twins."""
    return render(held, layout), render([twin(run) for run in held], layout)


def filename(layout: Layout) -> str:
    """Return a file name a layout's container admits."""
    return "export.xlsx" if layout in WORKBOOK_LAYOUTS else "export.csv"


def matched(data: bytes, layout: Layout, known: list[Known]) -> Matches:
    """Match a file to reviewed layouts with the draft an inspection would give it.

    A delimited file the proposer finds no table in is matched exactly only, as an
    inspection that refuses the draft matches it.
    """
    if layout in WORKBOOK_LAYOUTS:
        survey = survey_workbook(data)
        drafted = propose_workbook(data, survey, None, None)
        return match(data, known, survey=survey, draft=drafted.table, proposal=drafted.proposal)
    try:
        draft = read_sheet(data)
    except LayoutRefusal:
        return match(data, known)
    return match(data, known, draft=draft, proposal=propose_sheet(draft))
