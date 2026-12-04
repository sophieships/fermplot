"""The gas form of a closure spec: every declaration stated, and each flow a process flow.

The composition is the wet outlet of the gas-basis checks: one ``air`` line and an outlet
with a measured water fraction and a measured outlet flow.
"""

from dataclasses import replace
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.core.composition import FormulaKind, read_formula
from app.schemas.balance_specs import (
    MetricIdentity,
    ScientificSpecV2,
    SpeciesIdentity,
    balance_role_problems,
)
from app.services.reactor_balance import RefusalReason
from app.services.scientific_closure import evaluate_closure
from app.services.scientific_methods import ObservationAccounting, Outcome, ReasonCode, Unresolved
from tests import scientific_closure_fixtures as closure

KINDS = {
    "volume": ("volume", None),
    "biomass": ("concentration", "biomass"),
    "air": ("inlet_gas_flow", None),
    "air_setpoint": ("inlet_gas_flow_setpoint", None),
    "off_gas": ("outlet_gas_flow", None),
    "sample_flow": ("analyser_sample_flow", None),
    "o2_out": ("outlet_gas_fraction", "oxygen"),
    "co2_out": ("outlet_gas_fraction", "carbon_dioxide"),
    "h2o_out": ("outlet_gas_fraction", "water"),
    "n2_out": ("outlet_gas_fraction", "dinitrogen"),
    "o2_in": ("inlet_gas_fraction", "oxygen"),
    "our": ("volumetric_consumption_rate", "oxygen"),
    "cer": ("volumetric_evolution_rate", "carbon_dioxide"),
    "vessel_cer": ("vessel_evolution_rate", "carbon_dioxide"),
    "co2_removed": ("cumulative_amount_removed", "carbon_dioxide"),
}
METRICS = {name: UUID(int=index) for index, name in enumerate(KINDS, start=1)}
IDENTITIES = {
    METRICS[name]: MetricIdentity(
        *identity,
        canonical_symbol="mol/h"
        if name in {"air", "air_setpoint", "off_gas", "sample_flow"}
        else None,
    )
    for name, identity in KINDS.items()
}
SPECIES = {
    code: SpeciesIdentity(read_formula(text, FormulaKind.MOLECULAR), "not_known")
    for code, text in (("oxygen", "O2"), ("carbon_dioxide", "CO2"))
} | {"biomass": SpeciesIdentity(read_formula("CH1.8O0.5N0.2", FormulaKind.EMPIRICAL), "no")}


def _ref(name):
    return {"metric_id": str(METRICS[name]), "source_kind": "measurements"}


def _air(**changes):
    line = {
        "flow": _ref("air"),
        "flow_basis": "dry",
        "fraction_basis": "dry",
        "oxygen": {"constant": 0.2095},
        "carbon_dioxide": {"constant": 0.0004},
        "inert": None,
        "water": None,
    }
    return line | changes


def _outlet(**changes):
    outlet = {
        "fraction_basis": "wet",
        "oxygen": _ref("o2_out"),
        "carbon_dioxide": _ref("co2_out"),
        "flow": {"flow": _ref("off_gas"), "basis": "wet"},
        "inert": None,
        "water": _ref("h2o_out"),
    }
    return outlet | changes


def _composition(line=None, outlet=None):
    return {"form": "composition", "lines": {"air": line or _air()}, "outlet": outlet or _outlet()}


def _rate(name, **changes):
    return {"rate": _ref(name), "sign": "as_named", "divided_by": _ref("volume")} | changes


def _rates(**changes):
    return {
        "form": "rates",
        "oxygen_uptake": _rate("our"),
        "carbon_dioxide_release": _rate("cer"),
    } | changes


def _payload(gas, species=None, **overrides):
    payload = {
        "schema_version": 2,
        "inputs": {"volume": _ref("volume")},
        "species": [{"inputs": {"concentration": _ref("biomass")}}] if species is None else species,
        "gas": gas,
        "calculation": {
            "method": "closure:v1",
            "parameters": {"element": "carbon", "max_bracket_gap_hours": 1},
        },
    }
    return payload | overrides


def _problems(gas, **overrides):
    spec = ScientificSpecV2.model_validate(_payload(gas, **overrides))
    return balance_role_problems(spec, IDENTITIES, SPECIES)


def _refused_at(payload):
    with pytest.raises(ValidationError) as refused:
        ScientificSpecV2.model_validate(payload)
    return [error["loc"] for error in refused.value.errors()]


def test_a_composition_and_a_rates_form_whose_metrics_fit_have_no_problems():
    assert _problems(_composition()) == {}
    assert (
        _problems(_composition(outlet=_outlet(flow=None, water=None, fraction_basis="dry"))) == {}
    )
    assert _problems(_rates()) == {}
    per_vessel = _rate("vessel_cer", divided_by=None)
    constant = _rate("our", divided_by={"constant": 2.0})
    assert _problems(_rates(carbon_dioxide_release=per_vessel, oxygen_uptake=constant)) == {}


