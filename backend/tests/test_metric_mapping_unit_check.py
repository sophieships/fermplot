"""The database ties a metric mapping's unit state to whether it carries a unit (#1790)."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import MetricMapping, Unit
from tests.unit_resolution_support import prepare_ingest_env, seed_mapping

pytestmark = pytest.mark.integration


@pytest.fixture
def grams_per_liter(requires_postgres, monkeypatch, tmp_path):
    prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        return db.query(Unit.id).filter(Unit.symbol == "g/L").scalar()


@pytest.mark.parametrize(
    ("state", "with_unit"),
    [
        ("resolved", False),
        ("absent_default", False),
        ("absent", True),
        ("explicit_unresolved", True),
    ],
)
def test_a_state_that_disagrees_with_the_unit_is_refused(grams_per_liter, state, with_unit):
    unit_id = grams_per_liter if with_unit else None

    with pytest.raises(IntegrityError, match="chk_metric_mappings_unit_resolution_unit"):
        seed_mapping(
            unit_resolution=state, unit_id=unit_id, unit_origin="mapping" if with_unit else None
        )


@pytest.mark.parametrize(
    ("state", "with_unit"),
    [
        ("resolved", True),
        ("absent_default", True),
        ("absent", False),
        ("explicit_unresolved", False),
    ],
)
def test_a_state_that_agrees_with_the_unit_is_stored(grams_per_liter, state, with_unit):
    unit_id = grams_per_liter if with_unit else None

    mapping_id = seed_mapping(
        unit_resolution=state, unit_id=unit_id, unit_origin="mapping" if with_unit else None
    )

    with SessionLocal() as db:
        stored = db.get_one(MetricMapping, mapping_id)
        assert (stored.unit_resolution, stored.unit_id) == (state, unit_id)
