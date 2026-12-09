"""closure:v1 through the evaluator, on the hand-built runs of ``test_reactor_elements``.

Every expected value is worked out by hand in moles. An input's grams are moles times the
molar mass of its species' formula, and the vessel holds one litre throughout.
"""

from dataclasses import replace
from re import escape
from uuid import UUID

import pytest

from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity
from app.schemas.balance_specs import BalanceSelection, ScientificSpecV2, spec_inputs
from app.services.balance.evaluator.results import BalanceInputAccounting, BalanceReason
from app.services.balance.kernel.elements import Basis, Coverage
from app.services.balance.kernel.record import VolumeSource, WithdrawalSource
from app.services.balance.kernel.refusals import RefusalReason
from app.services.scientific_methods import (
    Outcome,
    ReasonCode,
    ResolvedInterval,
    Unresolved,
)
from tests.scientific_balance_fixtures import evaluate_fixture as evaluate_balance_fixture
from tests.scientific_closure_fixtures import (
    ANAEROBIC,
    CARBON_DIOXIDE,
    GLUCOSE_FED,
    IDENTITIES,
    LITRE,
    NITROGEN,
    RATES,
    SIX_PLACES,
    SPECIES,
    TOTALS,
    VOLUME,
)
from tests.scientific_closure_fixtures import (
    close as _close,
)
from tests.scientific_closure_fixtures import (
    closure_spec as _closure_spec,
)
from tests.scientific_closure_fixtures import (
    composition_gas as _composition,
)
from tests.scientific_closure_fixtures import (
    constant_series as _flat,
)
from tests.scientific_closure_fixtures import evaluate_fixture as evaluate_closure_fixture
from tests.scientific_closure_fixtures import (
    grams as _g,
)
from tests.scientific_closure_fixtures import (
    metric_ref as _ref,
)
from tests.scientific_closure_fixtures import (
    run_input as _input,
)
from tests.scientific_closure_fixtures import (
    run_inputs as _run_inputs,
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
        "species.0.concentration",
        "species.0.delivered",
        "species.1.concentration",
        "species.2.concentration",
        "species.3.removed",
    ]
    assert result.accounting["species.3.removed"] == BalanceInputAccounting(included=3)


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
        evaluate_closure_fixture(spec, inputs, IDENTITIES, no_formula)
    with pytest.raises(ValueError, match="evaluate_closure"):
        evaluate_balance_fixture(spec, inputs)
    with pytest.raises(ValueError, match="entry inputs"):
        evaluate_closure_fixture(spec, {}, IDENTITIES, SPECIES)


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
            evaluate_closure_fixture(spec, inputs, IDENTITIES, SPECIES)
        assert str(refused.value) == (
            "the metrics do not fit the spec: "
            "{'species.3': 'carbon dioxide removal requires the flow_only sort'}"
        )
    else:
        result = evaluate_closure_fixture(spec, inputs, IDENTITIES, SPECIES)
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
    inputs = _run_inputs(run)

    start, end = window
    for selection in (
        {"kind": "all"},
        {"kind": "interval", "start_hours": start, "end_hours": end},
    ):
        payload["selection"]["window"] = selection
        spec = ScientificSpecV2.model_validate(payload)
        result = evaluate_closure_fixture(spec, inputs, IDENTITIES, catalogue, volume=volume)
        assert (result.outcome, result.reason, result.role, result.time_hours, result.value) == (
            "incompatible",
            "decreasing_counter",
            role,
            hour,
            None,
        )
        assert result.accounting[role] == BalanceInputAccounting(included=included)


