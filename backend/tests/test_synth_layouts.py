"""Every layout a generated run is rendered in reads back, under its answer profile, to the run."""

from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from app.core.layout_profile.executor import execute
from scripts.synth_data.layouts import Answer, Layout, Reading, answers, files, render
from scripts.synth_data.models import SyntheticRunManifest
from scripts.synth_data.run_table import TEMPERATURE, RunTable, read_corpus

pytestmark = pytest.mark.synth

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"


@pytest.fixture(scope="module")
def preview() -> list[RunTable]:
    """Return the known values of the committed preview corpus."""
    return read_corpus(PREVIEW_DIR)


def _read(data: bytes, answer: Answer) -> Counter[Reading]:
    result = execute(data, answer.profile, timezone=answer.timezone)
    assert result["success"], (answer.run.name, result.get("error_code"), result.get("error"))
    return Counter(
        (
            record["column_name"],
            record["unit_raw"],
            record["time_hours"] if record["ts_utc"] is None else record["ts_utc"],
            record["value_numeric"],
        )
        for record in result["raw_records"]
    )


@pytest.mark.parametrize("layout", list(Layout))
def test_layout_reads_back_to_the_runs_known_values(
    preview: list[RunTable], layout: Layout
) -> None:
    """The answer profile reads every preview run back to its values, units and times."""
    for held in files(preview, layout):
        data = render(held, layout)
        for answer in answers(held, layout):
            assert _read(data, answer) == answer.readings(), (layout, answer.run.name)


def test_stacked_files_hold_every_run_and_share_files_between_vessels(
    preview: list[RunTable],
) -> None:
    """Every preview run is written once, and some stacked file holds several vessels."""
    stacks = files(preview, Layout.STACKED)
    assert sorted(run.name for held in stacks for run in held) == sorted(r.name for r in preview)
    assert any(len(held) > 1 for held in stacks)


def test_tidy_layout_writes_the_generators_csv(preview: list[RunTable]) -> None:
    """The tidy layout is the generator's own upload CSV, byte for byte."""
    lines = (PREVIEW_DIR / "manifest.jsonl").read_text().splitlines()
    entries = [SyntheticRunManifest.model_validate_json(line) for line in lines if line.strip()]
    for run, entry in zip(preview, entries, strict=True):
        assert render([run], Layout.TIDY) == (PREVIEW_DIR / entry.csv_path).read_bytes()


def test_a_setpoint_read_as_the_measurement_does_not_match(preview: list[RunTable]) -> None:
    """Expecting the temperature setpoint under ``.PV`` and the reading under ``.SP`` fails."""
    run = preview[0]
    (answer,) = answers([run], Layout.VENDOR)
    swapped = tuple(
        replace(channel, setpoint=not channel.setpoint)
        if channel.metric == TEMPERATURE
        else channel
        for channel in answer.channels
    )
    observed = _read(render([run], Layout.VENDOR), answer)
    assert observed == answer.readings()
    assert observed != replace(answer, channels=swapped).readings()


def test_a_file_holds_one_run_unless_it_stacks_vessels(preview: list[RunTable]) -> None:
    """Only the stacked layout writes several runs into one file."""
    with pytest.raises(ValueError, match="only stacked holds several"):
        render(preview[:2], Layout.TIDY)
