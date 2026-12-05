"""Grams, milliliters and millimoles through the real upload and worker path (#156)."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import Unit
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    curated_codes,
    ingest,
    normalized_rows,
    prepare_ingest_env,
    stored_unit_values,
    unit_evidence,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units({"base_weight": "kg", "vessel_volume": "L", "glucose_delivered": "kg"})
    return api_key


def _symbol(unit_id) -> str:
    with SessionLocal() as db:
        unit = db.get(Unit, unit_id)
    assert unit is not None
    return unit.symbol


@pytest.mark.parametrize("volume", ["Vessel Volume [mL]", "Vessel Volume (ml)"])
def test_grams_and_milliliters_are_stored_in_the_metric_unit(ingest_env, client, volume):
    run_id = create_run("amount-units-run")
    detail = ingest(
        client,
        ingest_env,
        "amounts.csv",
        f"Time (h),Base Weight (g),{volume}\n0,250,4.3\n1,500,1500\n",
        run_id,
    )
    assert detail["status"] == "completed", detail

    base = normalized_rows(run_id, "Base Weight (g)")[0]
    assert (base.unit_resolution, base.value_numeric, base.original_value) == (
        "resolved",
        0.25,
        250.0,
    )
    evidence = unit_evidence(base)
    assert (_symbol(evidence["source_unit_id"]), _symbol(evidence["effective_unit_id"])) == (
        "g",
        "kg",
    )
    assert base.norm_metadata is not None
    assert base.norm_metadata["conversion_rule"] == "g[1/1000,0]>kg|kg"
    assert stored_unit_values(run_id, "base_weight") == ({"kg"}, [0.25, 0.5])
    assert stored_unit_values(run_id, "vessel_volume") == ({"L"}, [0.0043, 1.5])


def test_millimoles_on_a_mass_metric_wait_at_unit_review(ingest_env, client):
    run_id = create_run("amount-mmol-run")
    detail = ingest(
        client,
        ingest_env,
        "mmol.csv",
        "Time (h),Glucose Delivered (mmol)\n0,12\n",
        run_id,
    )

    row = normalized_rows(run_id, "Glucose Delivered (mmol)")[0]
    assert (row.unit_resolution, row.value_numeric) == ("incompatible", 12.0)
    assert row.norm_metadata is not None
    assert row.norm_metadata["source_unit_symbol"] == "mmol"
    assert "conversion_rule" not in row.norm_metadata
    assert "glucose_delivered" not in curated_codes(run_id)
    assert detail["step_details"]["normalize"]["unresolved_units"]["columns"] == [
        {
            "column_name": "Glucose Delivered (mmol)",
            "unit_symbol": "mmol",
            "row_count": 1,
            "reason": "incompatible",
        }
    ]
