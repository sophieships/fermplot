import json
from pathlib import Path

from app.db.seeds.metrics import get_metrics


def test_metric_preset_fixture_lists_the_seeded_metric_codes():
    fixture = (
        Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/metric-preset-codes.json"
    )

    assert json.loads(fixture.read_text()) == sorted(metric["code"] for metric in get_metrics())