@pytest.mark.parametrize(
    ("canonical_symbol", "expected"),
    [
        (
            "SL/min 20°C 1 atm",
            {"gas.lines.air.flow": "needs canonical unit mol/h, found 'SL/min 20°C 1 atm'"},
        ),
        ("mol/h", {}),
    ],
)
def test_an_inlet_flow_requires_moles_per_hour(canonical_symbol, expected):
    spec = ScientificSpecV2.model_validate(_payload(_composition()))
    air = METRICS["air"]
    identities = IDENTITIES | {air: IDENTITIES[air]._replace(canonical_symbol=canonical_symbol)}
    assert balance_role_problems(spec, identities, SPECIES) == expected


@pytest.mark.parametrize(
    ("name", "gas", "key"),
    [
        ("off_gas", _composition(), "gas.outlet.flow"),
        ("air_setpoint", _composition(line=_air(flow=_ref("air_setpoint"))), "gas.lines.air.flow"),
    ],
    ids=["measured outlet", "inlet setpoint"],
)
def test_every_gas_flow_role_requires_moles_per_hour(name, gas, key):
    spec = ScientificSpecV2.model_validate(_payload(gas))
    metric = METRICS[name]
    volumetric = IDENTITIES[metric]._replace(canonical_symbol="SL/min 20°C 1 atm")
    assert balance_role_problems(spec, IDENTITIES | {metric: volumetric}, SPECIES) == {
        key: "needs canonical unit mol/h, found 'SL/min 20°C 1 atm'"
    }


@pytest.mark.parametrize(
    ("gas", "named"),
    [
        (
            _composition(outlet={k: v for k, v in _outlet().items() if k != "fraction_basis"}),
            ("outlet", "fraction_basis"),
        ),
        (
            _composition(line={k: v for k, v in _air().items() if k != "flow_basis"}),
            ("air", "flow_basis"),
        ),
        (_composition(line={k: v for k, v in _air().items() if k != "water"}), ("air", "water")),
        (
            _composition(outlet={k: v for k, v in _outlet().items() if k != "flow"}),
            ("outlet", "flow"),
        ),
        (
            _rates(oxygen_uptake={k: v for k, v in _rate("our").items() if k != "sign"}),
            ("oxygen_uptake", "sign"),
        ),
        (
            _rates(oxygen_uptake={k: v for k, v in _rate("our").items() if k != "divided_by"}),
            ("oxygen_uptake", "divided_by"),
        ),
    ],
)
def test_a_gas_form_that_leaves_a_declaration_out_is_refused_and_names_the_stream(gas, named):
    assert any(set(named) <= set(loc) for loc in _refused_at(_payload(gas)))


@pytest.mark.parametrize(
    ("gas", "problems"),
    [
        (
            _composition(line=_air(flow=_ref("sample_flow"))),
            {
                "gas.lines.air.flow": "needs a inlet_gas_flow or inlet_gas_flow_setpoint metric, not analyser_sample_flow"
            },
        ),
        (
            _composition(line=_air(flow=_ref("off_gas"))),
            {
                "gas.lines.air.flow": "needs a inlet_gas_flow or inlet_gas_flow_setpoint metric, not outlet_gas_flow"
            },
        ),
        (
            _composition(outlet=_outlet(flow={"flow": _ref("sample_flow"), "basis": "wet"})),
            {"gas.outlet.flow": "needs a outlet_gas_flow metric, not analyser_sample_flow"},
        ),
        (
            _composition(outlet=_outlet(flow={"flow": _ref("air"), "basis": "wet"})),
            {"gas.outlet.flow": "needs a outlet_gas_flow metric, not inlet_gas_flow"},
        ),
    ],
)
def test_a_flow_argument_binds_only_a_process_flow_of_its_direction(gas, problems):
    assert _problems(gas) == problems


def test_a_setpoint_flow_binds_an_inlet_line():
    assert _problems(_composition(line=_air(flow=_ref("air_setpoint")))) == {}


@pytest.mark.parametrize(
    ("gas", "problems"),
    [
        (
            _composition(line=_air(oxygen=_ref("o2_out"))),
            {"gas.lines.air.oxygen": "needs a inlet_gas_fraction metric, not outlet_gas_fraction"},
        ),
        (
            _composition(outlet=_outlet(oxygen=_ref("co2_out"))),
            {"gas.outlet.oxygen": "is species carbon_dioxide, not oxygen"},
        ),
        (
            _composition(
                outlet=_outlet(inert={"gas": "argon", "fraction": _ref("n2_out")}),
                line=_air(inert={"constant": 0.0093}),
            ),
            {"gas.outlet.inert": "is species dinitrogen, not argon"},
        ),
        (
            _rates(carbon_dioxide_release=_rate("vessel_cer")),
            {
                "gas.carbon_dioxide_release.rate": "needs a volumetric_evolution_rate metric, not vessel_evolution_rate"
            },
        ),
        (
            _rates(carbon_dioxide_release=_rate("cer", divided_by=None)),
            {
                "gas.carbon_dioxide_release.rate": "needs a vessel_evolution_rate metric, not volumetric_evolution_rate"
            },
        ),
        (
            _rates(oxygen_uptake=_rate("our", divided_by=_ref("air"))),
            {"gas.oxygen_uptake.divided_by": "needs a volume metric, not inlet_gas_flow"},
        ),
    ],
)
def test_each_fraction_rate_and_volume_binds_a_metric_of_its_kind_and_gas(gas, problems):
    assert _problems(gas) == problems


