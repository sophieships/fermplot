"""Grams, milliliters and millimoles through the real upload and worker path (#156)."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import Unit
from tests.unit_resolution_support import (
    adopt_default_units,
    channel_rows,
    create_run,
    curated_codes,
    ingest,
    mapping_for,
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


VOLUME_HEADERS = ["Vessel Volume [mL]", "Vessel Volume (ml)"]


def test_grams_and_milliliters_are_stored_in_the_metric_unit(ingest_env, client):
    for volume in VOLUME_HEADERS:
        run_id = create_run("amount-units-run")
        detail = ingest(
            client,
            ingest_env,
            "amounts.csv",
            f"Time (h),Base Weight (g),{volume}\n0,250,4.3\n1,500,1500\n",
            run_id,
        )
        assert detail["status"] == "completed", detail

        base = channel_rows(run_id, "Base Weight (g)")[0]
        assert base.source_value is not None
        assert (base.unit_resolution, base.value[0], base.source_value[0]) == (
            "resolved",
            0.25,
            250.0,
        )
        evidence = unit_evidence(base)
        assert (_symbol(evidence["source_unit_id"]), _symbol(evidence["effective_unit_id"])) == (
            "g",
            "kg",
        )
        assert stored_unit_values(run_id, "base_weight") == ({"kg"}, [0.25, 0.5])
        assert stored_unit_values(run_id, "vessel_volume") == ({"L"}, [0.0043, 1.5])


def test_millimoles_on_a_mass_metric_need_mapping_review(ingest_env, client):
    run_id = create_run("amount-mmol-run")
    detail = ingest(
        client,
        ingest_env,
        "mmol.csv",
        "Time (h),Glucose Delivered (mmol)\n0,12\n",
        run_id,
    )

    (source,) = channel_rows(run_id, "Glucose Delivered (mmol)")
    assert source.measurement_type_id is None and source.value == [12]
    assert "glucose_delivered" not in curated_codes(run_id)
    mapping = mapping_for(run_id, "Glucose Delivered (mmol)")
    assert mapping.measurement_type_id is None
    assert mapping.unit_symbol_raw == "mmol"
    assert detail["result"]["resolution_status"]["ambiguous"] == {
        "Glucose Delivered (mmol)": {"selected": "", "candidates": ["glucose_delivered"]}
    }
