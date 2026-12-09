"""Run formation and zero declarations through stored run data and workspace commands."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.withdrawal_kinds import WithdrawalKind
from app.models.domain import (
    AssayResult,
    AuditLog,
    MeasurementType,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.services.balance.kernel.balance import species_balance
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.gas import gas_totals_from_totals
from app.services.balance.kernel.gas_record import ControllerTotal, GasTotals, Sign
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Refusal
from app.services.balance.run_facts.facts import apply_run_facts, read_run_facts
from app.services.sample_writes import create_sample
from tests.response_fixtures import _experiment_with_runs
from tests.response_fixtures import responses as responses
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration

ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
ZERO = {"species": "product", "reason": "The medium and inoculum contained no product."}


@pytest.fixture
def formation_run(responses):
    client, engine, *_ = responses
    _, (run_id,), _ = _experiment_with_runs(client, engine, runs=1)
    return _start_run(client, engine, run_id)


def _start_run(client, engine, run_id):
    origin = client.patch(
        f"/api/runs/{run_id}", json={"origin_ts_utc": ORIGIN.isoformat()}, headers=keyed({})
    )
    assert origin.status_code == 200, origin.text
    with Session(engine) as db:
        db.add(
            RunEvent(
                run_id=run_id,
                event_type="inoculation",
                event_ts_utc=ORIGIN + timedelta(hours=1),
            )
        )
        volume_id = db.scalar(
            select(MeasurementType.id).where(MeasurementType.code == "vessel_volume")
        )
        db.commit()
    declared = client.put(
        f"/api/runs/{run_id}/volume-source",
        json={"source": "measured", "metric_id": str(volume_id), "reading": "ungassed_volume"},
        headers=keyed({}),
    )
    assert declared.status_code == 200, declared.text
    return run_id, volume_id


def _assays(engine, run_id, species, readings):
    ids = {}
    with Session(engine) as db:
        metric = db.scalars(
            select(MeasurementType)
            .where(
                MeasurementType.species == species, MeasurementType.quantity_kind == "concentration"
            )
            .order_by(MeasurementType.code)
        ).first()
        unit = db.scalars(select(Unit).where(Unit.symbol == "g/L")).one()
        assert metric is not None
        for hours_after_inoculation, concentration in readings:
            time = hours_after_inoculation + 1
            sample = create_sample(
                db,
                run_id=run_id,
                run_origin=ORIGIN,
                sample_code=f"Draw at {time:g}",
                sample_time_hours=time,
                withdrawal_kind=(
                    WithdrawalKind.FINAL_HARVEST
                    if hours_after_inoculation == 30
                    else WithdrawalKind.ANALYTICAL_SAMPLE
                ),
                volume_ml=2400 if hours_after_inoculation == 30 else 1,
            )
            assay = AssayResult(
                sample_id=sample.id,
                run_id=run_id,
                measurement_type_id=metric.id,
                measurement_type_version=metric.current_version,
                unit_id=unit.id,
                canonical_unit_id=unit.id,
                value_numeric=concentration,
                canonical_value_numeric=concentration,
            )
            db.add(assay)
            db.flush()
            ids[hours_after_inoculation] = str(assay.id)
        db.commit()
    return ids


def _formation(
    engine,
    run,
    *,
    species="product",
    delivered=(),
    charges=(),
    sampled=0,
    channels=None,
    gas_totals=None,
):
    run_id, volume_id = run
    with Session(engine) as db:
        assays = db.execute(
            select(Sample.sample_time_hours, AssayResult.canonical_value_numeric, AssayResult.id)
            .join(AssayResult, AssayResult.sample_id == Sample.id)
            .where(Sample.run_id == run_id)
            .order_by(Sample.sample_time_hours)
        ).all()
        record = apply_run_facts(
            ReactorRecord(
                volume=None,
                concentrations_g_per_l={
                    species: Series.from_points((time, grams) for time, grams, _ in assays),
                },
                delivered_g={species: delivered},
                charges_g={species: charges},
                sampled_volume_l=Series([1, 1.5, 31], [0, 0, sampled]),
            ),
            read_run_facts(db, run_id),
            channels
            if channels is not None
            else {volume_id: Series([1, 1.5, 31, 32], [2.0, 2.1, 2.4, 3.0])},
            assay_origins={species: {time: str(assay_id) for time, _, assay_id in assays}},
            gas_totals=gas_totals,
            max_bracket_gap_hours=31,
        )
    assert isinstance(record, ReactorRecord), record
    return species_balance(record, species, 0, 33, max_bracket_gap_hours=31)


def test_run_formation_uses_corrected_rebuilt_volume_and_the_run_broth_density(
    responses, formation_run
):
    client, engine, *_ = responses
    run_id, volume_id = formation_run
    declared = client.put(
        f"/api/runs/{run_id}/volume-source",
        json={
            "source": "reconstructed",
            "metric_id": str(volume_id),
            "gas_and_evaporation": "not_counted",
            "evaporation": {"form": "constant", "g_per_h": 1.5, "source": "Condensate trap"},
        },
        headers=keyed({}),
    )
    assert declared.status_code == 200, declared.text
    with Session(engine) as db:
        density_id = db.scalars(
            select(MeasurementType.id).where(MeasurementType.code == "broth_density")
        ).one()
    _assays(engine, run_id, "product", [(0, 0.6), (9, 12)])
    totals = gas_totals_from_totals(
        ControllerTotal(Series([1, 10], [0.0, 45.0]), Sign.AS_NAMED),
        ControllerTotal(Series([1, 10], [0.0, 60.0]), Sign.AS_NAMED),
    )
    assert isinstance(totals, GasTotals)

    result = _formation(
        engine,
        formation_run,
        channels={
            volume_id: Series([1, 10], [2.5, 2.5]),
            density_id: Series([1, 10], [1030, 1030]),
        },
        gas_totals=totals,
    )

    assert isinstance(result, SpeciesBalance), result
    assert result.start_amount_g == pytest.approx(1.499126214)
    assert result.end_amount_g == pytest.approx(29.650485437)
    assert result.net_formation_g == pytest.approx(28.151359223)
    assert result.volume_warning is None


@pytest.mark.core
@pytest.mark.parametrize("offset", [0, 0.5, 4])
def test_formation_uses_the_opening_assay_and_its_volume(responses, formation_run, offset):
    _, engine, *_ = responses
    run_id, _ = formation_run
    assays = _assays(engine, run_id, "product", [(offset, 0.6), (30, 12), (31, 13)])
    result = _formation(engine, formation_run)
    assert isinstance(result, SpeciesBalance), result
    assert result.end_amount_g == pytest.approx(28.8)
    assert result.end_hours == 31
    opening_volume = {0: 2, 0.5: 2.1, 4: 2.1 + 0.3 * 3.5 / 29.5}[offset]
    assert result.start_amount_g == pytest.approx(0.6 * opening_volume)
    assert result.net_formation_g == pytest.approx(28.8 - 0.6 * opening_volume)
    if offset == 0.5:
        assert result.net_formation_g == pytest.approx(27.54)
    evidence = result.opening_amount
    assert evidence.source == "measured"
    assert (evidence.assay_origin, evidence.distance_hours) == (assays[offset], offset)
    assert (evidence.rule_id, evidence.rule_version) == ("opening_assay_window", 1)


@pytest.mark.parametrize("early_assay", [False, True], ids=["declared-zero", "measured-overrides"])
def test_declared_zero_is_used_only_without_an_opening_assay(responses, formation_run, early_assay):
    client, engine, actor, _ = responses
    run_id, _ = formation_run
    path = f"/api/runs/{run_id}/opening-amounts"
    declared = client.put(path, json=ZERO, headers=keyed({}))
    assert declared.status_code == 200, declared.text
    (declaration,) = client.get(path).json()
    assert declaration["actor_name"] == actor.display_name
    _assays(engine, run_id, "product", ([(0.5, 0.6)] if early_assay else []) + [(30, 12)])

    result = _formation(engine, formation_run)
    assert isinstance(result, SpeciesBalance), result
    evidence = result.opening_amount
    assert result.net_formation_g == pytest.approx(27.54 if early_assay else 28.8)
    if early_assay:
        assert evidence.source == "measured"
        retained = evidence.overridden_declaration
    else:
        assert evidence.source == "declared_zero"
        retained = evidence.declaration
    assert retained.model_dump(mode="json") == declaration


@pytest.mark.parametrize("late_assay", [False, True], ids=["no-opening-assay", "five-hours"])
def test_formation_refuses_to_treat_a_late_assay_as_the_opening(
    responses, formation_run, late_assay
):
    client, engine, *_ = responses
    run_id, _ = formation_run
    readings = ([(5, 0.6)] if late_assay else []) + [(30, 12)]
    _assays(engine, run_id, "product", readings)
    result = _formation(engine, formation_run)
    assert isinstance(result, Refusal)
    assert (result.reason, result.species, result.run_id) == (
        "opening_amount_missing",
        "product",
        run_id,
    )
    checked = client.get(f"/api/runs/{run_id}/opening-amounts", params={"check_species": "product"})
    assert (checked.status_code, checked.json()) == (
        409,
        {"detail": {"code": "opening_amount_missing", "species": "product"}},
    )


@pytest.mark.core
@pytest.mark.parametrize("count", [0, 1, 2, 3], ids=["none", "untimed", "two", "three"])
def test_formation_requires_a_unique_inoculation_even_with_a_declaration(
    responses, formation_run, count
):
    client, engine, *_ = responses
    run_id, _ = formation_run
    declared = client.put(f"/api/runs/{run_id}/opening-amounts", json=ZERO, headers=keyed({}))
    assert declared.status_code == 200, declared.text
    with Session(engine) as db:
        db.execute(delete(RunEvent).where(RunEvent.run_id == run_id))
        for hour in range(count):
            db.add(
                RunEvent(
                    run_id=run_id,
                    event_type="inoculation",
                    event_ts_utc=None if count == 1 else ORIGIN + timedelta(hours=hour),
                )
            )
        db.commit()
    _assays(engine, run_id, "product", [(30, 12)])
    result = _formation(engine, formation_run)
    assert isinstance(result, Refusal)
    assert (result.reason, result.species, result.run_id, result.inoculation_event_count) == (
        "inoculation_event_missing",
        "product",
        run_id,
        count,
    )
    checked = client.get(f"/api/runs/{run_id}/opening-amounts", params={"check_species": "product"})
    assert (checked.status_code, checked.json()) == (
        409,
        {"detail": {"code": "inoculation_event_missing", "inoculation_event_count": count}},
    )


@pytest.mark.core
@pytest.mark.parametrize("early_assay", [False, True], ids=["missing", "measured"])
def test_removing_opening_declaration_restores_fallback_and_replays(
    responses, formation_run, early_assay
):
    client, engine, *_ = responses
    run, _ = formation_run
    path = f"/api/runs/{run}/opening-amounts"
    declared = client.put(path, headers=keyed({}), json=ZERO)
    assert declared.status_code == 200, declared.text
    (before,) = client.get(path).json()
    revision = int(declared.json()["result"]["data_revision"])
    _assays(engine, run, "product", ([(0.5, 0.6)] if early_assay else []) + [(30, 12)])
    headers = keyed({})
    removed = client.delete(f"{path}/product", headers=headers)
    assert removed.status_code == 200, removed.text
    replay = client.delete(f"{path}/product", headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json() == removed.json()
    assert replay.headers["Command-Replayed"] == "true"
    assert client.get(path).json() == []
    assert int(removed.json()["result"]["data_revision"]) == revision + 1
    with Session(engine) as db:
        assert db.get_one(Run, run).data_revision == revision + 1
        audit = db.scalars(
            select(AuditLog).where(AuditLog.receipt_id == UUID(removed.json()["receipt_id"]))
        ).one()
        assert (audit.action, audit.before_json, audit.after_json) == ("delete", before, None)
    result = _formation(engine, formation_run)
    if early_assay:
        assert isinstance(result, SpeciesBalance)
        assert result.start_amount_g == pytest.approx(1.26)
        assert result.opening_amount.source == "measured"
        assert result.opening_amount.overridden_declaration is None
        checked = client.get(path, params={"check_species": "product"})
        assert (checked.status_code, checked.json()) == (200, [])
    else:
        assert isinstance(result, Refusal)
        assert result.reason == "opening_amount_missing"


@pytest.mark.core
def test_experiment_removal_advances_only_affected_runs_and_restores_fallback(responses):
    client, engine, *_ = responses
    experiment, runs, unrelated = _experiment_with_runs(client, engine, runs=3)
    formation = [_start_run(client, engine, run) for run in runs]
    path = f"/api/experiments/{experiment}/opening-amounts"
    declared = client.put(path, headers=keyed({}), json=ZERO)
    assert declared.status_code == 200, declared.text
    for run in runs:
        _assays(engine, run, "product", [(30, 12)])
    assert isinstance(_formation(engine, formation[0]), SpeciesBalance)
    absent = client.delete(f"/api/runs/{runs[0]}/opening-amounts/product", headers=keyed({}))
    assert absent.status_code == 200, absent.text
    with Session(engine) as db:
        before = {run: db.get_one(Run, run).data_revision for run in [*runs, unrelated]}
    headers = keyed({})
    removed = client.delete(f"{path}/product", headers=headers)
    assert removed.status_code == 200, removed.text
    replay = client.delete(f"{path}/product", headers=headers)
    assert replay.json() == removed.json()
    assert replay.headers["Command-Replayed"] == "true"
    with Session(engine) as db:
        assert {run: db.get_one(Run, run).data_revision for run in before} == {
            run: revision + (run in runs[1:]) for run, revision in before.items()
        }
        audits = db.scalars(
            select(AuditLog).where(AuditLog.receipt_id == UUID(removed.json()["receipt_id"]))
        ).all()
        assert {audit.target_id for audit in audits} == set(map(str, runs[1:]))
        assert all(
            audit.before_json is not None and audit.before_json["reason"] == ZERO["reason"]
            for audit in audits
        )
    for run in formation:
        result = _formation(engine, run)
        assert isinstance(result, Refusal)
        assert result.reason == "opening_amount_missing"


@pytest.mark.parametrize("early_assay", [False, True], ids=["supplied-later", "assay-wins"])
def test_substrate_supplied_later_opens_at_zero(responses, formation_run, early_assay):
    client, engine, *_ = responses
    run_id, _ = formation_run
    _assays(engine, run_id, "glucose", ([(0.5, 0.6)] if early_assay else []) + [(30, 1)])
    result = _formation(engine, formation_run, species="glucose", delivered=((4, 10),))
    checked = client.get(f"/api/runs/{run_id}/opening-amounts", params={"check_species": "glucose"})
    assert checked.status_code == 200, checked.text
    assert isinstance(result, SpeciesBalance), result
    assert result.start_amount_g == pytest.approx(1.26 if early_assay else 0)
    assert result.delivered_g == 10
    if early_assay:
        assert result.opening_amount.source == "measured"
    else:
        evidence = result.opening_amount
        assert evidence.source == "supplied_later"
        assert (evidence.time_hours, evidence.first_supply_hours) == (1, 4)
        assert (evidence.rule_id, evidence.rule_version) == ("opening_substrate_supplied_later", 1)


def test_an_initial_charge_prevents_assuming_zero_from_later_supply(responses, formation_run):
    _, engine, *_ = responses
    _assays(engine, formation_run[0], "glucose", [(30, 1)])
    result = _formation(
        engine, formation_run, species="glucose", delivered=((4, 10),), charges=((1, 2),)
    )
    assert isinstance(result, Refusal)
    assert result.reason == "opening_amount_missing"


def test_declared_zero_preserves_sampling_correction(responses, formation_run):
    client, engine, *_ = responses
    run, _ = formation_run
    declared = client.put(f"/api/runs/{run}/opening-amounts", json=ZERO, headers=keyed({}))
    assert declared.status_code == 200, declared.text
    _assays(engine, run, "product", [(30, 12)])
    result = _formation(engine, formation_run, sampled=0.3)
    assert isinstance(result, SpeciesBalance), result
    assert result.withdrawn_g == pytest.approx(1.83)
    assert result.net_formation_g == pytest.approx(30.63)
