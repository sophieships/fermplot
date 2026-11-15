"""Score the layout proposer against answer profiles: the synthetic layouts and the stress fixtures.

For each answer profile the proposer drafts a profile from the file's bytes. Its settled
fields are compared with the answer's one by one, its questions are answered from the
answer profile, and the answered profile is compared with the answer. ``make
proposer-score`` prints a table for each set; it never runs in CI.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

# `python -I` keeps the working and script directories off sys.path; the backend root is
# added by its absolute path instead.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, answers, files, render
from scripts.synth_data.run_table import read_corpus
from tests.layout_profile_fixtures import (
    OUTCOMES,
    PROTOTYPE,
    Score,
    attempt,
    file_outcome,
    score,
    stress_scores,
)

PREVIEW_DIR = Path(__file__).resolve().parents[1] / "sample-data" / "v3" / "company_history_preview"
_COUNTED = ("right", "wrong", "open", "asked", "answerable")
# The proposer reads no workbook and drafts no series label.
UNDRAFTED = WORKBOOK_LAYOUTS | {Layout.VESSELS_SIDE_BY_SIDE}


def layout_scores() -> dict[str, list[Score]]:
    """Return the score of every answer profile of every preview-corpus delimited file."""
    runs = read_corpus(PREVIEW_DIR)
    scores: dict[str, list[Score]] = {}
    for layout in (layout for layout in Layout if layout not in UNDRAFTED):
        for held in files(runs, layout):
            proposal = attempt(render(held, layout))
            for key in answers(held, layout):
                scores.setdefault(layout.value, []).append(score(proposal, key.profile))
    return scores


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
