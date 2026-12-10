"""Score the layout proposer against answer profiles: the synthetic layouts and the stress fixtures.

For each answer profile the proposer drafts a profile from the file's bytes. Its settled
fields are compared with the answer's one by one, its questions are answered from the
answer profile, and the answered profile is compared with the answer. A workbook's draft
is first moved to the answer's table as a person would: to another sheet of the drafted
sheet's group, or to a table the table question offers. ``make
proposer-score`` prints a table for each set; it never runs in CI.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

# `python -I` keeps the working and script directories off sys.path; the backend root is
# added by its absolute path instead.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.layout_profile import LayoutProfile, LayoutRefusal, survey_workbook
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, answers, files, render
from scripts.synth_data.run_table import RunTable, read_corpus
from tests.layout_profile_fixtures import (
    OUTCOMES,
    PROTOTYPE,
    Score,
    attempt,
    file_outcome,
    reach,
    score,
    stress_scores,
)

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"
_COUNTED = ("right", "wrong", "open", "asked", "answerable")
# The proposer drafts no series label and no blocks.
UNDRAFTED = frozenset({Layout.VESSELS_SIDE_BY_SIDE, Layout.VESSEL_BLOCKS})


def file_scores(data: bytes, layout: Layout, profiles: list[LayoutProfile]) -> list[Score]:
    """Return the score of each answer profile of one file written in a layout."""
    if layout not in WORKBOOK_LAYOUTS:
        proposal = attempt(data)
        return [score(proposal, profile) for profile in profiles]
    try:
        survey = survey_workbook(data)
    except LayoutRefusal as refusal:
        return [score(refusal, profile) for profile in profiles]
    return [score(reach(data, survey, profile)[1], profile) for profile in profiles]


def scores_for_layout(runs: list[RunTable], layout: Layout) -> list[Score]:
    """Score every answer profile in the corpus for one layout."""
    scores: list[Score] = []
    for held in files(runs, layout):
        profiles = [key.profile for key in answers(held, layout)]
        scores.extend(file_scores(render(held, layout), layout, profiles))
    return scores


def layout_scores() -> dict[str, list[Score]]:
    """Return the score of every answer profile of every preview-corpus file, by layout."""
    runs = read_corpus(PREVIEW_DIR)
    return {
        layout.value: scores_for_layout(runs, layout)
        for layout in Layout
        if layout not in UNDRAFTED
    }


def _row(label: str, scores: list[Score], *extra: str) -> str:
    outcomes = Counter(s.outcome for s in scores)
    counts = [str(outcomes[outcome]) for outcome in OUTCOMES]
    totals = [str(sum(getattr(s, name) for s in scores)) for name in _COUNTED]
    return "| " + " | ".join([label, str(len(scores)), *counts, *totals, *extra]) + " |"


def main() -> int:
    """Print the layout and stress fixture tables; exit 1 if any answer profile is missed."""
    columns = "| Answers | Right | Answered | Flagged | Missed | Silent | Fields right "
    columns += "| Fields wrong | Fields open | Questions | Answerable |"
    print("| Layout " + columns)
    print("| --- " + "| ---: " * 11 + "|")
    layouts = layout_scores()
    for layout, scores in layouts.items():
        print(_row(layout, scores))
    print()
    print("| Fixture " + columns + " Proposer | Prototype |")
    print("| --- " + "| ---: " * 11 + "| --- | --- |")
    stress = stress_scores()
    for name, scores in stress.items():
        print(_row(name, scores, file_outcome(scores), PROTOTYPE[name]))
    ours = Counter(file_outcome(scores) for scores in stress.values())
    theirs = Counter(PROTOTYPE.values())
    print()
    print("| Fixtures | " + " | ".join(OUTCOMES) + " |")
    print("| --- " + "| ---: " * len(OUTCOMES) + "|")
    print("| Proposer | " + " | ".join(str(ours[o]) for o in OUTCOMES) + " |")
    print("| Prototype | " + " | ".join(str(theirs[o]) for o in OUTCOMES) + " |")
    every = [s for group in (*layouts.values(), *stress.values()) for s in group]
    return 1 if any(s.outcome in ("missed", "silent") for s in every) else 0


if __name__ == "__main__":
    raise SystemExit(main())
