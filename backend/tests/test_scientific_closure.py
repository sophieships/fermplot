"""closure:v1 through the evaluator, on the hand-built runs of ``test_reactor_elements``.

Every expected value is worked out by hand in moles. An input's grams are moles times the
molar mass of its species' formula, and the vessel holds one litre throughout.
"""

from itertools import product
from uuid import UUID

import pytest

from app.core.composition import FormulaKind, molar_mass, read_formula
from app.schemas.balance_specs import (
    MetricIdentity,
    ScientificSpecV2,
    SpeciesIdentity,
    entry_key,
)
from app.services.reactor_balance import RefusalReason
from app.services.reactor_elements import Basis, Coverage
from app.services.reactor_record import VolumeSource, WithdrawalSource
from app.services.scientific_balance import BalanceReason, evaluate_balance
from app.services.scientific_closure import evaluate_closure
from app.services.scientific_methods import (
    Observation,
    ObservationAccounting,
    Outcome,
    ResolvedAcquisition,
    RunEvaluationInput,
)

RUN, ACQUISITION, VOLUME = (UUID(int=index) for index in range(1, 4))
SIX_PLACES = 5e-7
FORMULAS = {
    "glucose": read_formula("C6H12O6", FormulaKind.MOLECULAR),
    "ethanol": read_formula("C2H6O", FormulaKind.MOLECULAR),
    "biomass": read_formula("CH1.8O0.5N0.2", FormulaKind.EMPIRICAL),
    "ammonium": read_formula("NH4", FormulaKind.MOLECULAR, charge=1),
    "carbon_dioxide": read_formula("CO2", FormulaKind.MOLECULAR),
    "oxygen": read_formula("O2", FormulaKind.MOLECULAR),
}
SPECIES = {code: SpeciesIdentity(formula, "not_known") for code, formula in FORMULAS.items()}
KINDS = {
    "concentration": "concentration",
    "delivered": "cumulative_amount_delivered",
    "removed": "cumulative_amount_removed",
}
METRICS = {pair: UUID(int=100 + index) for index, pair in enumerate(product(FORMULAS, KINDS))}
GAS_KINDS = {
    "air": ("inlet_gas_flow", None),
    "air_setpoint": ("inlet_gas_flow_setpoint", None),
    "off_gas": ("outlet_gas_flow", None),
    "o2_out": ("outlet_gas_fraction", "oxygen"),
    "co2_out": ("outlet_gas_fraction", "carbon_dioxide"),
    "o2_total": ("cumulative_net_gas_exchange", "oxygen"),
    "co2_total": ("cumulative_net_gas_exchange", "carbon_dioxide"),
    "our": ("volumetric_consumption_rate", "oxygen"),
    "cer": ("volumetric_evolution_rate", "carbon_dioxide"),
}
GAS_METRICS = {name: UUID(int=200 + index) for index, name in enumerate(GAS_KINDS)}
IDENTITIES = (
    {VOLUME: MetricIdentity("volume", None)}
    | {metric: MetricIdentity(KINDS[role], code) for (code, role), metric in METRICS.items()}
    | {
        GAS_METRICS[name]: MetricIdentity(
            *kind, canonical_symbol="mol/h" if name in {"air", "air_setpoint", "off_gas"} else None
        )
        for name, kind in GAS_KINDS.items()
    }
)
LITRE = [(0, 1.0), (5, 1.0), (10, 1.0)]


def _g(code, moles):
    return moles * molar_mass(FORMULAS[code])


def _counter(code, moles):
    return [(0, 0.0), (5, _g(code, moles / 2)), (10, _g(code, moles))]


GLUCOSE_FED = {"concentration": [(0, 0.0), (10, 0.0)], "delivered": _counter("glucose", 1.0)}
ANAEROBIC = {
    "glucose": GLUCOSE_FED,
    "ethanol": {"concentration": [(0, 0.0), (10, _g("ethanol", 1.8))]},
    "biomass": {"concentration": [(0, 0.0), (10, _g("biomass", 0.5))]},
}
CARBON_DIOXIDE = {"carbon_dioxide": {"removed": _counter("carbon_dioxide", 1.8)}}
NITROGEN = {
    "ammonium": {"concentration": [(0, 0.0), (10, 0.0)], "delivered": _counter("ammonium", 0.1)},
    "biomass": {"concentration": [(0, 0.0), (10, _g("biomass", 0.475))]},
}


def _input(points):
    return RunEvaluationInput(
        run_id=RUN,
        acquisition=ResolvedAcquisition(ACQUISITION),
        values_unit_id=VOLUME,
        observations=[
            Observation(
                origin_id=str(index),
                acquisition_id=ACQUISITION,
                quality="good",
                value=value,
                time_hours=time,
            )
            for index, (time, value) in enumerate(points)
        ],
    )


