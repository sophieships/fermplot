"""The constructed pilot reaches the run through reviewed profiles and lab uploads."""

import csv
import subprocess
import sys
import tomllib
from collections import Counter
from datetime import datetime
from hashlib import sha256
from math import isfinite
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Acquisition, MeasurementType, Run, Sample, Unit
from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import BalanceRole, ScientificSpecV2
from app.schemas.series import AcquisitionRead
from app.services.balance.evaluator.methods import evaluate_balance
from app.services.balance.kernel.balance import species_balances
from app.services.balance.kernel.record import (
    DensitySeries,
    ReactorRecord,
    Series,
    WeightOverDensity,
)
from app.services.balance.kernel.refusals import Refusal
from app.services.balance.run_facts.facts import read_run_facts
from app.services.balance.run_facts.terms import sample_withdrawals
from app.services.retained_records import resolved_window_instance
from app.services.retained_snapshot import resolve_window
from app.services.scientific_methods import Observation, ResolvedAcquisition, RunEvaluationInput
from tests.pilot_fedbatch.forward import CASE, FIXTURE
from tests.pilot_fedbatch.harness import (
    listed,
    prepare_catalog,
    read_channels,
    upload_cedex,
    upload_controller,
    upload_offline,
    write_events,
    write_samples,
)
from tests.pilot_fedbatch.writer import write_case
from tests.planning_fixtures import planning as planning
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _new_run, _upload_capacity
from tests.upload_fixtures import uploads as uploads

EXPECTED = tomllib.loads((FIXTURE / "expected.toml").read_text())["results"]
TRUTH = tomllib.loads((FIXTURE / "truth.toml").read_text())["results"]
TOLERANCES = tomllib.loads((FIXTURE / "tolerances.toml").read_text())["results"]

CONTROLLER_COUNTS = {
    ("vessel_weight", "g"): 1801,
    ("pilot_feed_total", "mL"): 1801,
    ("feed_bottle_mass", "g"): 1801,
    ("pilot_base_total", "mL"): 1801,
    ("base_bottle_mass", "g"): 1801,
    ("airflow_lpm", "mol/h"): 1801,
    ("o2_percent", "%"): 1801,
    ("co2_percent", "%"): 1801,
    ("do", "%"): 1801,
    ("ph", "pH"): 1801,
    ("temperature", "C"): 1801,
    ("agitation", "RPM"): 1801,
    ("vessel_our", "mol/h"): 1801,
    ("vessel_cer", "mol/h"): 1801,
    ("pilot_rq", "1"): 1801,
}
ASSAY_COUNTS = {
    ("broth_density", "g/L"): 14,
    ("dry_cell_weight", "g/L"): 14,
    ("od_600", "AU"): 14,
    ("pilot_threonine", "g/L"): 14,
    ("acetate_conc", "g/L"): 14,
    ("pilot_xylose", "g/L"): 14,
    ("glucose", "g/L"): 14,
    ("ammonia_conc", "mM"): 14,
}


def _fixture_controller(directory):
    return directory / "files" / CASE["files"]["controller"]["name"]


def test_generated_controller_matches_the_pinned_fixture(tmp_path):
    write_case(tmp_path)
    assert (
        sha256(_fixture_controller(tmp_path).read_bytes()).hexdigest()
        == CASE["files"]["controller"]["sha256"]
    )


def test_ledger_reproduces_the_expected_results(tmp_path):
    write_case(tmp_path)
    output = tmp_path / "expected.toml"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.pilot_fedbatch.ledger",
            "--case",
            str(FIXTURE / "case.toml"),
            "--files",
            str(tmp_path / "files"),
            "--out",
            str(output),
        ],
        check=True,
        cwd=FIXTURE.parents[2],
    )
    assert output.read_bytes() == (FIXTURE / "expected.toml").read_bytes()


@pytest.mark.parametrize("name", sorted(EXPECTED.keys() | TRUTH.keys() | TOLERANCES.keys()))
def test_expected_result_agrees_with_forward_truth(name):
    entry, value, tolerance = EXPECTED[name], TRUTH[name], TOLERANCES[name]
    relative = tolerance.get("truth_relative")
    absolute = tolerance["truth_absolute"] if relative is None else 0.0
    if "value" in entry:
        assert entry["value"] == pytest.approx(value, rel=relative, abs=absolute)
        return

    lower, upper = entry["lower"], entry["upper"]
    points = (
        zip(value, lower, upper, strict=True)
        if isinstance(value, list)
        else [(value, lower, upper)]
    )
    for point, lo, hi in points:
        assert lo <= hi
        nearest = min(max(point, lo), hi)
        assert nearest == pytest.approx(point, rel=relative, abs=absolute)


@pytest.fixture
def pilot(uploads, tmp_path):
    client, engine, _ = uploads
    _upload_capacity(engine, tmp_path)
    prepare_catalog(engine)
    return client, engine


