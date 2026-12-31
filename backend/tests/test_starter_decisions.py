"""Check seed coverage in the unit lane even when no integration files are selected."""

import json

from app.db.seeds.metrics import get_metrics
from app.db.seeds.starter import STARTER


def test_every_seed_has_an_explicit_calculation_decision():
    decisions = json.loads(STARTER.read_text())
    assert {m["code"] for m in get_metrics()} <= decisions["metrics"].keys()
