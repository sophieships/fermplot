"""The 2026-10-27 bootstrap plan gives a freshly seeded catalogue the migrated canonical units."""

from pathlib import Path

import pytest

from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType, Unit

PLAN = Path(__file__).resolve().parents[2] / "docs/ops/canonical-unit-plan-20261027.json"
PREVIOUS_PLAN = PLAN.with_name("canonical-unit-plan-20260905.json")


def _adopt(path: Path) -> dict:
    plan = CanonicalUnitPlan.model_validate_json(path.read_text())
    with SessionLocal() as db:
        report = adopt_canonical_units(db, plan, actor="bootstrap plan test", apply=True)
        db.commit()
    return report


@pytest.mark.integration
def test_the_plans_apply_in_bootstrap_order_and_the_second_repeats_as_a_no_op(requires_postgres):
    with SessionLocal() as db:
        seed_metrics(db)

    _adopt(PREVIOUS_PLAN)
    report = _adopt(PLAN)

    assert report["catalog_changes"] == [
        {"code": "airflow_lpm", "unit": "L/min"},
        {"code": "amino_acids", "unit": "g/L"},
        {"code": "amino_acids_delivered", "unit": "kg"},
        {"code": "od_600", "unit": "AU"},
        {"code": "ph", "unit": "pH"},
        {"code": "sampled_volume", "unit": "L"},
    ]
    with SessionLocal() as db:
        defaults = {
            code: symbol
            for code, symbol in db.query(MeasurementType.code, Unit.symbol)
            .join(Unit, Unit.id == MeasurementType.default_unit_id)
            .filter(MeasurementType.code.in_(("ph", "od_600")))
        }
    assert defaults == {"od_600": "AU", "ph": "pH"}
    assert _adopt(PLAN)["catalog_changes"] == []
