"""How a closure reads its gas form: fractions in range, unused inputs, and the gas domain.

A measured fraction outside 0 to 1 refuses at its role; an input the outlet-flow method
does not read cannot refuse; and the liquid assay interval bounds the gas checks.
"""

from dataclasses import replace
from uuid import UUID

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.schemas.scientific_specs import SpecInput
from app.services.balance.evaluator.closure import evaluate_closure
from app.services.balance.evaluator.results import BalanceInputAccounting
from app.services.balance.kernel.record import WithdrawalSource
from app.services.balance.kernel.refusals import RefusalReason
from app.services.balance.run_facts.terms import Withdrawals
from app.services.scientific_methods import Outcome, ReasonCode, Unresolved
from tests import scientific_closure_fixtures as closure
from tests.scientific_balance_fixtures import vessel_facts
from tests.scientific_closure_fixtures import evaluate_fixture as evaluate_closure_fixture


@pytest.mark.parametrize(
    ("oxygen", "carbon_dioxide", "role"),
    [
        pytest.param(0.2095, -0.10, "gas.lines.air.carbon_dioxide", id="negative"),
        pytest.param(0.95, 0.18, "gas.lines.air", id="sum-above-one"),
    ],
)
def test_measured_inlet_fraction_refuses_at_the_offending_role(oxygen, carbon_dioxide, role):
    form, points = closure.composition_gas()
    metric = UUID(int=803)
    form["lines"]["air"]["oxygen"] = {"constant": oxygen}
    form["lines"]["air"]["carbon_dioxide"] = closure.metric_ref(metric)
    points["gas.lines.air.carbon_dioxide"] = [(0, 0.0), (5, carbon_dioxide), (10, 0.0)]
    spec = closure.closure_spec("carbon", closure.ANAEROBIC, gas=form)
    identities = closure.IDENTITIES | {
        metric: MetricIdentity("inlet_gas_fraction", "carbon_dioxide")
    }

    result = evaluate_closure_fixture(
        spec, closure.run_inputs(closure.ANAEROBIC, points), identities, closure.SPECIES
    )

    # At hour 5, CO2 is either below zero or brings the line to 0.95 + 0.18 = 1.13.
    assert (result.outcome, result.reason, result.role, result.time_hours, result.value) == (
        "incompatible",
        "out_of_range",
        role,
        5,
        None,
    )


def test_measured_outlet_fraction_above_one_refuses_at_that_reading():
    form, points = closure.composition_gas()
    points["gas.outlet.carbon_dioxide"] = [(0, 0.18), (5, 1.18), (10, 0.18)]

    result = closure.close("carbon", closure.ANAEROBIC, gas=(form, points))

    assert (result.outcome, result.reason, result.role, result.time_hours, result.value) == (
        "incompatible",
        "out_of_range",
        "gas.outlet.carbon_dioxide",
        5,
        None,
    )


@pytest.mark.parametrize(
    ("basis", "flow_basis", "required"),
    [
        pytest.param("dry", "dry", False, id="dry-measured"),
        pytest.param("wet", "wet", False, id="wet-measured"),
        pytest.param("wet", "dry", True, id="basis-conversion"),
        pytest.param("wet", None, True, id="wet-remainder"),
    ],
)
def test_unavailable_outlet_water_only_refuses_if_the_method_reads_it(basis, flow_basis, required):
    form, points = closure.composition_gas(fraction_basis=basis)
    outlet = form["outlet"]
    if flow_basis is None:
        outlet["flow"] = None
        del points["gas.outlet.flow"]
    else:
        outlet["flow"]["basis"] = flow_basis
    metric = UUID(int=500)
    outlet["water"] = closure.metric_ref(metric)
    identities = closure.IDENTITIES | {metric: MetricIdentity("outlet_gas_fraction", "water")}
    spec = closure.closure_spec("carbon", closure.ANAEROBIC, gas=form)
    role = "gas.outlet.water"
    reason = ReasonCode.ACQUISITION_NONE_ELIGIBLE
    water = replace(closure.run_input([]), acquisition=Unresolved(reason))

    result = evaluate_closure_fixture(
        spec,
        closure.run_inputs(closure.ANAEROBIC, points) | {role: water},
        identities,
        closure.SPECIES,
    )
    if required:
        assert (result.outcome, result.reason, result.role) == (Outcome.MISSING, reason, role)
    else:
        assert (result.outcome, result.reason, result.role) == (Outcome.VALUE, None, None)
        # Ethanol, biomass and CO2 account for 5.9 mol C of the 6 mol fed.
        assert result.value == pytest.approx(0.9833333333333333, abs=1e-9)
        assert result.gas is not None
        assert result.gas.outlet_flow_method == "measured"
    assert result.accounting[role] == BalanceInputAccounting()


