"""The declared study lifecycle actions match their committed golden table."""

import json
from pathlib import Path

import pytest

from app.core.experiment_status import EXPERIMENT_ACTIONS

pytestmark = pytest.mark.core

TABLE = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "contracts"
    / "fixtures"
    / "golden"
    / "experiment-actions.json"
)


def test_declared_actions_match_the_committed_table(golden):
    table = {
        action: sorted({move.source for move in moves})
        for action, moves in EXPERIMENT_ACTIONS.items()
    }

    golden(TABLE, json.dumps(table, sort_keys=True, indent=2) + "\n", "golden-openapi")