@pytest.mark.parametrize(
    ("code", "role", "defect"),
    [
        pytest.param("carbon_dioxide", "removed", "nonfinite", id="co2-infinity"),
        pytest.param("ethanol", "concentration", "nonfinite", id="ethanol-infinity"),
        pytest.param("carbon_dioxide", "removed", "acquisition", id="co2-unresolved"),
    ],
)
def test_zero_weight_species_keeps_nitrogen_closure_and_accounting(code, role, defect):
    points = {
        "nonfinite": [(0, 0.0), (10, float("inf"))],
        "acquisition": [],
    }[defect]
    run = NITROGEN | {code: {role: points}}
    spec, inputs = _closure_spec("nitrogen", run), _run_inputs(run)
    unused = f"species.2.{role}"
    if defect == "acquisition":
        inputs[unused] = replace(
            inputs[unused], acquisition=Unresolved(ReasonCode.ACQUISITION_NONE_ELIGIBLE)
        )

    result = evaluate_closure_fixture(spec, inputs, IDENTITIES, SPECIES)
    assert (result.outcome, result.reason, result.role) == (Outcome.VALUE, None, None)
    # Biomass retains 0.475 × 0.2 = 0.095 mol N of the 0.1 mol fed.
    assert result.value == pytest.approx(0.95, abs=1e-9)
    assert (result.actual_start_hours, result.actual_end_hours) == (0, 10)
    assert (
        result.accounting[unused]
        == {
            "nonfinite": BalanceInputAccounting(included=1, non_finite=1),
            "acquisition": BalanceInputAccounting(),
        }[defect]
    )

    required = "species.1.concentration"
    inputs[required] = inputs[unused]
    control = evaluate_closure_fixture(spec, inputs, IDENTITIES, SPECIES)
    assert (control.outcome, control.reason, control.role) == {
        "nonfinite": (Outcome.INCOMPATIBLE, ReasonCode.NON_FINITE_VALUE, required),
        "acquisition": (Outcome.MISSING, ReasonCode.ACQUISITION_NONE_ELIGIBLE, required),
    }[defect]


def test_zero_weight_species_must_share_the_phase_instance():
    run = NITROGEN | {"ethanol": {"concentration": [(0, 0.0), (10, 1.0)]}}
    spec = _closure_spec("nitrogen", run).model_copy(
        update={
            "selection": BalanceSelection.model_validate(
                {
                    "window": {
                        "kind": "phase",
                        "phase": {"policy": "unique_phase_type:v1", "phase_type": "batch"},
                    }
                }
            )
        }
    )
    phase = ResolvedInterval(UUID(int=500), 0, 10)
    inputs = {key: replace(value, window_instance=phase) for key, value in _run_inputs(run).items()}
    role = "species.2.concentration"
    inputs[role] = replace(inputs[role], window_instance=ResolvedInterval(phase.phase_id, 1, 9))

    with pytest.raises(ValueError, match="every input of one run carries the same phase instance"):
        evaluate_closure_fixture(spec, inputs, IDENTITIES, SPECIES)


@pytest.mark.parametrize("unit", ["resolved", "unresolved"])
def test_contradictory_binding_raises_whatever_the_unit(unit):
    run = NITROGEN | {"ethanol": {"concentration": [(0, 0.0), (10, 1.0)]}}
    inputs = _run_inputs(run)
    role = "species.2.concentration"
    declaration = _closure_spec("nitrogen", run).model_dump()
    declaration["species"][2]["inputs"]["concentration"]["acquisition_selection"] = {
        "policy": "explicit_per_run:v1",
        "bindings": [{"run_id": inputs[role].run_id, "acquisition_id": UUID(int=900)}],
    }
    spec = ScientificSpecV2.model_validate(declaration)
    if unit == "unresolved":
        inputs[role] = replace(
            inputs[role], values_unit_id=Unresolved(ReasonCode.OUTPUT_UNIT_INCOMPATIBLE)
        )
    with pytest.raises(ValueError, match="contradicts the explicit binding"):
        evaluate_closure_fixture(spec, inputs, IDENTITIES, SPECIES)