def test_measured_outlet_flow_gives_the_same_closure_without_an_inert_reading():
    form, points = closure.composition_gas()
    inlet_metric, outlet_metric = UUID(int=501), UUID(int=502)
    form["lines"]["air"]["inert"] = closure.metric_ref(inlet_metric)
    form["outlet"]["inert"] = {"gas": "nitrogen", "fraction": closure.metric_ref(outlet_metric)}
    identities = closure.IDENTITIES | {
        inlet_metric: MetricIdentity("inlet_gas_fraction", "dinitrogen"),
        outlet_metric: MetricIdentity("outlet_gas_fraction", "dinitrogen"),
    }
    role = "gas.outlet.inert"
    points["gas.lines.air.inert"] = closure.constant_series(0.78)
    points[role] = closure.constant_series(0.61)
    spec = closure.closure_spec("carbon", closure.ANAEROBIC, gas=form)
    inputs = closure.run_inputs(closure.ANAEROBIC, points)
    unavailable = replace(
        inputs[role], acquisition=Unresolved(ReasonCode.ACQUISITION_NONE_ELIGIBLE)
    )

    for inert, buckets in (
        (inputs[role], BalanceInputAccounting(included=3)),
        (unavailable, BalanceInputAccounting()),
    ):
        result = evaluate_closure_fixture(spec, inputs | {role: inert}, identities, closure.SPECIES)
        assert (result.outcome, result.reason, result.role) == ("value", None, None)
        # Ethanol, biomass and CO2 account for 5.9 mol C of the 6 mol fed.
        assert result.value == pytest.approx(0.9833333333333333, abs=1e-9)
        assert result.accounting[role] == buckets


@pytest.mark.parametrize(
    ("element", "run"),
    [
        ("nitrogen", closure.NITROGEN),
        ("carbon", closure.ANAEROBIC),
        ("electrons", closure.ANAEROBIC),
    ],
)
def test_process_flow_requires_dimensioned_identity(element, run):
    declaration, points = closure.composition_gas()
    spec = closure.closure_spec(element, run, gas=declaration)
    inputs = closure.run_inputs(run, points)
    role = "gas.outlet.flow"
    inputs[role] = replace(inputs[role], values_unit_id=None, values_dimensionless=True)

    with pytest.raises(ValueError, match=r"gas\.outlet\.flow values are in the input's basis"):
        evaluate_closure_fixture(spec, inputs, closure.IDENTITIES, closure.SPECIES)


@pytest.mark.parametrize(
    ("glucose", "oxygen", "carbon", "value", "refusal"),
    [
        pytest.param(
            closure.GLUCOSE_FED | {"concentration": [(5, 0.0), (10, 0.0)]},
            [(-20, 0.0), (5, 0.0), (10, 0.0)],
            [(-20, 0.18), (5, 0.18), (10, 0.18)],
            # Five hours at 0.18 mol/h yields 0.9 mol CO2 on 3 mol C fed.
            0.30,
            (None, None, None),
            id="before",
        ),
        pytest.param(
            {"concentration": [(0, 180.156), (5, 90.078)]},
            [(0, 0.0), (5, 0.0), (15, 0.0)],
            [(0, 0.0), (5, 0.0), (15, 0.0)],
            0.0,
            (None, None, None),
            id="after",
        ),
        pytest.param(
            {"concentration": [(2, 180.156), (5, 180.156)]},
            [(-20, 0.0), (0, 0.0), (10, 0.0)],
            [(-20, 0.0), (2, 0.0), (5, 0.0), (10, 0.0)],
            # The original 0..10 h segment covers 2..5 h and exceeds the 5 h cap.
            None,
            (RefusalReason.BRACKET_TOO_WIDE, 0, 10),
            id="straddles",
        ),
    ],
)
def test_gas_gap_cap_uses_only_original_segments_crossing_the_liquid_interval(
    glucose, oxygen, carbon, value, refusal
):
    gas, _ = closure.RATES
    points = {
        "gas.oxygen_uptake.rate": oxygen,
        "gas.carbon_dioxide_release.rate": carbon,
    }
    result = closure.close("carbon", {"glucose": glucose}, gas=(gas, points))

    assert (result.reason, result.segment_start_hours, result.segment_end_hours) == refusal
    if value is None:
        assert (result.outcome, result.value, result.role) == (Outcome.MISSING, None, "gas")
    else:
        assert result.outcome is Outcome.VALUE
        assert result.value == pytest.approx(value)


