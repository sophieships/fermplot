"""A bottle's mass is stored as a bottle mass, never read as a delivered counter (#2510)."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementType
from app.schemas.balance_roles import MetricIdentity, balance_role_problems
from app.schemas.balance_specs import ScientificSpecV2
from app.services.reactor_balance import species_balance
from app.services.reactor_record import MeasuredVolume, ReactorRecord, Series, VolumeReading
from app.services.reactor_refusals import Refusal
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    curated_codes,
    ingest,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

FALLING = "Time (h),{header} (kg),pH\n0,1.000,7.0\n1,0.990,7.0\n2,0.980,7.0\n"


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(
        {
            "base_weight": "kg",
            "base_bottle_mass": "kg",
            "vessel_volume": "L",
            "ammonia_conc": "g/L",
            "ph": "pH",
        }
    )
    return api_key


def _stored_kg(run_id: str, code: str) -> Series:
    with SessionLocal() as db:
        rows = db.execute(
            select(Measurement.time_hours, Measurement.value_numeric)
            .join(MeasurementType, MeasurementType.id == Measurement.measurement_type_id)
            .where(Measurement.run_id == UUID(run_id), MeasurementType.code == code)
            .order_by(Measurement.time_hours)
        ).all()
    return Series([time for time, _ in rows], [kilograms for _, kilograms in rows])


def _delivered_by(code: str, concentration: str = "ammonia_conc") -> dict[str, str]:
    with SessionLocal() as db:
        metrics = {
            metric.code: metric
            for metric in db.scalars(
                select(MeasurementType).where(
                    MeasurementType.code.in_(("vessel_volume", concentration, code))
                )
            )
        }
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {
                role: {"metric_id": str(metrics[metric].id), "source_kind": "measurements"}
                for role, metric in (
                    ("volume", "vessel_volume"),
                    ("concentration", concentration),
                    ("delivered", code),
                )
            },
            "calculation": {
                "method": "net_formation:v1",
                "parameters": {"max_bracket_gap_hours": 1},
            },
        }
    )
    identities = {
        metric.id: MetricIdentity(metric.quantity_kind, metric.species)
        for metric in metrics.values()
    }
    return balance_role_problems(spec, identities)


def test_a_falling_bottle_under_base_weight_is_stored(ingest_env, client):
    run_id = create_run("falling-base-weight")
    ingest(client, ingest_env, "base.csv", FALLING.format(header="Base Weight"), run_id)

    assert curated_codes(run_id) == {"base_weight", "ph"}
    assert _stored_kg(run_id, "base_weight").values == pytest.approx([1.0, 0.99, 0.98])
    assert _delivered_by("base_weight") == {
        "delivered": "needs a cumulative_amount_delivered metric, not cumulative_mass_delivered"
    }


def test_a_falling_bottle_under_base_bottle_mass_is_stored_and_no_balance_reads_it(
    ingest_env, client
):
    run_id = create_run("falling-base-bottle")
    ingest(client, ingest_env, "bottle.csv", FALLING.format(header="Base Bottle"), run_id)

    assert curated_codes(run_id) == {"base_bottle_mass", "ph"}
    assert _stored_kg(run_id, "base_bottle_mass").values == pytest.approx([1.0, 0.99, 0.98])
    assert _delivered_by("base_bottle_mass") == {
        "delivered": "needs a cumulative_amount_delivered metric, not bottle_mass"
    }
    assert _delivered_by("glucose_delivered", concentration="glucose") == {}


def test_a_falling_bottle_under_base_weight_is_refused_as_a_decreasing_counter(ingest_env, client):
    run_id = create_run("falling-base-weight")
    ingest(client, ingest_env, "base.csv", FALLING.format(header="Base Weight"), run_id)

    stored = _stored_kg(run_id, "base_weight")
    assert stored.values == pytest.approx([1.0, 0.99, 0.98])
    record = ReactorRecord(
        volume=MeasuredVolume(Series(stored.times_hours, [1.0] * 3), VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={"ammonia": Series(stored.times_hours, [0.0] * 3)},
        delivered_g={
            "ammonia": Series(stored.times_hours, [1000 * value for value in stored.values])
        },
    )

    refusal = species_balance(record, "ammonia", 0, 2, max_bracket_gap_hours=1)
    assert isinstance(refusal, Refusal)
    assert (refusal.reason, refusal.channel, refusal.species, refusal.time_hours) == (
        "decreasing_counter",
        "delivered",
        "ammonia",
        0.0,
    )
