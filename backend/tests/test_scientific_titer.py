"""Scalar values and evidence for resolved titer observations."""

from dataclasses import replace

import pytest
from test_scientific_methods import _at_event, _input, _obs, _spec

from app.schemas.scientific_specs import TiterPartner
from app.services.scientific_methods import ReasonCode, Unresolved, evaluate

HARVEST_WINDOW = {
    "kind": "event",
    "event": {"policy": "unique_event_kind:v1", "event_kind": "final_harvest"},
}


def _titer_assay(sample, value, time, *, dry_weight=5.0, ambiguous=False):
    return replace(
        _obs(sample, value, time),
        titer_partner=TiterPartner(
            sample_id=None, sample_code=sample, value=dry_weight, ambiguous=ambiguous
        ),
    )


def test_extremum_keeps_partner_evidence_only_for_the_tied_winners():
    spec = _spec("max:v1", source_kind="assay_results", titer_basis="cell_content")
    observations = [
        _titer_assay("lower", 2, 1),
        _titer_assay("peak-a", 6, 2, dry_weight=3),
        _titer_assay("peak-b", 6, 3, dry_weight=4),
        _titer_assay("later", 4, 4),
    ]

    result = evaluate(spec, _input(observations))

    assert (result.value, result.titer_basis) == (6, "cell_content")
    assert result.origin_ids == ("peak-a", "peak-b")
    assert result.titer_partners is not None
    assert [(partner.sample_code, partner.value) for partner in result.titer_partners] == [
        ("peak-a", 3),
        ("peak-b", 4),
    ]


def test_sample_mean_caps_partner_evidence_and_uses_all_nine_assays():
    spec = _spec("sample_mean:v1", source_kind="assay_results", titer_basis="cell_content")
    observations = [_titer_assay(f"s{i}", i, None) for i in range(1, 10)]

    result = evaluate(spec, _input(observations))

    assert (result.value, result.accounting.included) == (5, 9)
    assert result.titer_partners is not None
    assert [partner.sample_code for partner in result.titer_partners] == [
        "s1",
        "s2",
        "s3",
        "s4",
        "s5",
        "s6",
        "s7",
        "s8",
    ]


def test_mean_concentration_has_no_partner_evidence():
    spec = _spec("sample_mean:v1", source_kind="assay_results", titer_basis="concentration")

    result = evaluate(spec, _input([_obs("direct-assay", 3)]))

    assert (result.value, result.titer_basis, result.titer_partners) == (3, "concentration", None)


def test_last_titer_keeps_partner_evidence_for_the_latest_assay():
    spec = _spec("last:v1", source_kind="assay_results", titer_basis="cell_content")

    result = evaluate(spec, _input([_titer_assay("late", 4, 3), _titer_assay("early", 7, 1)]))

    assert (result.value, result.time_hours, result.origin_ids) == (4, 3, ("late",))
    assert result.titer_partners is not None
    assert [partner.sample_code for partner in result.titer_partners] == ["late"]


def test_harvest_titer_keeps_partner_evidence_for_the_selected_assay():
    spec = _spec(
        "event_value:v1",
        window=HARVEST_WINDOW,
        parameters={"selection": "prior", "tolerance_hours": 4},
        source_kind="assay_results",
        titer_basis="cell_content",
    )

    result = evaluate(
        spec, _at_event(6, _titer_assay("harvest", 4, 2), _titer_assay("after", 7, 7))
    )

    assert (result.value, result.distance_hours, result.origin_ids) == (4, 4, ("harvest",))
    assert result.titer_partners is not None
    assert [partner.sample_code for partner in result.titer_partners] == ["harvest"]


@pytest.mark.parametrize("time", [None, 2], ids=["untimed", "timed"])
@pytest.mark.parametrize(
    ("ambiguous", "outcome", "reason"),
    [
        (False, "missing", "titer_partner_missing"),
        (True, "ambiguous", "titer_partner_ambiguous"),
    ],
)
def test_titer_refuses_unusable_partners_and_names_the_first_affected_sample(
    time, ambiguous, outcome, reason
):
    spec = _spec("sample_mean:v1", source_kind="assay_results", titer_basis="cell_content")
    observations = [
        _titer_assay("usable", 4, time),
        _titer_assay("first-affected", 3, time, dry_weight=None, ambiguous=ambiguous),
        _titer_assay("second-affected", 7, time, dry_weight=None, ambiguous=not ambiguous),
    ]

    result = evaluate(spec, _input(observations))

    assert (result.outcome, result.reason, result.value) == (outcome, reason, None)
    assert (result.accounting.included, result.accounting.missing_value) == (1, 2)
    assert result.titer_basis == "cell_content"
    assert result.titer_partners is not None
    assert [partner.sample_code for partner in result.titer_partners] == ["first-affected"]


def test_continuous_run_has_no_harvest_even_without_an_acquisition():
    spec = _spec(
        "event_value:v1",
        window=HARVEST_WINDOW,
        parameters={"selection": "prior", "tolerance_hours": 4},
        source_kind="assay_results",
        titer_basis="concentration",
    )

    result = evaluate(
        spec,
        _input(
            [],
            acquisition=Unresolved(ReasonCode.ACQUISITION_NONE_ELIGIBLE),
            window_instance=Unresolved(ReasonCode.HARVEST_CONTINUOUS_RUN),
        ),
    )

    assert (result.outcome, result.reason, result.value) == (
        "missing",
        "harvest_continuous_run",
        None,
    )
    assert (result.titer_basis, result.titer_partners) == ("concentration", None)