def _variant(name):
    return tomllib.loads((FIXTURE / "variants" / f"{name}.toml").read_text())


def _counts(channels):
    counts = Counter()
    for code, chunks in channels.items():
        for chunk in chunks:
            counts[code, chunk.unit_symbol] += chunk.point_count
    return counts


def _series(chunks):
    readings = [
        (hour, value)
        for chunk in chunks
        for hour, value in zip(chunk.time_hours, chunk.value, strict=True)
        if isfinite(value)
    ]
    return Series([hour for hour, _ in readings], [value for _, value in readings])


def _assay_series(samples, assays, metric):
    hours = {sample["id"]: sample["sample_time_hours"] for sample in samples}
    observations = sorted(
        (hours[assay["sample_id"]], assay["canonical_value_numeric"])
        for assay in assays
        if assay["metric_code"] == metric
    )
    times, values = zip(*observations, strict=True)
    return Series(times, values)


@pytest.fixture
def recorded_pilot(pilot, tmp_path):
    client, engine = pilot
    run_id = _new_run(engine)
    write_case(tmp_path)
    controller = _fixture_controller(tmp_path)
    upload_controller(client, run_id, controller, {})
    write_samples(client, run_id)
    upload_offline(client, run_id, FIXTURE / "files")
    upload_cedex(client, run_id, FIXTURE / "files")
    write_events(client, run_id)

    return client, engine, run_id


@pytest.mark.integration
@pytest.mark.core
def test_the_pilot_stores_controller_channels_assays_samples_and_events(recorded_pilot):
    client, engine, run_id = recorded_pilot
    channels = read_channels(engine, run_id)
    assert _counts(channels) == CONTROLLER_COUNTS
    assert channels["vessel_weight"][0].ts_utc[0] == datetime.fromisoformat(
        "2026-03-17T12:34:00+00:00"
    )
    assert channels["vessel_weight"][-1].ts_utc[-1] == datetime.fromisoformat(
        "2026-03-18T18:34:00+00:00"
    )
    samples = listed(client, run_id, "samples")
    assert len(samples) == 14
    sample_codes = {sample["id"]: sample["sample_code"] for sample in samples}
    assert {sample["volume_ml"] for sample in samples} == {12.0}
    assert sorted(sample["sample_time_hours"] for sample in samples) == [
        0,
        2,
        4,
        6,
        8,
        9.5,
        11,
        13,
        16,
        19,
        22,
        25,
        28,
        30,
    ]
    assays = listed(client, run_id, "assay-results", limit=200)
    assert Counter((row["metric_code"], row["unit_symbol"]) for row in assays) == ASSAY_COUNTS
    for metric, unit in ASSAY_COUNTS:
        rows = [row for row in assays if row["metric_code"] == metric]
        assert {row["sample_id"] for row in rows} == set(sample_codes)
        assert {row["canonical_unit_symbol"] for row in rows} == {unit}
    assert {
        (sample_codes[row["sample_id"]], row["censoring"], row["value_numeric"])
        for row in assays
        if row["censoring"] is not None
    } == {
        (f"R1-T{suffix}", "left", 0.05)
        for suffix in ("09m30", "11", "13", "16", "19", "22", "25", "28", "30")
    }
    events = listed(client, run_id, "events")
    assert [(event["event_type"], event["time_source"]) for event in events] == [
        ("inoculation", "manual"),
        ("feed_start", "manual"),
        ("production_start", "manual"),
        ("partial_harvest", "manual"),
        ("final_harvest", "manual"),
    ]
    assert events[3]["description"] == "Partial harvest (0.500 L)"
    assert datetime.fromisoformat(events[3]["event_ts_utc"]) == datetime.fromisoformat(
        "2026-03-18T10:34:00+00:00"
    )


