"""ScientificSpecV2: the roles each balance method reads, its window, quality and gap."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.scientific_specs import (
    MetricIdentity,
    ScientificSpecV1,
    ScientificSpecV2,
    balance_role_problems,
)

VOLUME, SAMPLED, GLUCOSE, GLUCOSE_FED, ETHANOL, BIOMASS, UNCLASSIFIED = (
    UUID(int=index) for index in range(1, 8)
)
CATALOGUE = {
    VOLUME: MetricIdentity("volume", None),
    SAMPLED: MetricIdentity("cumulative_volume_withdrawn", None),
    GLUCOSE: MetricIdentity("concentration", "glucose"),
    GLUCOSE_FED: MetricIdentity("cumulative_amount_delivered", "glucose"),
    ETHANOL: MetricIdentity("concentration", "ethanol"),
    BIOMASS: MetricIdentity("amount_in_vessel", "biomass"),
    UNCLASSIFIED: MetricIdentity(None, None),
}
YIELD_ROLES = {"volume": VOLUME, "formed_concentration": ETHANOL, "consumed_concentration": GLUCOSE}
PHASE_WINDOW = {
    "kind": "phase",
    "phase": {"policy": "unique_phase_type:v1", "phase_type": "production"},
}


def _payload(method="yield:v1", roles=None, gap=0.5, **overrides):
    payload = {
        "schema_version": 2,
        "inputs": {
            role: {"metric_id": str(metric), "source_kind": "measurements"}
            for role, metric in (YIELD_ROLES if roles is None else roles).items()
        },
        "calculation": {"method": method, "parameters": {"max_bracket_gap_hours": gap}},
    }
    return payload | overrides


def _spec(method="yield:v1", roles=None, **overrides):
    return ScientificSpecV2.model_validate(_payload(method, roles, **overrides))


def test_a_spec_selects_every_good_observation_by_default_and_round_trips():
    spec = _spec()

    dumped = spec.model_dump(mode="json")
    assert dumped["selection"]["window"] == {"kind": "all"}
    assert dumped["selection"]["quality"] == ["good"]
    assert ScientificSpecV2.model_validate(dumped) == spec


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


def test_a_metric_missing_from_the_catalogue_facts_is_a_caller_defect():
    with pytest.raises(KeyError):
        balance_role_problems(_spec(), {VOLUME: CATALOGUE[VOLUME]})
