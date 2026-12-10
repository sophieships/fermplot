"""The layout proposer drafts every layout's answer profile, or asks what gives it."""

import pytest

from scripts.proposer_score import UNDRAFTED, scores_for_layout
from scripts.synth_data.layouts import Layout
from scripts.synth_data.run_table import RunTable
from tests.synth_layout_fixtures import preview as preview

pytestmark = pytest.mark.synth


@pytest.mark.parametrize(
    "layout",
    [layout for layout in Layout if layout not in UNDRAFTED],
    ids=lambda layout: layout.value,
)
def test_every_answer_profile_is_drafted_or_answered(
    layout: Layout, preview: list[RunTable]
) -> None:
    """Each answer profile is drafted with no question, or the questions' answers give it."""
    outcomes = [score.outcome for score in scores_for_layout(preview, layout)]

    assert outcomes
    assert set(outcomes) <= {"right", "answered"}