@pytest.mark.integration
@pytest.mark.core
@pytest.mark.parametrize("name", ["load_cell_gap", "load_cell_gap_status"])
def test_a_load_cell_gap_refuses_balance_in_both_encodings(pilot, tmp_path, name):
    client, engine = pilot
    run_id = _new_run(engine)
    variant = _variant(name)
    expected = variant["expected"]
    write_case(tmp_path, variant)
    controller = _fixture_controller(tmp_path)
    with controller.open(newline="") as handle:
        rows = csv.DictReader(handle, delimiter=";")
        marker = "BAD" if name == "load_cell_gap_status" else ""
        assert sum(row["Broth mass (g)"] == marker for row in rows) == 151
    upload_controller(client, run_id, controller, variant)
    upload_offline(client, run_id, FIXTURE / "files")

    channels = read_channels(engine, run_id)
    broth_mass = _series(channels["vessel_weight"])
    counts = _counts(channels)
    stored_mass_count = counts["vessel_weight", "g"]
    assert len(broth_mass.values) == expected["broth_mass_finite_count"]
    assert stored_mass_count - len(broth_mass.values) == expected["broth_mass_unavailable_count"]
    assert counts == CONTROLLER_COUNTS | {("vessel_weight", "g"): stored_mass_count}
    samples = listed(client, run_id, "samples")
    assays = listed(client, run_id, "assay-results", limit=200)
    record = ReactorRecord(
        WeightOverDensity(
            broth_mass,
            DensitySeries(_assay_series(samples, assays, "broth_density")),
        ),
        {"threonine": _assay_series(samples, assays, "pilot_threonine")},
    )
    result = species_balances(
        record,
        ["threonine"],
        *expected["interval_hours"],
        max_bracket_gap_hours=expected["max_bracket_gap_hours"],
    )
    assert isinstance(result, Refusal)
    assert result.reason == expected["code"]
    assert result.segment_start_hours == pytest.approx(16 + 59 / 60)
    assert result.segment_end_hours == pytest.approx(19.5 + 1 / 60)


@pytest.mark.integration
def test_a_cumulative_sampling_channel_and_sample_list_cannot_both_enter_a_record(pilot, tmp_path):
    client, engine = pilot
    run_id = _new_run(engine)
    variant = _variant("samples_counted_twice")
    expected = variant["expected"]
    write_case(tmp_path, variant)
    upload_controller(client, run_id, _fixture_controller(tmp_path), variant)
    write_samples(client, run_id)

    channels = read_channels(engine, run_id)
    assert _counts(channels) == CONTROLLER_COUNTS | {
        ("sampled_volume", "L"): expected["channel_count"]
    }
    counter = _series(channels["sampled_volume"])
    with Session(engine) as db:
        samples = db.scalars(select(Sample).where(Sample.run_id == UUID(run_id))).all()
        listed_withdrawals = sample_withdrawals(samples, has_sampled_volume=False).withdrawals
        selected = sample_withdrawals(samples, has_sampled_volume=True)
    assert listed_withdrawals is not None
    assert len(listed_withdrawals) == expected["sample_count"]
    assert selected.source == "channel"
    assert selected.withdrawals is None
    with pytest.raises(ValueError, match=expected["message"]) as refused:
        ReactorRecord(None, {}, sampled_volume_l=counter, withdrawals=listed_withdrawals)
    assert type(refused.value).__name__ == expected["code"]


def _pilot_balance_inputs(client, db, run_id, channels, assays):
    samples = listed(client, run_id, "samples")
    hours = {sample["id"]: sample["sample_time_hours"] for sample in samples}

    inputs = {}
    feed = channels["pilot_feed_total"][0]
    glucose_g_per_ml = CASE["streams"]["feed"]["glucose_g_per_l"] / 1000
    feed_total = _series(channels["pilot_feed_total"])
    inputs["glucose_feed"] = (
        {"metric_id": feed.measurement_type_id, "source_kind": "measurements"},
        ResolvedAcquisition(feed.acquisition_id),
        db.scalar(select(Unit.id).where(Unit.symbol == "g")),
        [
            Observation(str(i), feed.acquisition_id, "good", v * glucose_g_per_ml, t)
            for i, (t, v) in enumerate(zip(feed_total.times_hours, feed_total.values, strict=True))
        ],
    )
    for role, metric in (
        ("biomass", "dry_cell_weight"),
        ("product", "pilot_threonine"),
        ("glucose", "glucose"),
    ):
        rows = [assay for assay in assays if assay["metric_code"] == metric]
        acq = UUID(rows[0]["acquisition_id"])
        inputs[role] = (
            {"metric_id": rows[0]["measurement_type_id"], "source_kind": "assay_results"},
            ResolvedAcquisition(acq),
            UUID(rows[0]["canonical_unit_id"]),
            [
                Observation(
                    row["id"],
                    acq,
                    row["quality"],
                    row["canonical_value_numeric"],
                    hours[row["sample_id"]],
                    censoring=row["censoring"],
                )
                for row in rows
            ],
        )
    return inputs


