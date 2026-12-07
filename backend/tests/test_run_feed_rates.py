"""Rate-fed solutions use the declared run clock and volume in formation balances."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select

from app.db.database import SessionLocal
from app.models.domain import MeasurementType, Run, RunEvent
from app.services.reactor_balance import species_balance
from app.services.reactor_balance_results import SpeciesBalance
from app.services.reactor_record import ReactorRecord, Series
from app.services.reactor_refusals import Refusal
from app.services.run_balance_inputs import apply_run_facts, read_run_facts
from tests.unit_resolution_support import authorize_ingest_api_key, create_run, keyed

pytestmark = pytest.mark.integration

ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
ASSAY = "opening assay"


@pytest.fixture
def feed_run(client, requires_postgres, monkeypatch):
    authorize_ingest_api_key(monkeypatch, "feed-rate", role="scientist")
    run_id = UUID(create_run("Rate-fed run"))
    with SessionLocal() as db:
        db.get_one(Run, run_id).origin_ts_utc = ORIGIN
        db.add(
            RunEvent(
                run_id=run_id,
                event_type="inoculation",
                event_ts_utc=ORIGIN + timedelta(hours=1),
            )
        )
        metrics = dict(
            db.execute(
                select(MeasurementType.code, MeasurementType.id).where(
                    MeasurementType.code.in_(
                        (
                            "feed_delivered",
                            "feed_volume_rate",
                            "feed_volume_rate_per_liter",
                            "feed_mass_rate",
                            "feed_mass_rate_per_liter",
                            "vessel_volume",
                        )
                    )
                )
            )
            .tuples()
            .all()
        )
        db.commit()
    headers = {"X-Api-Key": "feed-rate"}
    declared = client.put(
        f"/api/runs/{run_id}/volume-source",
        json={
            "source": "controller",
            "metric_id": str(metrics["vessel_volume"]),
        },
        headers=keyed(headers),
    )
    assert declared.status_code == 200, declared.text
    return run_id, metrics, headers


def _declare(client, feed_run, code, **fields):
    run_id, metrics, headers = feed_run
    return client.post(
        f"/api/runs/{run_id}/solutions",
        json={"name": "Pump A", "channel_metric_id": str(metrics[code]), "lines": [], **fields},
        headers=keyed(headers),
    )


@pytest.mark.core
@pytest.mark.parametrize(
    ("code", "basis", "rate", "unit", "strength", "delivered", "initial"),
    [
        ("feed_volume_rate_per_liter", "initial_volume", 2, "g/L", 100, 3, 1.5),
        ("feed_volume_rate_per_liter", "current_volume", 2, "g/L", 100, 3.3, None),
        ("feed_volume_rate", "vessel", 3, "g/L", 100, 3, None),
        ("feed_mass_rate", "vessel", 3, "g/kg", 100, 3, None),
        ("feed_mass_rate_per_liter", "current_volume", 2, "g/kg", 100, 3.3, None),
    ],
)
def test_feed_rate_contributes_to_formation(
    client, feed_run, code, basis, rate, unit, strength, delivered, initial
):
    run_id, metrics, headers = feed_run
    declared = _declare(
        client,
        feed_run,
        code,
        rate_basis=basis,
        lines=[{"kind": "species", "species": "glucose", "unit": unit, "value": strength}],
    )
    assert declared.status_code == 201, declared.text
    stored = client.get(f"/api/runs/{run_id}/solutions", headers=headers)
    assert stored.json()["solutions"][0]["declaration"]["rate_basis"] == basis

    with SessionLocal() as db:
        record = apply_run_facts(
            ReactorRecord(None, {"glucose": Series([1, 11], [2, 5])}),
            read_run_facts(db, run_id),
            {
                metrics["vessel_volume"]: Series([0, 1, 11], [1, 1.5, 1.8]),
                metrics[code]: Series([1, 6, 11], [rate, rate, rate]),
            },
            assay_origins={"glucose": {1: ASSAY}},
            max_bracket_gap_hours=10,
        )
    assert isinstance(record, ReactorRecord), record
    result = species_balance(record, "glucose", 0, 11, max_bracket_gap_hours=10)
    assert isinstance(result, SpeciesBalance), result
    assert result.delivered_g == pytest.approx(delivered)
    assert result.net_formation_g == pytest.approx(6 - delivered)
    (evidence,) = result.rate_delivery_evidence
    assert (evidence.solution, evidence.rate_basis, evidence.initial_volume_l) == (
        "Pump A",
        basis,
        initial,
    )


@pytest.mark.parametrize(
    ("code", "fields"),
    [
        ("feed_volume_rate", {}),
        ("feed_delivered", {"rate_basis": "vessel"}),
        ("feed_volume_rate_per_liter", {"rate_basis": "vessel"}),
        ("feed_mass_rate", {"rate_basis": "initial_volume"}),
    ],
)
def test_declaration_refuses_a_missing_or_incompatible_rate_basis(client, feed_run, code, fields):
    result = _declare(client, feed_run, code, **fields)
    assert result.status_code == 422, result.text
    detail = result.json()["detail"]
    assert (detail["code"], detail["field"]) == ("solution_invalid", "rate_basis")
    assert "Pump A" in detail["message"]


def test_a_rate_volume_gap_names_the_feed(client, feed_run):
    run_id, metrics, _ = feed_run
    code = "feed_volume_rate_per_liter"
    declared = _declare(client, feed_run, code, rate_basis="current_volume")
    assert declared.status_code == 201, declared.text

    with SessionLocal() as db:
        result = apply_run_facts(
            ReactorRecord(None, {}),
            read_run_facts(db, run_id),
            {
                metrics["vessel_volume"]: Series([1, 11], [1.5, 1.8]),
                metrics[code]: Series([1, 6, 11], [2, 2, 2]),
            },
            assay_origins={},
            max_bracket_gap_hours=6,
        )
    assert isinstance(result, Refusal)
    assert (result.reason, result.channel, result.solution) == (
        "bracket_too_wide",
        "volume",
        "solutions.Pump A",
    )
    assert (result.segment_start_hours, result.segment_end_hours) == (1, 11)


@pytest.mark.core
def test_rate_per_initial_litre_needs_inoculation_and_names_the_solution(client, feed_run):
    run_id, metrics, _ = feed_run
    code = "feed_volume_rate_per_liter"
    declared = _declare(client, feed_run, code, rate_basis="initial_volume")
    assert declared.status_code == 201, declared.text
    with SessionLocal() as db:
        db.execute(delete(RunEvent).where(RunEvent.run_id == run_id))
        db.commit()
        result = apply_run_facts(
            ReactorRecord(None, {}),
            read_run_facts(db, run_id),
            {metrics[code]: Series([1, 6, 11], [2, 2, 2])},
            assay_origins={},
            max_bracket_gap_hours=6,
        )
    assert isinstance(result, Refusal)
    assert (result.reason, result.run_id, result.solution, result.inoculation_event_count) == (
        "inoculation_event_missing",
        run_id,
        "solutions.Pump A",
        0,
    )
