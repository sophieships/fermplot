"""Schema contract for the checked-in CI performance budgets."""

import json
from pathlib import Path

BUDGET_PATH = Path(__file__).resolve().parents[2] / "ci-budgets.json"


def test_budget_file_has_the_expected_shape():
    data = json.loads(BUDGET_PATH.read_text())

    assert data["schema_version"] == 1
    assert data["mode"] in {"report", "enforce"}
    assert data["budgets"], "at least one gate must carry a budget"
    for lane, budget in data["budgets"].items():
        assert set(budget) == {"p50", "p95"}, lane
        assert 0 < budget["p50"] <= budget["p95"], lane


def test_every_public_gate_has_a_budget():
    data = json.loads(BUDGET_PATH.read_text())

    for lane in ("ci", "ci-changed", "ci-backend-unit", "ci-integration", "ci-frontend"):
        assert lane in data["budgets"], lane