def _ref(metric):
    return {"metric_id": str(metric), "source_kind": "measurements"}


def _flat(value):
    return [(time, value) for time, _ in LITRE]


def _composition(fraction_basis="dry", flow="air", off_gas=None):
    line = {
        "flow": _ref(GAS_METRICS[flow]),
        "flow_basis": "dry",
        "fraction_basis": "dry",
        "oxygen": {"constant": 0.2095},
        "carbon_dioxide": {"constant": 0.0},
        "inert": None,
        "water": None,
    }
    outlet = {
        "fraction_basis": fraction_basis,
        "oxygen": _ref(GAS_METRICS["o2_out"]),
        "carbon_dioxide": _ref(GAS_METRICS["co2_out"]),
        "inert": None,
        "water": None,
        "flow": {"flow": _ref(GAS_METRICS["off_gas"]), "basis": "dry"},
    }
    return {"form": "composition", "lines": {"air": line}, "outlet": outlet}, {
        "gas.lines.air.flow": _flat(1.0),
        "gas.outlet.oxygen": _flat(0.2095),
        "gas.outlet.carbon_dioxide": _flat(0.18),
        "gas.outlet.flow": off_gas or _flat(1.0),
    }


def _exchange(form, field, declared, **parts):
    gas, series = {"form": form}, {}
    for exchange, (metric, sign, points) in parts.items():
        gas[exchange] = {field: _ref(GAS_METRICS[metric]), "sign": sign} | declared
        series[f"gas.{exchange}.{field}"] = points
    return gas, series


TOTALS = _exchange(
    "totals",
    "total",
    {},
    oxygen_uptake=("o2_total", "as_named", _flat(0.0)),
    carbon_dioxide_release=(
        "co2_total",
        "reversed",
        [(t, -grams) for t, grams in _counter("carbon_dioxide", 1.8)],
    ),
)
RATES = _exchange(
    "rates",
    "rate",
    {"divided_by": {"constant": 1.0}},
    oxygen_uptake=("our", "as_named", _flat(0.0)),
    carbon_dioxide_release=("cer", "as_named", _flat(0.18)),
)


def _closure_spec(element, run, absent=(), gas=None):
    species = []
    for code, inputs in run.items():
        entry = {"inputs": {role: _ref(METRICS[code, role]) for role in inputs}}
        species.append(entry if "concentration" in inputs else entry | {"sort": "flow_only"})
    return ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {"volume": _ref(VOLUME)},
            "species": species,
            "absent_gases": list(absent),
            "gas": gas,
            "calculation": {
                "method": "closure:v1",
                "parameters": {"element": element, "max_bracket_gap_hours": 5},
            },
        }
    )


def _run_inputs(run, gas_series=None):
    return (
        {"volume": _input(LITRE)}
        | {
            entry_key(index, role): _input(points)
            for index, inputs in enumerate(run.values())
            for role, points in inputs.items()
        }
        | {key: _input(points) for key, points in (gas_series or {}).items()}
    )


def _close(element, run, absent=(), gas=(None, None)):
    form, series = gas
    return evaluate_closure(
        _closure_spec(element, run, absent, form), _run_inputs(run, series), IDENTITIES, SPECIES
    )


@pytest.mark.core
def test_a_nitrogen_closure_needs_no_gas_and_reads_what_the_biomass_took_up():
    result = _close("nitrogen", NITROGEN)
    assert result.outcome is Outcome.VALUE, result
    assert result.value == pytest.approx(0.95, abs=1e-9)
    assert result.closure.totals.unaccounted_mol == pytest.approx(0.005, abs=1e-9)
    assert (result.actual_start_hours, result.actual_end_hours) == (0, 10)


@pytest.mark.core
def test_without_carbon_dioxide_the_carbon_closure_is_partial_over_the_terms_it_counted():
    result = _close("carbon", ANAEROBIC)
    assert (result.outcome, result.reason, result.value) == (
        Outcome.MISSING,
        BalanceReason.PARTIAL_COVERAGE,
        None,
    )
    assert result.closure.totals.closure == pytest.approx(0.683333, abs=SIX_PLACES)
    assert result.closure.totals.unaccounted_mol == pytest.approx(1.9, abs=1e-9)
    assert result.closure.missing_terms == ("carbon_dioxide",)


@pytest.mark.core
@pytest.mark.parametrize(
    ("element", "run", "absent", "expected"),
    [
        ("carbon", ANAEROBIC | CARBON_DIOXIDE, (), 0.983333),
        ("carbon", ANAEROBIC, ("carbon_dioxide",), 0.683333),
        ("electrons", ANAEROBIC | CARBON_DIOXIDE, ("oxygen",), 0.9875),
    ],
)
def test_a_gas_given_as_a_series_or_declared_absent_completes_the_closure(
    element, run, absent, expected
):
    result = _close(element, run, absent)
    assert result.outcome is Outcome.VALUE, result
    assert result.value == pytest.approx(expected, abs=SIX_PLACES)


