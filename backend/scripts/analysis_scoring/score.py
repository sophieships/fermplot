"""Score the analysis on a corpus directory and exit non-zero when a row breaches.

``python -m scripts.analysis_scoring.score CORPUS_DIR`` from ``backend/``; ``make
analysis-scoring CORPUS=...`` from the repository root. Exit status 0 is every row within
its limits, 1 a breach, 2 a corpus or tolerance file the harness cannot read.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from scripts.analysis_scoring.corpus import CorpusRun, read_corpus
from scripts.analysis_scoring.quantities import QUANTITIES
from scripts.analysis_scoring.scoring import (
    Row,
    RunResult,
    exit_status,
    parse_tolerances,
    render,
    score_rows,
    score_runs,
)
from scripts.synth_data.campaign_factory import build_campaign

TOLERANCES_PATH = Path(__file__).with_name("tolerances.json")


def _preview_corpus(runs: Sequence[CorpusRun]) -> bool:
    if not all("company_history" in run.truth.get("tags", ()) for run in runs):
        return False
    preview = build_campaign("company_history_preview")
    return Counter(run.model_key for run in runs) == Counter(run.recipe for run in preview.runs)


def score_corpus(directory: Path) -> tuple[list[Row], list[RunResult]]:
    """Score every run in ``directory`` against the shipped tolerance file.

    Raises:
        ValueError: the corpus or the tolerance file cannot be read.
    """
    try:
        document = json.loads(TOLERANCES_PATH.read_text())
    except json.JSONDecodeError as error:
        raise ValueError(f"{TOLERANCES_PATH.name}: {error}") from None
    tolerances = parse_tolerances(document, QUANTITIES)
    runs = read_corpus(directory)
    results = score_runs(runs, QUANTITIES)
    return score_rows(results, QUANTITIES, tolerances, preview=_preview_corpus(runs)), results


def main(argv: Sequence[str] | None = None) -> int:
    """Print the scored rows for one corpus directory and return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path, help="directory of *.csv and *.truth.json pairs")
    args = parser.parse_args(argv)
    try:
        rows, results = score_corpus(args.corpus)
    except ValueError as error:
        print(f"analysis scoring: {error}", file=sys.stderr)
        return 2
    print(render(rows, results))
    return exit_status(rows)


if __name__ == "__main__":
    raise SystemExit(main())