def test_an_exterior_gas_gap_does_not_mask_non_positive_liquid_input():
    gas, _ = closure.RATES
    run = {"glucose": {"concentration": [(5, 0.0), (10, 0.0)]}}
    for hours in ((5, 10), (-20, 5, 10)):
        points = {
            f"gas.{exchange}.rate": [(time, 0.0) for time in hours]
            for exchange in ("oxygen_uptake", "carbon_dioxide_release")
        }
        result = closure.close("carbon", run, gas=(gas, points))
        # The opening glucose inventory and feed are both zero.
        assert (result.outcome, result.reason, result.role) == (
            Outcome.INCOMPATIBLE,
            RefusalReason.NON_POSITIVE_INPUT,
            None,
        )


def test_the_sampled_volume_basis_sets_the_final_harvest_for_gas_readings():
    sampled = UUID(int=804)
    run = {"glucose": {"concentration": [(0, 180.156), (5, 90.078), (10, 0.0)]}}
    gas, points = closure.RATES
    spec = closure.closure_spec("carbon", run, gas=gas).model_copy(
        update={
            "inputs": {"sampled_volume": SpecInput(metric_id=sampled, source_kind="measurements")}
        }
    )
    inputs = closure.run_inputs(run, {role: series[:2] for role, series in points.items()})
    inputs["sampled_volume"] = closure.run_input([(0, 0), (5, 0)])
    facts, channels = vessel_facts(
        closure.RUN,
        closure.VOLUME,
        closure.LITRE,
        channel_withdrawals=Withdrawals(WithdrawalSource.CHANNEL, None, final_harvest_hours=5),
    )
    identities = closure.IDENTITIES | {sampled: MetricIdentity("cumulative_volume_withdrawn", None)}

    result = evaluate_closure(
        spec, inputs, identities, closure.SPECIES, facts=facts, channels=channels
    )

    assert (result.outcome, result.actual_end_hours) == (Outcome.VALUE, 5)
    assert result.value == pytest.approx(0.3)


def test_exterior_divisor_volume_is_ignored_with_or_without_an_exterior_oxygen_gap():
    gas, _ = closure.RATES
    gas = gas | {
        "carbon_dioxide_release": gas["carbon_dioxide_release"]
        | {"divided_by": closure.metric_ref(closure.VOLUME)}
    }
    run = {"glucose": {"concentration": [(0, 180.156), (1, 90.078)]}}
    points = {
        "gas.carbon_dioxide_release.rate": [(time, 0.0) for time in (0, 1, 2, 6, 10)],
        "gas.carbon_dioxide_release.divided_by": [
            (0, 1.0),
            (1, 1.0),
            (2, 0.0),
            (6, 1.0),
            (10, 1.0),
        ],
    }
    for hours in ((0, 1, 2, 6, 10), (0, 1, 2, 10)):
        result = closure.close(
            "carbon",
            run,
            gas=(gas, points | {"gas.oxygen_uptake.rate": [(time, 0.0) for time in hours]}),
        )
        assert (result.outcome, result.reason) == (Outcome.VALUE, None)
        assert result.value == 0.0
        assert result.closure.totals.unaccounted_mol == pytest.approx(3)
