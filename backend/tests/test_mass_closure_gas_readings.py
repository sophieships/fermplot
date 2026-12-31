"""How a mass closure reads its gas form, on a scale that loses the carbon dioxide released."""

from dataclasses import replace
from uuid import UUID

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.balance.evaluator import BalanceInputAccounting, evaluate_balance_spec
from app.services.balance.kernel import OpeningContext, Series
from app.services.balance.run_facts import RunFacts
from app.services.scientific_methods import ReasonCode, Unresolved
from tests import scientific_closure_fixtures as closure

SCALE = UUID(int=900)
IDENTITIES = closure.IDENTITIES
FACTS = RunFacts(
    OpeningContext(closure.RUN),
    volume=RunVolumeSourceDeclare(
        source="weight_over_density",
        metric_id=SCALE,
        broth_mass_tared=True,
        evaporation={"form": "constant", "g_per_h": 0, "source": "Closed vessel"},
        density={"form": "constant", "g_per_l": 1030, "source": "Pycnometer"},
    ),
)


def _ledger(gas, points, released_mol=1.8, hours=(0, 5, 10)):
    """Return a mass spec on ``gas`` and inputs whose scale loses ``released_mol`` of CO2."""
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {},
            "gas": gas,
            "calculation": {
                "method": "mass_closure:v1",
                "parameters": {"max_bracket_gap_hours": 5},
            },
        }
    )
    lost = closure.grams("carbon_dioxide", released_mol)
    start, end = hours[0], hours[-1]
    scale = Series(hours, [1000.0 - lost * (time - start) / (end - start) for time in hours])
    return (
        spec,
        {key: closure.run_input(readings) for key, readings in points.items()},
        {SCALE: scale},
    )


def test_mole_fractions_with_a_dimensionless_identity_close_the_ledger():
    spec, inputs, channels = _ledger(*closure.composition_gas())
    for fraction in ("gas.outlet.oxygen", "gas.outlet.carbon_dioxide"):
        inputs[fraction] = replace(inputs[fraction], values_unit_id=None, values_dimensionless=True)

    result = evaluate_balance_spec(
        spec,
        inputs,
        IDENTITIES,
        {},
        facts=FACTS,
        channels=channels,
        gas_totals=closure.RUN_GAS_TOTALS,
    )

    # 0.18 mol/h of CO2 leaves for 10 h, and the scale loses those 1.8 mol.
    assert (result.outcome, result.reason) == ("value", None)
    assert result.value == pytest.approx(1.0)


def test_inert_and_water_readings_the_measured_outlet_flow_leaves_unread_cannot_refuse():
    gas, points = closure.composition_gas()
    inlet_inert, outlet_inert, outlet_water = UUID(int=901), UUID(int=902), UUID(int=903)
    gas["lines"]["air"]["inert"] = closure.metric_ref(inlet_inert)
    gas["outlet"]["inert"] = {"gas": "nitrogen", "fraction": closure.metric_ref(outlet_inert)}
    gas["outlet"]["water"] = closure.metric_ref(outlet_water)
    points["gas.lines.air.inert"] = closure.constant_series(0.78)
    unread = ("gas.outlet.inert", "gas.outlet.water")
    points |= dict.fromkeys(unread, [])
    spec, inputs, channels = _ledger(gas, points)
    unavailable = Unresolved(ReasonCode.ACQUISITION_NONE_ELIGIBLE)
    inputs |= {key: replace(inputs[key], acquisition=unavailable) for key in unread}
    identities = IDENTITIES | {
        inlet_inert: MetricIdentity("inlet_gas_fraction", "dinitrogen"),
        outlet_inert: MetricIdentity("outlet_gas_fraction", "dinitrogen"),
        outlet_water: MetricIdentity("outlet_gas_fraction", "water"),
    }

    result = evaluate_balance_spec(spec, inputs, identities, {}, facts=FACTS, channels=channels)

    # Dry fractions on a dry measured outlet flow read neither the inert gas nor water.
    assert (result.outcome, result.reason, result.role) == ("value", None, None)
    assert result.value == pytest.approx(1.0)
    assert {key: result.accounting[key] for key in unread} == dict.fromkeys(
        unread, BalanceInputAccounting()
    )


def test_an_outlet_fraction_above_one_refuses_at_its_role():
    gas, points = closure.composition_gas()
    points["gas.outlet.carbon_dioxide"] = [(0, 0.18), (5, 1.18), (10, 0.18)]

    spec, inputs, channels = _ledger(gas, points)
    result = evaluate_balance_spec(spec, inputs, IDENTITIES, {}, facts=FACTS, channels=channels)

    assert (result.outcome, result.reason, result.role, result.time_hours, result.value) == (
        "incompatible",
        "out_of_range",
        "gas.outlet.carbon_dioxide",
        5,
        None,
    )


def test_a_gas_gap_before_the_first_scale_reading_does_not_refuse():
    gas, _ = closure.RATES
    points = {
        "gas.oxygen_uptake.rate": [(-20, 0.0), (5, 0.0), (10, 0.0)],
        "gas.carbon_dioxide_release.rate": [(-20, 0.18), (5, 0.18), (10, 0.18)],
    }

    spec, inputs, channels = _ledger(gas, points, released_mol=0.9, hours=(5, 7.5, 10))
    result = evaluate_balance_spec(spec, inputs, IDENTITIES, {}, facts=FACTS, channels=channels)

    # The 25 h gas segment ends where the scale starts; 0.18 mol/h over 5 to 10 h is 0.9 mol.
    assert (result.outcome, result.reason, result.segment_start_hours) == ("value", None, None)
    assert result.value == pytest.approx(1.0)