@pytest.mark.integration
def test_pilot_balance_responses_against_files_and_truth(recorded_pilot):
    client, engine, run_id = recorded_pilot
    channels = read_channels(engine, run_id)
    assays = listed(client, run_id, "assay-results", limit=200)
    events = {row["event_type"]: row for row in listed(client, run_id, "events")}
    harvest = CASE["events"]["partial_harvest"]
    revision = client.get(f"/api/runs/{run_id}").json()["data_revision"]
    recorded = client.post(
        f"/api/runs/{run_id}/samples",
        json={
            "sample_code": "PARTIAL-HARVEST",
            "sample_time_hours": harvest["hour"],
            "sample_ts_utc": events["partial_harvest"]["event_ts_utc"],
            "volume_ml": 1000 * harvest["volume_l"],
            "withdrawal_kind": "partial_harvest",
        },
        headers=keyed({"If-Match": f'"run:{run_id}:{revision}"'}),
    )
    assert recorded.status_code == 201, recorded.text
    results = {}
    run_uuid = UUID(run_id)
    with Session(engine) as db:
        run = db.get_one(Run, run_uuid)
        sources = _pilot_balance_inputs(client, db, run_id, channels, assays)
        mass_id = channels["vessel_weight"][0].measurement_type_id
        density_id = db.scalar(
            select(MeasurementType.id).where(MeasurementType.code == "broth_density")
        )
        assert density_id is not None
        declared = client.put(
            f"/api/runs/{run_id}/volume-source",
            json={
                "source": "weight_over_density",
                "broth_mass_tared": True,
                "metric_id": str(mass_id),
                "density": {"form": "series", "metric_id": str(density_id)},
            },
            headers=keyed({}),
        )
        assert declared.status_code == 200, declared.text
        facts = read_run_facts(db, run_uuid)
        volume_channels = {
            mass_id: _series(channels["vessel_weight"]),
            density_id: _assay_series(listed(client, run_id, "samples"), assays, "broth_density"),
        }
        identities = {}
        for ref, *_ in sources.values():
            metric = db.get_one(MeasurementType, ref["metric_id"])
            identities[metric.id] = MetricIdentity(metric.quantity_kind, metric.species)
        rates: tuple[tuple[str, str, str | None, dict[BalanceRole, str]], ...] = (
            ("mu", "growth_rate_on_amounts:v1", None, {"concentration": "biomass"}),
            ("qp", "specific_rate:v1", "formation", {"species": "product", "biomass": "biomass"}),
            (
                "qs",
                "specific_rate:v1",
                "consumption",
                {
                    "species": "glucose",
                    "biomass": "biomass",
                    "delivered": "glucose_feed",
                },
            ),
            (
                "yield_glucose_consumed",
                "yield:v1",
                None,
                {
                    "formed_concentration": "product",
                    "consumed_concentration": "glucose",
                    "consumed_delivered": "glucose_feed",
                },
            ),
        )
        for name, method, direction, roles in rates:
            supplied = {role: sources[source] for role, source in roles.items()}
            parameters = {"max_bracket_gap_hours": 1 / 30}
            if direction is not None:
                parameters["direction"] = direction
            window = {"kind": "event_span"}
            for edge in ("start", "end"):
                edge_event = (
                    CASE["rate_fits"][name][f"{edge}_event"]
                    if method != "yield:v1"
                    else {"start": "inoculation", "end": "final_harvest"}[edge]
                )
                event = events[edge_event]
                window[edge] = {
                    "policy": "explicit_per_run:v1",
                    "bindings": [
                        {
                            "run_id": run_id,
                            "event_id": event["id"],
                            "event_kind": event["event_kind"],
                        }
                    ],
                }
            spec = ScientificSpecV2.model_validate(
                {
                    "schema_version": 2,
                    "inputs": {role: given[0] for role, given in supplied.items()},
                    "selection": {"window": window},
                    "calculation": {"method": method, "parameters": parameters},
                }
            )
            inputs: dict[BalanceRole, RunEvaluationInput] = {}
            for role, (_, acq, unit, observations) in supplied.items():
                acquisition = AcquisitionRead.model_validate(
                    db.get_one(Acquisition, acq.acquisition_id)
                )
                window = resolve_window(db, run, acquisition, spec.selection.window)
                assert [window.start_hours, window.end_hours] == EXPECTED[name]["interval_hours"], (
                    name,
                    role,
                    window,
                )
                inputs[role] = RunEvaluationInput(
                    run_uuid, acq, unit, observations, resolved_window_instance(window)
                )
            results[name] = evaluate_balance(
                spec, inputs, identities, facts=facts, channels=volume_channels
            )

    assert results["mu"].value == pytest.approx(TRUTH["mu"], rel=TOLERANCES["mu"]["truth_relative"])
    qp = results["qp"].value
    assert qp == pytest.approx(EXPECTED["qp"]["value"], rel=TOLERANCES["qp"]["files_relative"])
    assert qp == pytest.approx(TRUTH["qp"], rel=TOLERANCES["qp"]["truth_relative"])
    for name in ("yield_glucose_consumed", "qs"):
        result = results[name]
        assert result.outcome == "bounded"
        assert result.bounds is not None
        assert (result.bounds.lower, result.bounds.upper) == pytest.approx(
            (EXPECTED[name]["lower"], EXPECTED[name]["upper"]),
            rel=TOLERANCES[name]["files_relative"],
            abs=0,
        )
    assert results["yield_glucose_consumed"].display_value is None