@pytest.mark.parametrize(
    ("gas", "role", "outcome", "reason", "buckets"),
    [
        pytest.param(
            _composition(),
            "gas.outlet.oxygen",
            Outcome.INCOMPATIBLE,
            ReasonCode.NON_FINITE_VALUE,
            BalanceInputAccounting(included=2, non_finite=1),
            id="composition-infinity",
        ),
        pytest.param(
            RATES,
            "gas.oxygen_uptake.rate",
            Outcome.MISSING,
            ReasonCode.ACQUISITION_NONE_ELIGIBLE,
            BalanceInputAccounting(),
            id="rate-unresolved",
        ),
    ],
)
def test_nitrogen_uses_liquid_when_gas_readings_fail(gas, role, outcome, reason, buckets):
    declaration, points = gas
    spec = _closure_spec("nitrogen", NITROGEN, gas=declaration)
    inputs = _run_inputs(NITROGEN, points)
    if reason is ReasonCode.NON_FINITE_VALUE:
        broken = _input([(0, 0.2095), (5, float("inf")), (10, 0.2095)])
    else:
        broken = replace(_input([]), acquisition=Unresolved(reason))

    result = evaluate_closure_fixture(spec, inputs | {role: broken}, IDENTITIES, SPECIES)
    assert (result.outcome, result.reason, result.role) == (Outcome.VALUE, None, None)
    # Biomass retains 0.095 mol N of the 0.1 mol fed.
    assert result.value == pytest.approx(0.95, abs=1e-9)
    assert result.gas is None
    assert result.accounting[role] == buckets

    metric = spec_inputs(spec)[role].metric_id
    with pytest.raises(ValueError, match=role):
        evaluate_closure_fixture(
            spec, inputs, IDENTITIES | {metric: MetricIdentity("volume", None)}, SPECIES
        )
    for element in ("carbon", "electrons"):
        spec = _closure_spec(element, ANAEROBIC, gas=declaration)
        control = evaluate_closure_fixture(
            spec, _run_inputs(ANAEROBIC, points) | {role: broken}, IDENTITIES, SPECIES
        )
        assert (control.outcome, control.reason, control.role) == (outcome, reason, role)


@pytest.mark.parametrize(
    ("form", "dimensioned_role"),
    [
        pytest.param("composition", None, id="inlet-and-outlet-fractions"),
        pytest.param("composition", "gas.lines.air.flow", id="inlet-flow"),
        pytest.param("composition", "gas.outlet.flow", id="outlet-flow"),
        pytest.param("rates", "gas.oxygen_uptake.rate", id="rate"),
        pytest.param("rates", "gas.oxygen_uptake.divided_by", id="divisor-volume"),
        pytest.param("totals", "gas.oxygen_uptake.total", id="total"),
        pytest.param("composition", "species.0.concentration", id="concentration"),
    ],
)
def test_only_mole_fraction_inputs_accept_dimensionless_identity(form, dimensioned_role):
    glucose = _g("glucose", 1.0)
    run = {"glucose": {"concentration": [(0, glucose), (10, glucose)]}}
    identities = IDENTITIES
    if form == "rates":
        gas, points = RATES
        gas = gas | {"oxygen_uptake": gas["oxygen_uptake"] | {"divided_by": _ref(VOLUME)}}
        points = points | {"gas.oxygen_uptake.divided_by": LITRE}
    elif form == "totals":
        gas, points = TOTALS
    else:
        gas, points = _composition()
        inlet_co2 = UUID(int=300)
        gas["lines"]["air"]["carbon_dioxide"] = _ref(inlet_co2)
        points["gas.lines.air.carbon_dioxide"] = _flat(0.0)
        identities = identities | {
            inlet_co2: MetricIdentity("inlet_gas_fraction", "carbon_dioxide")
        }

    spec = _closure_spec("carbon", run, gas=gas)
    inputs = _run_inputs(run, points)
    if form == "composition":
        for flow in ("gas.lines.air.flow", "gas.outlet.flow"):
            inputs[flow] = replace(inputs[flow], values_unit_id=UUID(int=301))

    if dimensioned_role is not None:
        inputs[dimensioned_role] = replace(
            inputs[dimensioned_role], values_unit_id=None, values_dimensionless=True
        )
        with pytest.raises(ValueError, match=f"{escape(dimensioned_role)} values are in"):
            evaluate_closure_fixture(spec, inputs, identities, SPECIES)
        return

    for fraction in (
        "gas.lines.air.carbon_dioxide",
        "gas.outlet.oxygen",
        "gas.outlet.carbon_dioxide",
    ):
        inputs[fraction] = replace(inputs[fraction], values_unit_id=None, values_dimensionless=True)
    result = evaluate_closure_fixture(spec, inputs, identities, SPECIES)
    assert (result.outcome, result.reason, result.value) == (
        Outcome.MISSING,
        RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE,
        None,
    )
    assert result.closure is not None
    assert result.closure.totals.unaccounted_mol == pytest.approx(-1.8)
