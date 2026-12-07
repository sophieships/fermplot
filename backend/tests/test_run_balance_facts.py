"""Reactor records built from facts declared through the run API."""

from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementType, RunSolution, Species, Unit
from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.services.reactor_record import Series
from app.services.run_balance_inputs import load_run_facts
from app.services.scientific_balance import evaluate_balance
from app.services.scientific_closure import evaluate_closure
from app.services.scientific_mass import evaluate_mass_closure
from tests import scientific_closure_fixtures as closure
from tests.scientific_balance_fixtures import GROWTH, NET, YIELD, balance_value, run_input
from tests.unit_resolution_support import authorize_ingest_api_key, create_run, keyed

pytestmark = pytest.mark.integration
ORIGIN = "2026-01-01T00:00:00Z"
HOURS = (0, 10)
DENSITY = {"form": "constant", "g_per_l": 1030, "source": "Pycnometer"}
GLUCOSE = {"kind": "species", "species": "glucose", "unit": "g/L"}


@pytest.fixture
def declared_run(client, requires_postgres, monkeypatch):
    key = "run-balance-facts"
    authorize_ingest_api_key(monkeypatch, key, role="scientist")
    run = UUID(create_run("Declared balance"))
    headers = {"X-Api-Key": key}

    def write(method, suffix, status, **body):
        response = client.request(
            method, f"/api/runs/{run}{suffix}", json=body, headers=keyed(headers)
        )
        assert response.status_code == status, response.text
        return response.json()["result"]

    write("PATCH", "", 200, origin_ts_utc=ORIGIN)
    write("POST", "/events", 201, event_type="inoculation", event_ts_utc=ORIGIN)
    with SessionLocal() as db:
        volume = MeasurementType(
            code="pump_liters",
            name="Pump liters",
            quantity_kind="cumulative_volume_delivered",
            default_unit_id=db.scalar(select(Unit.id).where(Unit.symbol == "L")),
        )
        db.add(volume)
        db.commit()
        metrics = {
            row.code: (row.id, MetricIdentity(row.quantity_kind, row.species))
            for row in db.scalars(
                select(MeasurementType).where(
                    MeasurementType.code.in_(
                        {
                            "vessel_volume",
                            "vessel_weight",
                            "pump_liters",
                            "feed_bottle_mass",
                            "feed_delivered",
                            "glucose",
                            "glucose_delivered",
                            "ethanol_conc",
                            "dry_cell_weight",
                        }
                    )
                )
            )
        }
    return run, write, metrics


def _facts(run):
    with SessionLocal() as db:
        return load_run_facts(db, run)


def _probe(case, liters, hours=HOURS):
    _, write, metrics = case
    metric, _ = metrics["vessel_volume"]
    write(
        "PUT",
        "/volume-source",
        200,
        source="measured",
        metric_id=str(metric),
        reading="ungassed_volume",
    )
    return {metric: Series(hours, liters)}


def _assays(hours, concentrations):
    return list(zip(hours, concentrations, strict=True))


def _evaluate(case, method, channels, roles, *, gap=10, **parameters):
    run, _, metrics = case
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {
                role: {
                    "metric_id": metrics[code][0],
                    "source_kind": "measurements" if role == "delivered" else "assay_results",
                }
                for role, (code, _) in roles.items()
            },
            "calculation": {
                "method": method,
                "parameters": {"max_bracket_gap_hours": gap, **parameters},
            },
        }
    )
    return evaluate_balance(
        spec,
        {role: run_input(points, run=run) for role, (_, points) in roles.items()},
        dict(metrics.values()),
        facts=_facts(run),
        channels=channels,
    )


