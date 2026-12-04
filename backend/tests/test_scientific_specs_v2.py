"""ScientificSpecV2: the roles and species each balance method reads, its window, quality and gap."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from app.core.composition import FormulaKind, read_formula
from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity, balance_role_problems
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.scientific_specs import ScientificSpecV1
from tests.scientific_closure_fixtures import FORMULAS

VOLUME, SAMPLED, GLUCOSE, GLUCOSE_FED, ETHANOL, BIOMASS, UNCLASSIFIED = (
    UUID(int=index) for index in range(1, 8)
)
CO2_OUT, CO2_FED, CITRATE_FED, EXTRACT, NAMELESS, MOLAR_GLUCOSE, MOLAR_EXTRACT = (
    UUID(int=index) for index in range(8, 15)
)
OD_600, DRY_WEIGHT = UUID(int=15), UUID(int=16)
CATALOGUE = {
    VOLUME: MetricIdentity("volume", None),
    SAMPLED: MetricIdentity("cumulative_volume_withdrawn", None),
    GLUCOSE: MetricIdentity("concentration", "glucose"),
    GLUCOSE_FED: MetricIdentity("cumulative_amount_delivered", "glucose"),
    ETHANOL: MetricIdentity("concentration", "ethanol"),
    BIOMASS: MetricIdentity("amount_in_vessel", "biomass"),
    UNCLASSIFIED: MetricIdentity(None, None),
    CO2_OUT: MetricIdentity("cumulative_amount_removed", "carbon_dioxide"),
    CO2_FED: MetricIdentity("cumulative_amount_delivered", "carbon_dioxide"),
    CITRATE_FED: MetricIdentity("cumulative_amount_delivered", "citrate"),
    EXTRACT: MetricIdentity("concentration", "yeast_extract"),
    NAMELESS: MetricIdentity("concentration", None),
    MOLAR_GLUCOSE: MetricIdentity("concentration", "glucose", molar=True),
    MOLAR_EXTRACT: MetricIdentity("concentration", "yeast_extract", molar=True),
}
SPECIES = {
    "glucose": SpeciesIdentity(read_formula("C6H12O6", FormulaKind.MOLECULAR), "not_known"),
    "ethanol": SpeciesIdentity(read_formula("C2H6O", FormulaKind.MOLECULAR), "not_known"),
    "carbon_dioxide": SpeciesIdentity(read_formula("CO2", FormulaKind.MOLECULAR), "not_known"),
    "citrate": SpeciesIdentity(read_formula("C6H5O7", FormulaKind.MOLECULAR, charge=-3), "no"),
    "yeast_extract": SpeciesIdentity(None, "yes"),
}
OPTICAL_CATALOGUE = CATALOGUE | {
    OD_600: MetricIdentity("optical_density", "biomass"),
    DRY_WEIGHT: MetricIdentity("concentration", "biomass"),
}
YIELD_ROLES = {"volume": VOLUME, "formed_concentration": ETHANOL, "consumed_concentration": GLUCOSE}
PHASE_WINDOW = {
    "kind": "phase",
    "phase": {"policy": "unique_phase_type:v1", "phase_type": "production"},
}


def _ref(metric):
    return {"metric_id": str(metric), "source_kind": "measurements"}


def _entry(sort=None, **inputs):
    entry = {"inputs": {role: _ref(metric) for role, metric in inputs.items()}}
    return entry if sort is None else entry | {"sort": sort}


CARBON = [
    _entry(concentration=GLUCOSE, delivered=GLUCOSE_FED),
    _entry(concentration=ETHANOL),
    _entry("flow_only", removed=CO2_OUT),
]


def _payload(method="yield:v1", roles=None, gap=0.5, **overrides):
    payload = {
        "schema_version": 2,
        "inputs": {
            role: _ref(metric) for role, metric in (YIELD_ROLES if roles is None else roles).items()
        },
        "calculation": {"method": method, "parameters": {"max_bracket_gap_hours": gap}},
    }
    return payload | overrides


def _spec(method="yield:v1", roles=None, **overrides):
    return ScientificSpecV2.model_validate(_payload(method, roles, **overrides))


def _closure_payload(species=CARBON, element="carbon", roles=None, **overrides):
    payload = _payload("closure:v1", roles or {"volume": VOLUME}, species=species, **overrides)
    if element is not None:
        payload["calculation"]["parameters"]["element"] = element
    return payload


def _closure(species=CARBON, **overrides):
    return ScientificSpecV2.model_validate(_closure_payload(species, **overrides))


def test_a_spec_selects_every_good_observation_by_default_and_round_trips():
    spec = _spec()

    dumped = spec.model_dump(mode="json")
    assert dumped["selection"]["window"] == {"kind": "all"}
    assert dumped["selection"]["quality"] == ["good"]
    assert ScientificSpecV2.model_validate(dumped) == spec


def _stored_ref(index):
    return {
        "metric_id": f"00000000-0000-0000-0000-{index:012d}",
        "source_kind": "measurements",
        "acquisition_selection": {"policy": "unique_eligible_acquisition:v1"},
        "assay_method": None,
    }


def test_a_spec_dumps_no_key_for_an_optional_field_left_unset():
    assert _spec().model_dump(mode="json") == {
        "schema_version": 2,
        "inputs": {
            "volume": _stored_ref(1),
            "formed_concentration": _stored_ref(5),
            "consumed_concentration": _stored_ref(3),
        },
        "selection": {
            "window": {"kind": "all"},
            "quality": ["good"],
            "missing_policy": "no_result_with_reason",
        },
        "calculation": {"method": "yield:v1", "parameters": {"max_bracket_gap_hours": 0.5}},
    }


def test_a_closure_dumps_its_species_and_absent_gases_and_no_sort_it_did_not_declare():
    dumped = _closure(
        [_entry(concentration=ETHANOL), _entry("flow_only", removed=CO2_OUT)],
        absent_gases=["oxygen"],
    ).model_dump(mode="json")

    assert (dumped["species"], dumped["absent_gases"], "gas" in dumped) == (
        [
            {"inputs": {"concentration": _stored_ref(5)}},
            {"inputs": {"removed": _stored_ref(8)}, "sort": "flow_only"},
        ],
        ["oxygen"],
        False,
    )


@pytest.mark.parametrize(
    ("method", "roles"),
    [
        (
            "net_formation:v1",
            {
                "volume": VOLUME,
                "sampled_volume": SAMPLED,
                "concentration": GLUCOSE,
                "delivered": GLUCOSE_FED,
            },
        ),
        (
            "yield:v1",
            YIELD_ROLES
            | {
                "sampled_volume": SAMPLED,
                "formed_delivered": GLUCOSE_FED,
                "consumed_delivered": GLUCOSE_FED,
            },
        ),
        (
            "growth_rate_on_amounts:v1",
            {"volume": VOLUME, "sampled_volume": SAMPLED, "concentration": ETHANOL},
        ),
        ("growth_rate_on_amounts:v1", {"volume": VOLUME, "concentration": ETHANOL}),
    ],
)
def test_each_method_takes_its_required_and_optional_roles(method, roles):
    assert set(_spec(method, roles).inputs) == set(roles)


@pytest.mark.parametrize(
    ("method", "roles", "message"),
    [
        (
            "yield:v1",
            {"volume": VOLUME, "formed_concentration": ETHANOL},
            "needs the roles consumed_concentration",
        ),
        ("net_formation:v1", {"concentration": GLUCOSE}, "needs the roles volume"),
        (
            "growth_rate_on_amounts:v1",
            {"volume": VOLUME, "concentration": ETHANOL, "delivered": GLUCOSE_FED},
            "does not read the roles delivered",
        ),
        (
            "net_formation:v1",
            {"volume": VOLUME, "concentration": GLUCOSE, "formed_concentration": ETHANOL},
            "does not read the roles formed_concentration",
        ),
        (
            "net_formation:v1",
            {"volume": VOLUME, "concentration": GLUCOSE, "biomass": BIOMASS},
            "biomass",
        ),
    ],
)
def test_a_missing_or_unread_role_is_refused_by_name(method, roles, message):
    with pytest.raises(ValidationError, match=message):
        _spec(method, roles)


@pytest.mark.parametrize(
    "window",
    [{"kind": "all"}, {"kind": "interval", "start_hours": 1, "end_hours": 4.5}, PHASE_WINDOW],
)
def test_all_interval_and_phase_windows_are_accepted(window):
    assert _spec(selection={"window": window}).selection.window.kind == window["kind"]


def test_an_event_window_is_refused():
    event = {"kind": "event", "event": {"policy": "unique_event_type:v1", "event_type": "feed"}}
    with pytest.raises(ValidationError):
        _spec(selection={"window": event})


def test_quality_applies_as_for_a_single_input_spec():
    spec = _spec(selection={"quality": ["suspect", "good"]})
    assert spec.selection.quality == ("good", "suspect")
    for quality in (["suspect"], ["good", "bad"], []):
        with pytest.raises(ValidationError):
            _spec(selection={"quality": quality})


@pytest.mark.parametrize("gap", [0, 2, 0.25])
def test_a_finite_non_negative_gap_is_accepted(gap):
    assert _spec(gap=gap).calculation.parameters.max_bracket_gap_hours == gap


@pytest.mark.parametrize("gap", [-0.5, float("inf"), float("nan"), True, "0.5", None])
def test_a_gap_that_is_not_a_finite_non_negative_number_is_refused(gap):
    with pytest.raises(ValidationError):
        _spec(gap=gap)


def test_the_gap_has_no_default():
    payload = _payload()
    payload["calculation"] = {"method": "yield:v1", "parameters": {}}
    with pytest.raises(ValidationError, match="max_bracket_gap_hours"):
        ScientificSpecV2.model_validate(payload)
    payload["calculation"] = {"method": "yield:v1"}
    with pytest.raises(ValidationError, match="parameters"):
        ScientificSpecV2.model_validate(payload)


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"schema_version": 1}, id="version-1"),
        pytest.param({"schema_version": True}, id="boolean-version"),
        pytest.param({"schema_version": "2"}, id="string-version"),
        pytest.param({"output": {"unit_id": str(VOLUME)}}, id="output"),
        pytest.param(
            {"input": {"metric_id": str(VOLUME), "source_kind": "measurements"}}, id="single-input"
        ),
    ],
)
def test_a_payload_that_is_not_exactly_version_2_is_refused(overrides):
    with pytest.raises(ValidationError):
        ScientificSpecV2.model_validate(_payload(**overrides))


def test_the_version_is_never_implied_and_the_two_versions_do_not_cross():
    payload = _payload()
    del payload["schema_version"]
    with pytest.raises(ValidationError):
        ScientificSpecV2.model_validate(payload)
    with pytest.raises(ValidationError):
        ScientificSpecV1.model_validate(_payload())


def test_roles_whose_metrics_fit_have_no_problems():
    spec = _spec(roles=YIELD_ROLES | {"sampled_volume": SAMPLED, "consumed_delivered": GLUCOSE_FED})
    assert balance_role_problems(spec, CATALOGUE) == {}


def test_a_metric_of_another_quantity_kind_does_not_fit_its_role():
    spec = _spec(
        "growth_rate_on_amounts:v1",
        {"volume": SAMPLED, "sampled_volume": UNCLASSIFIED, "concentration": BIOMASS},
    )

    problems = balance_role_problems(spec, CATALOGUE)

    assert problems == {
        "volume": "needs a volume metric, not cumulative_volume_withdrawn",
        "sampled_volume": "needs a cumulative_volume_withdrawn metric, not an unclassified one",
        "concentration": "needs a concentration metric, not amount_in_vessel",
    }


def test_a_delivered_metric_names_the_species_of_its_concentration():
    spec = _spec(roles=YIELD_ROLES | {"formed_delivered": GLUCOSE_FED})
    assert balance_role_problems(spec, CATALOGUE) == {
        "formed_delivered": "is species glucose, but formed_concentration is ethanol"
    }
    net = _spec(
        "net_formation:v1", {"volume": VOLUME, "concentration": GLUCOSE, "delivered": GLUCOSE_FED}
    )
    assert balance_role_problems(net, CATALOGUE) == {}


def test_a_yield_of_a_species_on_itself_does_not_fit():
    spec = _spec(
        roles={"volume": VOLUME, "formed_concentration": GLUCOSE, "consumed_concentration": GLUCOSE}
    )
    assert balance_role_problems(spec, CATALOGUE) == {
        "consumed_concentration": "is species glucose, the species formed"
    }


def test_a_yield_can_name_optical_density_as_its_formed_measurement():
    spec = _spec(
        roles={
            "volume": VOLUME,
            "formed_optical_density": OD_600,
            "consumed_concentration": GLUCOSE,
        }
    )
    assert balance_role_problems(spec, OPTICAL_CATALOGUE) == {}


def test_a_yield_requires_a_formed_measurement():
    with pytest.raises(ValidationError, match="yield:v1 needs the roles formed_concentration"):
        _spec(roles={"volume": VOLUME, "consumed_concentration": GLUCOSE})


@pytest.mark.parametrize(
    ("optical_density", "other_roles", "problem"),
    [
        (ETHANOL, {}, "needs a optical_density metric, not concentration"),
        (
            OD_600,
            {"consumed_concentration": DRY_WEIGHT},
            "is species biomass, the species consumed",
        ),
        (
            OD_600,
            {"formed_concentration": ETHANOL},
            "is species biomass, but formed_concentration is ethanol",
        ),
        (
            OD_600,
            {"formed_delivered": GLUCOSE_FED},
            "is species biomass, but formed_delivered is glucose",
        ),
    ],
)
def test_a_yield_checks_the_kind_and_species_of_the_formed_optical_density(
    optical_density, other_roles, problem
):
    roles = {
        "volume": VOLUME,
        "consumed_concentration": GLUCOSE,
        "formed_optical_density": optical_density,
    }
    assert balance_role_problems(_spec(roles=roles | other_roles), OPTICAL_CATALOGUE) == {
        "formed_optical_density": problem
    }


def test_a_metric_missing_from_the_catalogue_facts_is_a_caller_defect():
    with pytest.raises(KeyError):
        balance_role_problems(_spec(), {VOLUME: CATALOGUE[VOLUME]})


def test_a_closure_lists_its_species_by_metric_and_round_trips():
    spec = _closure(
        [*CARBON, _entry("unassayed", delivered=CITRATE_FED)],
        roles={"volume": VOLUME, "sampled_volume": SAMPLED},
        absent_gases=["oxygen"],
    )

    assert ScientificSpecV2.model_validate(spec.model_dump(mode="json")) == spec
    assert balance_role_problems(spec, CATALOGUE, SPECIES) == {}


def test_optical_density_measures_a_closure_species():
    entry = _entry(optical_density=OD_600)
    spec = _closure([entry])
    species = {"biomass": SpeciesIdentity(FORMULAS["biomass"], "not_known")}
    assert balance_role_problems(spec, OPTICAL_CATALOGUE, species) == {}
    with pytest.raises(ValidationError, match="an entry with optical density declares no sort"):
        _closure([entry | {"sort": "flow_only"}])


def test_an_entrys_optical_density_and_dry_weight_measure_one_species():
    spec = _closure([_entry(concentration=GLUCOSE, optical_density=OD_600)])
    assert balance_role_problems(spec, OPTICAL_CATALOGUE, SPECIES) == {
        "species.0": "names the species biomass, glucose, not one"
    }


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (_entry(removed=CO2_OUT), "an entry with no concentration declares flow_only or unassayed"),
        (
            _entry("unassayed", concentration=ETHANOL),
            "an entry with a concentration declares no sort",
        ),
        (_entry("flow_only"), "at least 1 item"),
    ],
)
def test_an_entry_declares_a_sort_exactly_when_it_has_no_concentration(entry, message):
    with pytest.raises(ValidationError, match=message) as refused:
        _closure([*CARBON[:2], entry])
    assert refused.value.errors()[0]["loc"][:2] == ("species", 2)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (_payload(species=[_entry(concentration=ETHANOL)]), "yield:v1 reads no species list"),
        (_payload(absent_gases=["oxygen"]), "yield:v1 reads no species list, absent gas or gas"),
        (_closure_payload([]), "closure:v1 needs a species list"),
        (_closure_payload(absent_gases=["oxygen", "oxygen"]), "must not repeat a gas"),
        (_closure_payload(absent_gases=["nitrogen"]), "absent_gases"),
        (
            _closure_payload(roles={"volume": VOLUME, "concentration": GLUCOSE}),
            "closure:v1 does not read the roles concentration",
        ),
        (_closure_payload(roles={"sampled_volume": SAMPLED}), "closure:v1 needs the roles volume"),
        (_closure_payload(element=None), "element"),
        (_closure_payload(element="oxygen"), "element"),
        (
            _closure_payload(
                calculation={"method": "closure:v1", "parameters": {"element": "carbon"}}
            ),
            "max_bracket_gap_hours",
        ),
    ],
)
def test_a_closure_spec_reads_its_species_element_and_gap_and_nothing_else(payload, message):
    with pytest.raises(ValidationError, match=message):
        ScientificSpecV2.model_validate(payload)


def test_a_closure_entry_whose_species_has_no_formula_is_named_by_its_position():
    spec = _closure([CARBON[0], _entry(concentration=EXTRACT), CARBON[2]])
    assert balance_role_problems(spec, CATALOGUE, SPECIES) == {
        "species.1": "species yeast_extract has no formula"
    }


@pytest.mark.parametrize(
    ("species", "absent", "problems"),
    [
        (
            [*CARBON, _entry(concentration=GLUCOSE)],
            [],
            {"species.3": "is species glucose, as species.0 is"},
        ),
        (
            CARBON,
            ["carbon_dioxide"],
            {"species.2": "is species carbon_dioxide, which the spec declares absent"},
        ),
        (
            [*CARBON[:2], _entry("flow_only", delivered=CO2_FED, removed=CO2_OUT)],
            [],
            {
                "species.2.delivered": "carbon dioxide has no delivered input: its removed term is net of the inlet"
            },
        ),
        (
            [_entry(concentration=ETHANOL, delivered=GLUCOSE_FED)],
            [],
            {"species.0": "names the species ethanol, glucose, not one"},
        ),
        ([_entry(concentration=NAMELESS)], [], {"species.0": "has a metric that names no species"}),
        (
            [_entry(concentration=BIOMASS, removed=GLUCOSE_FED)],
            [],
            {
                "species.0.concentration": "needs a concentration metric, not amount_in_vessel",
                "species.0.removed": "needs a cumulative_amount_removed metric, not cumulative_amount_delivered",
            },
        ),
    ],
)
def test_each_entry_names_one_species_once_with_metrics_of_its_inputs_kinds(
    species, absent, problems
):
    spec = _closure(species, absent_gases=absent)
    assert balance_role_problems(spec, CATALOGUE, SPECIES) == problems


def test_a_molar_metric_needs_a_species_with_a_formula():
    held = {"volume": VOLUME, "concentration": MOLAR_EXTRACT}
    assert balance_role_problems(_spec("net_formation:v1", held), CATALOGUE, SPECIES) == {
        "concentration": "is held in a molar unit, and species yeast_extract has no formula"
    }
    molar = _spec("net_formation:v1", {"volume": VOLUME, "concentration": MOLAR_GLUCOSE})
    assert balance_role_problems(molar, CATALOGUE, SPECIES) == {}
    closure = _closure([_entry(concentration=MOLAR_GLUCOSE), CARBON[2]])
    assert balance_role_problems(closure, CATALOGUE, SPECIES) == {}
