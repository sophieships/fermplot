"""Mass closure through a version 2 spec and its evaluator."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.services.reactor_mass import MassClosure
from app.services.reactor_record import OpeningContext
from app.services.run_balance_inputs import RunFacts
from app.services.scientific_mass import evaluate_mass_closure
from app.services.scientific_methods import (
    Observation,
    ResolvedAcquisition,
    RunEvaluationInput,
)

RUN, ACQUISITION, UNIT = (UUID(int=index) for index in range(1, 4))
KINDS = {
    "vessel_mass": MetricIdentity("vessel_mass", None),
    "volume": MetricIdentity("volume", None),
    "sampled_volume": MetricIdentity("cumulative_volume_withdrawn", None),
    "mass_removed": MetricIdentity("cumulative_amount_removed", None),
    "oxygen_uptake": MetricIdentity("cumulative_net_gas_exchange", "oxygen"),
    "carbon_dioxide_release": MetricIdentity("cumulative_net_gas_exchange", "carbon_dioxide"),
    "solutions.feed": MetricIdentity("cumulative_mass_delivered", None),
    "solutions.base": MetricIdentity("cumulative_mass_delivered", None),
}
READINGS = {
    "vessel_mass": (1250.0, 1653.2),
    "sampled_volume": (0.0, 0.06),
    "mass_removed": (0.0, 20.0),
    "oxygen_uptake": (0.0, 40.0),
    "carbon_dioxide_release": (0.0, 55.0),
    "solutions.feed": (0.0, 450.0),
    "solutions.base": (0.0, 50.0),
}
SCALE = {
    "volume_source": "weight_over_density",
    "tare_g": 250.0,
    "density": {"constant": 1030.0, "source": "pycnometer"},
}


def _evaluate(readings=None, parameters=SCALE, absent=(), gas_form=False):
    readings = READINGS if readings is None else readings
    ids = {role: UUID(int=index) for index, role in enumerate(readings, start=4)}
    references = {
        role: {"metric_id": metric_id, "source_kind": "measurements"}
        for role, metric_id in ids.items()
    }
    inputs = {role: ref for role, ref in references.items() if not role.startswith("solutions.")}
    gas = None
    if gas_form:
        gas = {"form": "totals"}
        for role in ("oxygen_uptake", "carbon_dioxide_release"):
            gas[role] = {"total": inputs.pop(role), "sign": "reversed"}
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": inputs,
            "solutions": {
                role.removeprefix("solutions."): ref
                for role, ref in references.items()
                if role.startswith("solutions.")
            },
            "gas": gas,
            "absent_gases": absent,
            "calculation": {
                "method": "mass_closure:v1",
                "parameters": {"max_bracket_gap_hours": 10, **parameters},
            },
        }
    )
    return evaluate_mass_closure(
        spec,
        {
            f"gas.{role}.total" if gas is not None and role in gas else role: RunEvaluationInput(
                run_id=RUN,
                acquisition=ResolvedAcquisition(ACQUISITION),
                values_unit_id=UNIT,
                observations=[
                    Observation(str(time), ACQUISITION, "good", value, time)
                    for time, value in zip((0.0, 10.0), values, strict=True)
                ],
            )
            for role, values in readings.items()
        },
        {metric_id: KINDS[role] for role, metric_id in ids.items()},
        facts=RunFacts(OpeningContext(RUN)),
    )


@pytest.mark.core
@pytest.mark.parametrize(
    ("changes", "omitted", "ratio", "unaccounted"),
    [
        ({}, (), 1.0, 0.0),
        ({}, ("mass_removed",), 1.014253, 20.0),
        ({"solutions.feed": (0.0, 440.0)}, (), 0.992873, -10.0),
    ],
)
def test_the_scale_ledger_reports_the_ratio_and_signed_grams(changes, omitted, ratio, unaccounted):
    readings = {role: values for role, values in READINGS.items() if role not in omitted}
    result = _evaluate(readings | changes)
    assert result.outcome == "value"
    assert result.value == pytest.approx(ratio, abs=5e-7)
    assert isinstance(result.mass_closure, MassClosure)
    assert result.mass_closure.unaccounted_g == pytest.approx(unaccounted, abs=1e-9)
    assert result.mass_closure.measured_end_mass_g == pytest.approx(1403.2)
    assert result.mass_closure.sampled_g == pytest.approx(61.8)
    assert result.accounting["vessel_mass"].included == 2
    assert (result.actual_start_hours, result.actual_end_hours) == (0.0, 10.0)


@pytest.mark.parametrize("source", ["controller", "reconstructed"])
def test_a_ledger_derived_volume_is_an_incompatible_result(source):
    readings = {role: values for role, values in READINGS.items() if role != "vessel_mass"}
    result = _evaluate(readings | {"volume": (1.0, 1.4)}, {"volume_source": source})
    assert (result.outcome, result.reason, result.role, result.value) == (
        "incompatible",
        "end_mass_not_independent",
        "volume",
        None,
    )


def test_an_independent_ungassed_volume_closes_with_a_measured_density():
    readings = {role: values for role, values in READINGS.items() if role != "vessel_mass"}
    result = _evaluate(
        readings | {"volume": (0.970873786408, 1.362330097087)},
        {
            "volume_source": "measured",
            "volume_reading": "ungassed_volume",
            "density": {
                "g_per_l": 1030,
                "window": {"kind": "interval", "start_hours": 0, "end_hours": 10},
            },
        },
    )
    assert result.outcome == "value"
    assert result.value == pytest.approx(1.0)


def test_an_undeclared_carbon_dioxide_term_keeps_evidence_with_no_value():
    result = _evaluate(
        {role: values for role, values in READINGS.items() if role != "carbon_dioxide_release"}
    )
    assert (result.outcome, result.reason, result.value) == ("missing", "partial_coverage", None)
    assert isinstance(result.mass_closure, MassClosure)
    assert result.mass_closure.closure == pytest.approx(1.039196, abs=5e-7)
    assert result.mass_closure.calculated_end_mass_g == pytest.approx(1458.2)
    assert result.mass_closure.missing_terms == ("carbon_dioxide",)


def test_a_scale_requires_an_explicit_tare():
    with pytest.raises(ValidationError, match="requires tare_g"):
        _evaluate(parameters={key: value for key, value in SCALE.items() if key != "tare_g"})


def test_an_overflowing_mass_difference_has_no_publishable_value():
    result = _evaluate(
        {
            "vessel_mass": (1e308, 1.6e308),
            "oxygen_uptake": (0.0, 0.0),
            "carbon_dioxide_release": (0.0, 1e308),
            "mass_removed": (0.0, 1.6e308),
        }
    )
    assert (result.reason, result.value) == ("non_finite_value", None)


def test_gas_form_totals_use_the_declared_signs_and_retain_gas_evidence():
    result = _evaluate(
        READINGS | {"oxygen_uptake": (0.0, -40.0), "carbon_dioxide_release": (0.0, -55.0)},
        gas_form=True,
    )
    assert result.value == pytest.approx(1.0)
    assert result.gas is not None
    assert result.gas.net_oxygen_uptake_g.values[-1] == pytest.approx(40.0)