@pytest.mark.core
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("weight_over_density", 6.400),
        ("measured", 6.000),
        (None, None),
    ],
)
def test_product_formation_uses_the_declared_volume(declared_run, source, expected):
    _, write, metrics = declared_run
    for hour in HOURS:
        write("POST", "/samples", 201, sample_code=f"S{hour}", sample_time_hours=hour)
    channels = {}
    if source == "weight_over_density":
        scale, _ = metrics["vessel_weight"]
        write(
            "PUT",
            "/volume-source",
            200,
            source=source,
            metric_id=str(scale),
            broth_mass_tared=True,
            density=DENSITY,
        )
        channels = {scale: Series(HOURS, (2060, 2163))}
    elif source == "measured":
        channels = _probe(declared_run, (2, 2))
    result = _evaluate(
        declared_run,
        NET,
        channels,
        {
            "concentration": ("ethanol_conc", _assays(HOURS, (1, 4))),
        },
    )
    if expected is None:
        assert (result.outcome, result.reason) == ("missing", "no_volume_channel")
    else:
        assert balance_value(result) == pytest.approx(expected)
        assert result.withdrawal_source == "not_supplied"
        assert result.opening_amount.time_hours == 0


def _feed(case, channel, amounts, *, hours=HOURS, name="feed", species="glucose", **fields):
    _, write, metrics = case
    metric, _ = metrics[channel]
    write(
        "POST",
        "/solutions",
        201,
        name=name,
        channel_metric_id=str(metric),
        lines=[{**GLUCOSE, "species": species, "value": 400}],
        **fields,
    )
    return {metric: Series(hours, amounts)}


@pytest.mark.parametrize(
    ("hours", "amounts", "reason", "time"),
    [
        ((1, 10), (0, 0.050), "no_online_bracket", 0),
        ((0, 10), (0.050, 0.040), "decreasing_counter", 0),
        ((), (), "no_online_bracket", None),
    ],
)
def test_pump_log_refusal_names_its_solution(declared_run, hours, amounts, reason, time):
    channels = _probe(declared_run, (2, 2.05)) | _feed(
        declared_run, "pump_liters", amounts, hours=hours
    )
    result = _evaluate(
        declared_run, NET, channels, {"concentration": ("glucose", _assays(HOURS, (10, 5)))}
    )
    assert (result.reason, result.role, result.time_hours) == (reason, "solutions.feed", time)


@pytest.mark.parametrize(
    ("formula", "reason"),
    [(None, "solution_molarity_without_formula"), ("Zz", "species_formula_invalid")],
)
def test_broken_solution_withholds_only_balances_that_read_its_species(
    declared_run, formula, reason
):
    _, write, metrics = declared_run
    pump, _ = metrics["pump_liters"]
    channels = _probe(declared_run, (2, 2)) | {pump: Series(HOURS, (0, 0.05))}
    write(
        "POST",
        "/solutions",
        201,
        name="feed",
        channel_metric_id=str(pump),
        lines=[{**GLUCOSE, "unit": "mM", "value": 400}],
    )
    with SessionLocal() as db:
        glucose = db.get_one(Species, "glucose")
        glucose.formula = formula
        if formula is None:
            glucose.formula_kind = None
        db.commit()

    glucose_result = _evaluate(
        declared_run, NET, channels, {"concentration": ("glucose", _assays(HOURS, (10, 5)))}
    )
    assert (glucose_result.outcome, glucose_result.reason, glucose_result.role) == (
        "incompatible",
        reason,
        "solutions.feed",
    )
    ethanol = _evaluate(
        declared_run, NET, channels, {"concentration": ("ethanol_conc", _assays(HOURS, (1, 4)))}
    )
    assert balance_value(ethanol) == pytest.approx(6)
    assert ethanol.ignored_delivered_species == ("glucose",)


@pytest.mark.parametrize(
    ("missing_density", "reason", "outcome"),
    [
        (True, "solution_density_missing", "incompatible"),
        (False, "solution_deliveries_disjoint", "missing"),
    ],
)
def test_a_delivery_that_cannot_build_names_its_solution(
    declared_run, missing_density, reason, outcome
):
    run, _, _ = declared_run
    channels = _probe(declared_run, (2, 2)) | _feed(
        declared_run, "feed_delivered", (0, 55), density=DENSITY
    )
    if missing_density:
        with SessionLocal() as db:
            feed = db.scalars(select(RunSolution).where(RunSolution.run_id == run)).one()
            feed.density_g_per_l = None
            feed.density_source = None
            db.commit()
    else:
        channels |= _feed(declared_run, "pump_liters", (0, 0.050), hours=(11, 20), name="other")
    result = _evaluate(
        declared_run, NET, channels, {"concentration": ("glucose", _assays(HOURS, (10, 5)))}
    )
    assert (result.outcome, result.reason, result.role) == (outcome, reason, "solutions.feed")