def test_a_gas_form_gives_both_gases_and_nothing_else_does():
    removed = [
        {"inputs": {"concentration": _ref("biomass")}},
        {"inputs": {"removed": _ref("co2_removed")}, "sort": "flow_only"},
    ]
    assert _problems(_composition(), species=removed) == {
        "species.1": "is species carbon_dioxide, which the gas form gives"
    }
    assert balance_role_problems(
        ScientificSpecV2.model_validate(_payload(_composition())),
        IDENTITIES,
        SPECIES | {"oxygen": SpeciesIdentity(None, "not_known")},
    ) == {"gas": "species oxygen has no formula"}
    for payload, message in (
        (_payload(_composition(), absent_gases=["oxygen"]), "declares no gas absent"),
        (_payload(_composition(line=_air(inert={"constant": 0.78}))), "inert fraction exactly"),
        (
            _payload(
                _composition(),
                species=[],
                calculation={
                    "method": "net_formation:v1",
                    "parameters": {"max_bracket_gap_hours": 1},
                },
                inputs={"volume": _ref("volume"), "concentration": _ref("biomass")},
            ),
            "or gas form",
        ),
    ):
        with pytest.raises(ValidationError, match=message):
            ScientificSpecV2.model_validate(payload)


@pytest.mark.parametrize(
    ("oxygen", "carbon_dioxide", "inert", "error"),
    [
        pytest.param(
            {"constant": 0.21},
            -0.1,
            0.0,
            "inlet line blend carbon_dioxide",
            id="negative-fraction",
        ),
        pytest.param(
            {"constant": 1.01},
            0.0,
            0.0,
            "inlet line blend oxygen",
            id="fraction-above-one",
        ),
        pytest.param(
            {"constant": 0.95},
            0.18,
            0.0,
            "inlet line blend static mole fractions",
            id="static-total-above-one",
        ),
        pytest.param(
            _ref("o2_in"),
            0.95,
            0.18,
            "inlet line blend static mole fractions",
            id="mixed-static-subtotal-above-one",
        ),
        pytest.param({"constant": 0.09}, 0.32, 0.59, None, id="rounded-total-of-one"),
        pytest.param(_ref("o2_in"), 0.05, 0.70, None, id="valid-mixed-line"),
    ],
)
def test_static_inlet_fractions_fit_their_named_line(oxygen, carbon_dioxide, inert, error):
    gas = _composition(
        _air(inert={"constant": 0.70}),
        _outlet(inert={"gas": "nitrogen", "fraction": _ref("n2_out")}),
    )
    gas["lines"]["blend"] = _air(
        oxygen=oxygen,
        carbon_dioxide={"constant": carbon_dioxide},
        inert={"constant": inert},
    )
    payload = _payload(gas)
    if error is None:
        ScientificSpecV2.model_validate(payload)
    else:
        with pytest.raises(ValidationError, match=error):
            ScientificSpecV2.model_validate(payload)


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

    result = evaluate_closure(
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

    result = evaluate_closure(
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
    assert result.accounting[role] == ObservationAccounting()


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
        (inputs[role], ObservationAccounting(included=3)),
        (unavailable, ObservationAccounting()),
    ):
        result = evaluate_closure(spec, inputs | {role: inert}, identities, closure.SPECIES)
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
        evaluate_closure(spec, inputs, closure.IDENTITIES, closure.SPECIES)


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
            {"concentration": [(0, 180.156), (5, 180.156)]},
            [(0, 0.0), (5, 0.0), (15, 0.0)],
            [(0, 0.0), (5, 0.0), (15, 0.0)],
            # All 6 mol C remains in glucose, and gas adds zero.
            1.0,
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


def test_exterior_divisor_volume_is_ignored_with_or_without_an_exterior_oxygen_gap():
    gas, _ = closure.RATES
    gas = gas | {
        "carbon_dioxide_release": gas["carbon_dioxide_release"]
        | {"divided_by": closure.metric_ref(closure.VOLUME)}
    }
    run = {"glucose": {"concentration": [(0, 180.156), (1, 180.156)]}}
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
        # The divisor is 1 L throughout 0..1 h. Gas exchange is zero, so 6/6 mol C is held.
        assert (result.outcome, result.reason) == (Outcome.VALUE, None)
        assert result.value == pytest.approx(1.0)
