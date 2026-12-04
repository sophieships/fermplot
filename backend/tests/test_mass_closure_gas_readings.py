"""How a mass closure reads its gas form, on a scale that loses the carbon dioxide released."""

from dataclasses import replace
from uuid import UUID

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.services.scientific_mass import evaluate_mass_closure
from tests import scientific_closure_fixtures as closure

SCALE = UUID(int=900)
IDENTITIES = closure.IDENTITIES | {SCALE: MetricIdentity("vessel_mass", None)}


def _ledger(gas, points, released_mol=1.8, hours=(0, 5, 10)):
    """Return a mass spec on ``gas`` and inputs whose scale loses ``released_mol`` of CO2."""
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {"vessel_mass": closure.metric_ref(SCALE)},
            "gas": gas,
            "calculation": {
                "method": "mass_closure:v1",
                "parameters": {
                    "max_bracket_gap_hours": 5,
                    "volume_source": "weight_over_density",
                    "tare_g": 0,
                    "density": {"constant": 1030.0, "source": "pycnometer"},
                },
            },
        }
    )
    lost = closure.grams("carbon_dioxide", released_mol)
    start, end = hours[0], hours[-1]
    scale = [(time, 1000.0 - lost * (time - start) / (end - start)) for time in hours]
    return spec, {"vessel_mass": closure.run_input(scale)} | {
        key: closure.run_input(readings) for key, readings in points.items()
    }


def test_mole_fractions_with_a_dimensionless_identity_close_the_ledger():
    spec, inputs = _ledger(*closure.composition_gas())
    for fraction in ("gas.outlet.oxygen", "gas.outlet.carbon_dioxide"):
        inputs[fraction] = replace(inputs[fraction], values_unit_id=None, values_dimensionless=True)

    result = evaluate_mass_closure(spec, inputs, IDENTITIES)

    # 0.18 mol/h of CO2 leaves for 10 h, and the scale loses those 1.8 mol.
    assert (result.outcome, result.reason) == ("value", None)
    assert result.value == pytest.approx(1.0)