def _add(case, name, hour, liters, strength, kind="addition"):
    _, write, _ = case
    solution = write("POST", "/solutions", 201, name=name, lines=[{**GLUCOSE, "value": strength}])
    write(
        "POST",
        f"/solutions/{solution['id']}/additions",
        201,
        time_hours=hour,
        amount=liters,
        unit="L",
        kind=kind,
    )


@pytest.mark.core
@pytest.mark.parametrize(
    ("channel", "amounts"),
    [
        ("pump_liters", (0, 0.050)),
        ("feed_delivered", (0, 58.5)),
        ("feed_bottle_mass", (1000, 941.5)),
    ],
)
def test_feed_delivery_uses_its_declared_channel(declared_run, channel, amounts):
    fields = {}
    if channel != "pump_liters":
        fields["density"] = {**DENSITY, "g_per_l": 1170}
    if channel == "feed_bottle_mass":
        fields["bottle"] = {"resolution_g": 1}
    channels = _probe(declared_run, (2, 2.05)) | _feed(declared_run, channel, amounts, **fields)
    result = _evaluate(
        declared_run,
        NET,
        channels,
        {
            "concentration": ("glucose", _assays(HOURS, (10, 5))),
        },
    )
    assert balance_value(result) == pytest.approx(-29.750)


def test_bottle_reversal_names_the_solution_and_time(declared_run):
    channels = _probe(declared_run, (2, 2.05)) | _feed(
        declared_run,
        "feed_bottle_mass",
        (1000, 1002),
        density={**DENSITY, "g_per_l": 1170},
        bottle={"resolution_g": 1},
    )
    result = _evaluate(
        declared_run,
        NET,
        channels,
        {
            "concentration": ("glucose", _assays(HOURS, (10, 5))),
        },
    )
    assert (result.outcome, result.reason, result.role, result.time_hours, result.size_g) == (
        "incompatible",
        "bottle_reversal",
        "solutions.feed",
        10,
        2.0,
    )


@pytest.mark.parametrize(
    ("pump", "time", "liters", "strength", "kind", "end", "assay", "expected"),
    [
        (False, 5, 0.020, 500, "addition", 2.02, 8, -13.840),
        (True, 5, 0.020, 500, "addition", 2.07, 5, -39.650),
        (True, 0, 0.500, 40, "initial_charge", 2.05, 5, -29.750),
        (True, 0, 0.500, 40, "addition", 2.05, 5, -49.750),
    ],
)
def test_additions_and_initial_charges_count_on_their_declared_basis(
    declared_run,
    pump,
    time,
    liters,
    strength,
    kind,
    end,
    assay,
    expected,
):
    channels = _probe(declared_run, (2, end))
    if pump:
        channels.update(_feed(declared_run, "pump_liters", (0, 0.050)))
    _add(declared_run, "stated", time, liters, strength, kind)
    result = _evaluate(
        declared_run,
        NET,
        channels,
        {
            "concentration": ("glucose", _assays(HOURS, (10, assay))),
        },
    )
    assert balance_value(result) == pytest.approx(expected)


def test_delivered_role_and_run_solution_cannot_count_the_same_species(declared_run):
    channels = _probe(declared_run, (2, 2.05)) | _feed(declared_run, "pump_liters", (0, 0.050))
    result = _evaluate(
        declared_run,
        NET,
        channels,
        {
            "concentration": ("glucose", _assays(HOURS, (10, 5))),
            "delivered": ("glucose_delivered", _assays(HOURS, (0, 20))),
        },
    )
    assert (result.outcome, result.reason, result.species, result.sources) == (
        "ambiguous",
        "delivered_twice",
        "glucose",
        ("delivered", "solutions.feed"),
    )