def test_an_electron_closure_with_no_oxygen_term_is_partial_and_names_it():
    result = _close("electrons", ANAEROBIC)
    assert (result.outcome, result.reason) == (Outcome.MISSING, BalanceReason.PARTIAL_COVERAGE)
    assert result.closure.missing_terms == ("oxygen",)


def test_the_evidence_names_each_basis_the_sources_and_every_input_s_buckets():
    result = _close("carbon", ANAEROBIC | CARBON_DIOXIDE)
    closure = result.closure
    assert closure.basis == dict.fromkeys(ANAEROBIC | CARBON_DIOXIDE, Basis.BROTH)
    assert (closure.volume_source, closure.withdrawal_source) == (
        VolumeSource.MEASURED,
        WithdrawalSource.NOT_SUPPLIED,
    )
    assert closure.totals.oxygen_mol == 0
    assert result.interval_withheld == "not_propagated_through_balance"
    assert list(result.accounting) == [
        "volume",
        "species.0.concentration",
        "species.0.delivered",
        "species.1.concentration",
        "species.2.concentration",
        "species.3.removed",
    ]
    assert result.accounting["species.3.removed"] == ObservationAccounting(included=3)


@pytest.mark.parametrize(
    ("run", "element", "reason", "outcome", "role"),
    [
        (
            ANAEROBIC | {"glucose": GLUCOSE_FED | {"delivered": [(0, 1.0), (5, 0.5), (10, 2.0)]}},
            "carbon",
            RefusalReason.DECREASING_COUNTER,
            Outcome.INCOMPATIBLE,
            "species.0.delivered",
        ),
        (
            ANAEROBIC | {"carbon_dioxide": {"removed": [(0, 0.0), (5, 1.0), (5, 2.0), (10, 3.0)]}},
            "carbon",
            RefusalReason.REPEATED_TIME,
            Outcome.AMBIGUOUS,
            "species.3.removed",
        ),
        (
            ANAEROBIC | {"carbon_dioxide": {"removed": [(0, 0.0), (2, 0.0), (12, 3.0)]}},
            "carbon",
            RefusalReason.BRACKET_TOO_WIDE,
            Outcome.MISSING,
            "species.3.removed",
        ),
        (
            NITROGEN | {"ammonium": {"concentration": [(0, 0.0), (10, 0.0)]}},
            "nitrogen",
            RefusalReason.NON_POSITIVE_INPUT,
            Outcome.INCOMPATIBLE,
            None,
        ),
    ],
)
def test_a_refusal_is_a_no_result_reason_with_the_input_that_decided_it(
    run, element, reason, outcome, role
):
    result = _close(element, run)
    assert (result.outcome, result.reason, result.role) == (outcome, reason, role)
    assert result.closure is None


def test_a_spec_whose_metrics_do_not_fit_or_whose_method_is_not_a_closure_is_a_caller_defect():
    spec, inputs = _closure_spec("nitrogen", NITROGEN), _run_inputs(NITROGEN)
    no_formula = SPECIES | {"biomass": SpeciesIdentity(None, "not_known")}
    with pytest.raises(ValueError, match="species biomass has no formula"):
        evaluate_closure(spec, inputs, IDENTITIES, no_formula)
    with pytest.raises(ValueError, match="evaluate_closure"):
        evaluate_balance(spec, inputs)
    with pytest.raises(ValueError, match="entry inputs"):
        evaluate_closure(spec, {"volume": inputs["volume"]}, IDENTITIES, SPECIES)


@pytest.mark.core
@pytest.mark.parametrize(
    "gas", [_composition(), TOTALS, RATES], ids=["composition", "totals", "rates"]
)
def test_each_gas_form_gives_the_carbon_dioxide_and_oxygen_that_close_the_run(gas):
    carbon = _close("carbon", ANAEROBIC, gas=gas)
    electrons = _close("electrons", ANAEROBIC, gas=gas)
    assert (carbon.outcome, electrons.outcome) == (Outcome.VALUE, Outcome.VALUE), carbon
    assert carbon.value == pytest.approx(0.983333, abs=SIX_PLACES)
    assert electrons.value == pytest.approx(0.9875, abs=SIX_PLACES)
    assert carbon.gas.form == gas[0]["form"]


