"""The layout proposer drafts every layout's answer profile, or asks what gives it."""

import pytest

from scripts.proposer_score import layout_scores
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout
from tests.layout_profile_fixtures import Score

pytestmark = pytest.mark.synth


@pytest.fixture(scope="module")
def scores() -> dict[str, list[Score]]:
    """Score every answer profile of every preview-corpus file once for the module."""
    return layout_scores()


@pytest.mark.parametrize(
    "layout",
    [layout for layout in Layout if layout not in WORKBOOK_LAYOUTS],
    ids=lambda layout: layout.value,
)
def test_every_answer_profile_is_drafted_or_answered(
    layout: Layout, scores: dict[str, list[Score]]
) -> None:
    """Each answer profile is drafted with no question, or the questions' answers give it."""
    outcomes = [score.outcome for score in scores[layout.value]]

    assert outcomes
    assert set(outcomes) <= {"right", "answered"}