def test_yield_maps_delivery_by_species_and_records_an_unread_solution(declared_run):
    channels = _probe(declared_run, (2, 2.05)) | _feed(declared_run, "pump_liters", (0, 0.050))
    _feed(
        declared_run,
        "feed_bottle_mass",
        (1000, 1002),
        name="other",
        species="glycerol",
        density=DENSITY,
        bottle={"resolution_g": 1},
    )
    result = _evaluate(
        declared_run,
        YIELD,
        channels,
        {
            "formed_concentration": ("ethanol_conc", _assays(HOURS, (1, 6))),
            "consumed_concentration": ("glucose", _assays(HOURS, (10, 5))),
        },
    )
    assert balance_value(result) == pytest.approx(0.346218, abs=5e-7)
    assert result.ignored_delivered_species == ("glycerol",)


def test_growth_corrects_amounts_for_recorded_samples(declared_run):
    _, write, _ = declared_run
    hours = (0, 2, 4, 6)
    channels = _probe(declared_run, (1.5, 1.4, 1.3, 1.2), hours)
    for hour in hours:
        write(
            "POST", "/samples", 201, sample_code=f"S{hour}", sample_time_hours=hour, volume_ml=100
        )
    result = _evaluate(
        declared_run,
        GROWTH,
        channels,
        {
            "concentration": ("dry_cell_weight", _assays(hours, (0.5, 1, 2, 4))),
        },
        gap=2,
    )
    assert balance_value(result) == pytest.approx(0.346574, abs=5e-7)
    assert result.withdrawal_source == "samples"


def test_mean_specific_uptake_uses_the_runs_biomass_amount(declared_run):
    channels = _probe(declared_run, (2, 2))
    result = _evaluate(
        declared_run,
        "mean_specific_rate:v1",
        channels,
        {
            "biomass": ("dry_cell_weight", _assays(HOURS, (1, 3))),
            "species": ("glucose", _assays(HOURS, (10, 5))),
        },
        direction="consumption",
    )
    assert balance_value(result) == pytest.approx(0.250)


@pytest.mark.core
@pytest.mark.parametrize("mode", ["fed_batch", "continuous", "perfusion", None])
def test_closures_record_operation_mode_and_withhold_for_liquid_outflow(declared_run, client, mode):
    run, _, metrics = declared_run
    channels = _probe(declared_run, (1, 1, 1), (0, 5, 10))
    if mode is not None:
        detail = client.get(f"/api/runs/{run}", headers={"X-Api-Key": "run-balance-facts"})
        revision = detail.json()["data_revision"]
        response = client.put(
            f"/api/runs/{run}/operation-mode",
            json={"operation_mode": mode},
            headers=keyed(
                {"X-Api-Key": "run-balance-facts", "If-Match": f'"run:{run}:{revision}"'}
            ),
        )
        assert response.status_code == 200, response.text
    facts = _facts(run)
    species = closure.ANAEROBIC | closure.CARBON_DIOXIDE
    carbon = evaluate_closure(
        closure.closure_spec("carbon", species),
        {role: replace(given, run_id=run) for role, given in closure.run_inputs(species).items()},
        closure.IDENTITIES,
        closure.SPECIES,
        facts=facts,
        channels=channels,
    )
    scale, identity = metrics["vessel_weight"]
    mass = evaluate_mass_closure(
        ScientificSpecV2.model_validate(
            {
                "schema_version": 2,
                "inputs": {"vessel_mass": closure.metric_ref(scale)},
                "absent_gases": ["oxygen", "carbon_dioxide"],
                "calculation": {
                    "method": "mass_closure:v1",
                    "parameters": {
                        "volume_source": "weight_over_density",
                        "tare_g": 0,
                        "density": {"constant": 1000, "source": "Pycnometer"},
                        "max_bracket_gap_hours": 10,
                    },
                },
            }
        ),
        {"vessel_mass": run_input(_assays(HOURS, (2000, 2000)), run=run)},
        {scale: identity},
        facts=facts,
    )
    assert carbon.operation_mode == mass.operation_mode == mode
    if mode in {"continuous", "perfusion"}:
        for result, ledger in ((carbon, carbon.closure), (mass, mass.mass_closure)):
            assert ledger is not None
            assert (result.outcome, result.reason, result.value) == (
                "missing",
                "partial_coverage",
                None,
            )
            assert ledger.missing_terms == ("liquid_outflow",)
    else:
        assert balance_value(carbon) == pytest.approx(0.983333, abs=5e-7)
        assert balance_value(mass) == pytest.approx(1)