@pytest.mark.core
def test_a_gas_refusal_refuses_carbon_and_never_nitrogen():
    unresolved = _composition(fraction_basis="wet")
    nitrogen = _close("nitrogen", NITROGEN, gas=unresolved)
    assert nitrogen.outcome is Outcome.VALUE, nitrogen
    assert nitrogen.value == pytest.approx(0.95, abs=1e-9)
    assert list(nitrogen.accounting)[-4:] == [
        "gas.lines.air.flow",
        "gas.outlet.oxygen",
        "gas.outlet.carbon_dioxide",
        "gas.outlet.flow",
    ]
    carbon = _close("carbon", NITROGEN, gas=unresolved)
    assert (carbon.outcome, carbon.reason, carbon.role) == (
        Outcome.MISSING,
        RefusalReason.GAS_BASIS_UNRESOLVED,
        "gas",
    )


def test_a_setpoint_line_is_named_and_a_gas_gap_is_refused_as_the_gas_form():
    setpoint = _close("carbon", ANAEROBIC, gas=_composition(flow="air_setpoint"))
    assert setpoint.gas.setpoint_lines == ("air",)
    gap = _close("carbon", ANAEROBIC, gas=_composition(off_gas=[(0, 1.0), (2, 1.0), (12, 1.0)]))
    assert (gap.outcome, gap.reason, gap.role) == (
        Outcome.MISSING,
        RefusalReason.BRACKET_TOO_WIDE,
        "gas",
    )


@pytest.mark.core
@pytest.mark.parametrize("sort", ["flow_only", "unassayed"])
def test_carbon_dioxide_removal_requires_flow_only(sort):
    run = ANAEROBIC | CARBON_DIOXIDE
    payload = _closure_spec("carbon", run).model_dump(mode="json")
    payload["species"][3]["sort"] = sort
    spec = ScientificSpecV2.model_validate(payload)
    inputs = _run_inputs(run)

    if sort == "unassayed":
        with pytest.raises(
            ValueError, match="carbon dioxide removal requires the flow_only sort"
        ) as refused:
            evaluate_closure(spec, inputs, IDENTITIES, SPECIES)
        assert str(refused.value) == (
            "the metrics do not fit the spec: "
            "{'species.3': 'carbon dioxide removal requires the flow_only sort'}"
        )
    else:
        result = evaluate_closure(spec, inputs, IDENTITIES, SPECIES)
        assert result.outcome is Outcome.VALUE
        assert result.closure is not None
        assert result.closure.coverage is Coverage.COMPLETE
        # The 6 mol C fed leave 3.6 in ethanol, 0.5 in biomass, and 1.8 as CO2.
        assert result.value == pytest.approx(0.9833333333333333)
        assert result.closure.terms["carbon_dioxide"].removed_mol == pytest.approx(1.8)


@pytest.mark.parametrize(
    ("element", "feed", "run", "absent", "window", "role", "hour", "included"),
    [
        # The counter drops from 18.0156 to 9.0078 between hours 0 and 1.
        pytest.param(
            "carbon",
            "glucose",
            {
                "biomass": {"concentration": [(2, 0.0), (3, 12.31315)]},
                "glucose": {"delivered": [(0, 18.0156), (1, 9.0078), (2, 18.0156), (3, 18.0156)]},
            },
            ("carbon_dioxide",),
            (2, 3),
            "species.1.delivered",
            0,
            4,
            id="glucose",
        ),
        # The counter drops from 3 to 1 between hours 1 and 2.
        pytest.param(
            "nitrogen",
            "ammonium",
            {
                "ammonium": {"delivered": [(0, 0), (1, 3), (2, 1), (5, 1), (10, 1)]},
                "biomass": {"concentration": [(0, 0), (5, 1), (10, 1)]},
            },
            (),
            (5, 10),
            "species.0.delivered",
            1,
            5,
            id="ammonium",
        ),
    ],
)
def test_unassayed_delivery_checks_opening_inventory_history(
    element, feed, run, absent, window, role, hour, included
):
    payload = _closure_spec(element, run, absent).model_dump()
    payload["species"][list(run).index(feed)]["sort"] = "unassayed"
    catalogue = SPECIES | {feed: SpeciesIdentity(SPECIES[feed].formula, "yes")}
    volume = [(time, 1.0) for time, _ in run["biomass"]["concentration"]]
    inputs = _run_inputs(run) | {"volume": _input(volume)}

    start, end = window
    for selection in (
        {"kind": "all"},
        {"kind": "interval", "start_hours": start, "end_hours": end},
    ):
        payload["selection"]["window"] = selection
        spec = ScientificSpecV2.model_validate(payload)
        result = evaluate_closure(spec, inputs, IDENTITIES, catalogue)
        assert (result.outcome, result.reason, result.role, result.time_hours, result.value) == (
            "incompatible",
            "decreasing_counter",
            role,
            hour,
            None,
        )
        assert result.accounting[role] == ObservationAccounting(included=included)
