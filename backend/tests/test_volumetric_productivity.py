"""Reference productivity balances from declared runs and recorded volume steps."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.withdrawal_kinds import WithdrawalKind
from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.run_opening_amounts import RunOpeningAmountRead
from app.services.balance.evaluator import evaluate_balance_spec, retain_balance_result
from app.services.balance.kernel import OpeningContext
from app.services.balance.run_facts import sample_withdrawals
from app.services.balance.run_facts.terms import SampleFacts
from app.services.scientific_methods import (
    NonDetect,
    Observation,
    ResolvedEventInstant,
    ResolvedInterval,
)
from tests.balance_response_fixtures import _define, _inoculate, _write
from tests.balance_response_fixtures import balance_spec as api_balance_spec
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile
from tests.retained_balance_fixtures import _activate, _online, _post_preview, _probe, _upload
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    NET,
    RUN,
    UNIT,
    balance_value,
    run_input,
    vessel_facts,
)

METHOD = "volumetric_productivity:v1"
EVENT = {"policy": "unique_event_kind:v1", "event_kind": "final_harvest"}
PRODUCTION = {
    "kind": "event_span",
    "start": {"policy": "unique_event_kind:v1", "event_kind": "induction"},
    "end": EVENT,
}
INDUCTION_ID = UUID(int=20)
HARVEST_ID = UUID(int=21)
SAMPLED_VOLUME_ID = UUID(int=23)
BATCH = (
    [
        (0, 1),
        (4, 1),
        (4.000001, 0.95),
        (8, 0.95),
        (8.000001, 0.9),
        (12, 0.9),
        (12.000001, 0.85),
        (16, 0.85),
        (16.000001, 0.8),
        (20, 0.8),
    ],
    [
        (0, 0, 0, "analytical_sample"),
        (4, 2, 0.05, "analytical_sample"),
        (8, 4, 0.05, "analytical_sample"),
        (12, 6, 0.05, "analytical_sample"),
        (16, 8, 0.05, "analytical_sample"),
        (20, 10, 0.8, "final_harvest"),
    ],
)
FED_BATCH = (
    [
        (0, 2),
        (10, 2.1),
        (10 + 1 / 60, 2),
        (20, 2.2),
        (20 + 1 / 60, 2.1),
        (30, 2.7),
        (30 + 1 / 60, 2.2),
        (40, 2.4),
    ],
    [
        (0, 0.25, 0, "analytical_sample"),
        (10, 2, 0.1, "analytical_sample"),
        (20, 6, 0.1, "analytical_sample"),
        (30, 10, 0.1, "analytical_sample"),
        (30, 10, 0.4, "partial_harvest"),
        (40, 14, 2.4, "final_harvest"),
    ],
)
LATE_OPENING = (
    [(0, 2), (0.5, 2.1), (30, 2.4)],
    [(0.5, 0.6, 0, "analytical_sample"), (30, 12, 2.4, "final_harvest")],
)
INCOMPLETE_FED_BATCH = (
    FED_BATCH[0],
    [FED_BATCH[1][0], (10, 2, None, "analytical_sample"), *FED_BATCH[1][2:]],
)


def _spec(metric, variant, *, matrix="broth"):
    spec = api_balance_spec(METHOD, concentration=metric)
    spec["calculation"]["parameters"] = {"max_bracket_gap_hours": 30, "variant": variant}
    if matrix != "broth":
        spec["calculation"]["product_matrix"] = matrix
    if variant == "whole_cycle":
        spec["calculation"]["parameters"]["turnaround_hours"] = 6
    if variant == "production_phase":
        spec["selection"] = {"window": PRODUCTION}
    return spec


def _evaluate(
    case,
    variant="final_pre_harvest",
    *,
    method=METHOD,
    opening=None,
    operation_mode="batch",
    harvest=True,
    closing_hours=None,
    induction_hours=10,
    extra_readings=(),
    limits=(),
    liquid_fraction=None,
    matrix="broth",
    delivered=None,
    sampled_volume=None,
    source="assay_results",
):
    volume, samples = case
    end = volume[-1][0] if closing_hours is None else closing_hours
    spec = (
        _spec(UNIT, variant, matrix=matrix)
        if method == METHOD
        else api_balance_spec(method, concentration=UNIT)
    )
    spec["inputs"]["concentration"]["source_kind"] = source
    if delivered is not None:
        spec["inputs"]["delivered"] = {
            "metric_id": str(UUID(int=22)),
            "source_kind": "measurements",
        }
    if sampled_volume is not None:
        spec["inputs"]["sampled_volume"] = {
            "metric_id": str(SAMPLED_VOLUME_ID),
            "source_kind": "measurements",
        }
    sample_facts = tuple(
        SampleFacts(
            uuid4(), str(i), t, None if litres is None else litres * 1000, WithdrawalKind(kind)
        )
        for i, (t, _, litres, kind) in enumerate(samples)
    )
    facts, channels = vessel_facts(
        RUN,
        UNIT,
        volume,
        opening=opening or OpeningContext(RUN, 0),
        operation_mode=operation_mode,
        samples=sample_facts,
        withdrawals=sample_withdrawals(sample_facts, has_sampled_volume=False),
        channel_withdrawals=sample_withdrawals(sample_facts, has_sampled_volume=True),
    )
    if liquid_fraction is not None:
        facts = replace(
            facts, volume=facts.volume.model_copy(update={"liquid_fraction": liquid_fraction})
        )
    interval = (
        ResolvedInterval(None, induction_hours, end, (INDUCTION_ID, HARVEST_ID))
        if variant == "production_phase"
        else None
    )
    inputs = {
        "concentration": run_input(
            [
                *sorted({(t, c) for t, c, _, _ in samples if c is not None} | set(extra_readings)),
                *limits,
            ],
            instance=interval,
        )
    }
    if delivered is not None:
        inputs["delivered"] = run_input(delivered, instance=interval)
    if sampled_volume is not None:
        inputs["sampled_volume"] = run_input(sampled_volume, instance=interval)
    return evaluate_balance_spec(
        ScientificSpecV2.model_validate(spec),
        inputs,
        {
            UNIT: MetricIdentity("concentration", "product"),
            UUID(int=22): MetricIdentity("cumulative_amount_delivered", "product"),
            SAMPLED_VOLUME_ID: MetricIdentity("cumulative_volume_withdrawn", None),
        },
        {},
        facts=facts,
        channels=channels,
        harvest=ResolvedEventInstant(HARVEST_ID, end) if harvest else None,
    )


@pytest.mark.reference
@pytest.mark.parametrize(
    ("case", "variant", "expected", "sample_share"),
    [
        (BATCH, "final_pre_harvest", 0.500000, 0.250000),
        (BATCH, "culture_average", 0.500000, 0.250000),
        (FED_BATCH, "final_pre_harvest", 0.386458, 0.125000),
        (FED_BATCH, "culture_average", 0.439560, 0.125000),
        (FED_BATCH, "production_phase", 0.463889, 0.125000),
        (FED_BATCH, "whole_cycle", 0.336051, 0.125000),
    ],
)
def test_productivity_reference_values(case, variant, expected, sample_share):
    result = _evaluate(case, variant)
    assert balance_value(result) == pytest.approx(expected, abs=5e-7)
    assert result.productivity.sample_share == pytest.approx(sample_share, abs=5e-7)
    assert result.productivity.turnaround_label == (
        None if variant == "whole_cycle" else "excludes turnaround"
    )
    if variant == "production_phase":
        assert (result.actual_start_hours, result.actual_end_hours) == (10, 40)
        assert result.productivity.start_event_id == INDUCTION_ID
        assert result.productivity.start_event_kind == "induction"


@pytest.mark.reference
def test_supernatant_productivity_uses_the_liquid_fraction_of_the_harvest():
    # 10 g/L over 20 h gives 0.5 g/(L·h) in broth and 0.4 at 80% liquid.
    broth = _evaluate(BATCH, liquid_fraction=0.8)
    supernatant = _evaluate(BATCH, liquid_fraction=0.8, matrix="supernatant")
    assert balance_value(broth) == pytest.approx(0.5)
    assert balance_value(supernatant) == pytest.approx(0.4)


@pytest.mark.reference
def test_final_harvest_between_volume_readings_needs_no_order_assumption():
    case = ([(0, 2), (3, 2), (5, 0.5)], [(4, 5, 1.5, "final_harvest")])
    result = _evaluate(case, closing_hours=4, extra_readings=[(1, 1)])
    assert balance_value(result) == pytest.approx(1)
    assert retain_balance_result(result).sample_order_assumption is None


def test_opening_assay_supplies_amount_without_shortening_elapsed_time():
    result = _evaluate(LATE_OPENING)
    assert balance_value(result) == pytest.approx(0.382500, abs=5e-7)
    assert result.opening_amount.time_hours == 0.5
    assert result.actual_start_hours == 0

    volume, samples = LATE_OPENING
    no_opening = (volume, samples[1:])
    declaration = RunOpeningAmountRead(
        id=uuid4(),
        species="product",
        reason="Feed and inoculum contained no product.",
        actor_name="Operator",
        declared_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    declared = _evaluate(
        no_opening, opening=OpeningContext(RUN, 0, declarations={"product": declaration})
    )
    assert balance_value(declared) == pytest.approx(0.400000, abs=5e-7)
    assert _evaluate(no_opening).reason == "opening_amount_missing"


def test_late_opening_assay_accounts_for_the_product_already_fed():
    result = _evaluate(LATE_OPENING, delivered=[(0, 0), (0.5, 0.3), (30, 1.3)])
    assert balance_value(result) == pytest.approx(0.368611, abs=5e-7)
    assert result.actual_start_hours == 0


@pytest.mark.parametrize("matrix", ["broth", "supernatant"])
def test_productivity_refuses_inoculation_after_harvest(matrix):
    result = _evaluate(
        FED_BATCH, opening=OpeningContext(RUN, 45), liquid_fraction=0.8, matrix=matrix
    )
    assert (result.outcome, result.reason) == ("missing", "no_shared_interval")


@pytest.mark.parametrize("sampled_volume", [None, [(0, 0), (30, 0)]], ids=["listed", "channel"])
def test_culture_average_uses_the_late_opening_for_both_sampling_sources(sampled_volume):
    result = _evaluate(LATE_OPENING, "culture_average", sampled_volume=sampled_volume)
    assert balance_value(result) == pytest.approx(0.408605, abs=5e-7)
    assert (result.actual_start_hours, result.actual_end_hours) == (0, 30)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"operation_mode": "perfusion"}, "productivity_outflow_missing"),
        ({"operation_mode": "continuous"}, "productivity_outflow_missing"),
        ({"harvest": False}, "event_missing"),
        ({"closing_hours": 39}, "final_harvest_withdrawal_missing"),
        ({"matrix": "supernatant"}, "liquid_fraction_missing"),
    ],
)
def test_productivity_reports_missing_run_evidence(changes, reason):
    assert _evaluate(FED_BATCH, **changes).reason == reason


@pytest.mark.reference
def test_missing_analytical_volume_keeps_the_recorded_harvests_in_net_formation():
    case = (
        [(0, 2.0), (1, 2.0), (2, 1.5), (3, 1.5)],
        [
            (0, 10, 0, "analytical_sample"),
            (1, 10, 0.5, "partial_harvest"),
            (2, 10, None, "analytical_sample"),
            (3, 10, 1.5, "final_harvest"),
        ],
    )

    result = _evaluate(case, method=NET)

    assert balance_value(result) == 0.0
    assert result.withdrawal_source == "not_supplied"
    assert result.actual_end_hours == 3


@pytest.mark.reference
@pytest.mark.parametrize(
    ("variant", "expected"),
    [("final_pre_harvest", 0.386458), ("production_phase", 0.463889), ("whole_cycle", 0.336051)],
)
def test_harvest_productivity_retains_no_share_for_an_incomplete_sample_list(variant, expected):
    result = retain_balance_result(_evaluate(INCOMPLETE_FED_BATCH, variant))
    assert result.value == pytest.approx(expected, abs=5e-7)
    assert result.withdrawal_source == "not_supplied"
    assert result.productivity is not None
    assert result.productivity.sample_share is None
    if variant == "production_phase":
        assert result.productivity.start_event_id == INDUCTION_ID


@pytest.mark.reference
def test_culture_average_requires_complete_draws_or_a_sampling_channel():
    result = _evaluate(INCOMPLETE_FED_BATCH, "culture_average")
    assert (result.outcome, result.value, result.reason, result.role) == (
        "missing",
        None,
        "analytical_withdrawal_missing",
        "sampled_volume",
    )
    assert result.productivity is None
    supplied = _evaluate(
        INCOMPLETE_FED_BATCH, "culture_average", sampled_volume=[(0, 0), (20, 0), (40, 0)]
    )
    assert balance_value(supplied) == pytest.approx(0.419221, abs=5e-7)
    assert supplied.productivity.sample_share == 0


@pytest.mark.reference
def test_a_censored_harvest_cannot_be_replaced_by_an_earlier_product_reading():
    volume, samples = FED_BATCH
    case = (volume, [*samples[:-1], (40, None, 2.4, "final_harvest")])
    limit = Observation("harvest", ACQUISITION, "good", 0.1, 40, censoring="left")
    result = _evaluate(case, extra_readings=[(36, 8.2)], limits=[limit])
    assert (result.value, result.reason, result.time_hours) == (None, "result_censored", 40)
    assert "<0.1" in result.message


@pytest.mark.reference
def test_earlier_non_detect_is_outside_a_production_phase_with_a_measured_start():
    result = _evaluate(
        FED_BATCH,
        "production_phase",
        limits=[NonDetect("before", ACQUISITION, "good", None, 8)],
    )
    counts = result.accounting["concentration"]
    assert (counts.missing_value, counts.outside_window) == (0, 2)


@pytest.mark.reference
@pytest.mark.parametrize("time", [11, 12, 13])
def test_production_phase_cannot_interpolate_across_a_limit_at_induction(time):
    case = (
        [(0, 1), (12, 1), (24, 1), (40, 1)],
        [
            (0, 0, 0, "analytical_sample"),
            (24, 4, 0, "analytical_sample"),
            (40, 8.2, 1, "final_harvest"),
        ],
    )
    # Ignoring the limit interpolates 2 g/L at 12 h and reports (8.2 - 2) / 28.
    limit = Observation("induction", ACQUISITION, "good", 0.1, time, censoring="left")
    result = _evaluate(case, "production_phase", induction_hours=12, limits=[limit])
    assert (result.value, result.reason, result.time_hours) == (None, "result_censored", time)
    if time != 12:
        exact = _evaluate(
            case, "production_phase", induction_hours=12, extra_readings=[(12, 1.2)], limits=[limit]
        )
        assert balance_value(exact) == pytest.approx(0.25)


def test_harvest_uses_prior_assay_and_liquid_fraction_and_subtracts_feed():
    volume, samples = FED_BATCH
    # Only the final withdrawal is at 40 h; the last eligible concentration is at 36 h.
    case = (volume, [*samples[:-1], (40, None, 2.4, "final_harvest")])
    result = _evaluate(
        case,
        extra_readings=[(36, 14), (40.5, 99)],
        liquid_fraction=0.8,
        matrix="supernatant",
        delivered=[(0, 0), (40, 2)],
    )
    assert balance_value(result) == pytest.approx(0.288333, abs=5e-7)
    assert result.actual_end_hours == 40
    assert (
        _evaluate(case, extra_readings=[(35.9999, 14), (40.5, 99)]).reason
        == "no_candidate_within_tolerance"
    )


@pytest.mark.parametrize(
    ("variant", "window", "turnaround", "message"),
    [
        ("culture_average", PRODUCTION, None, "requires the all window"),
        ("final_pre_harvest", None, 0, "only allowed for whole_cycle"),
        ("production_phase", None, None, "requires the event_span window"),
        ("whole_cycle", None, None, "requires turnaround_hours"),
        ("whole_cycle", None, -1, "greater than or equal to 0"),
        ("whole_cycle", None, float("inf"), "finite number"),
    ],
)
def test_authoring_refuses_invalid_productivity_windows_and_turnaround(
    variant, window, turnaround, message
):
    spec = _spec(UNIT, variant)
    spec["selection"] = {"window": window or {"kind": "all"}}
    parameters = spec["calculation"]["parameters"]
    parameters.pop("turnaround_hours", None)
    if turnaround is not None:
        parameters["turnaround_hours"] = turnaround
    with pytest.raises(ValidationError, match=message):
        ScientificSpecV2.model_validate(spec)


@pytest.mark.integration
@pytest.mark.reference
def test_responses_api_previews_productivity_reference_runs(lab):
    end = 40
    expected = {
        "final_pre_harvest": 0.386458,
        "culture_average": 0.439560,
        "production_phase": 0.463889,
        "whole_cycle": 0.336051,
    }
    volume, samples = INCOMPLETE_FED_BATCH
    _probe(lab, readings="".join(f"{time:.12f},{litres}\n" for time, litres in volume))
    headers = ["Sample", "Time (h)", "Draw", "Kind", "Product"]
    roles = [
        SAMPLE_CODE,
        HOURS,
        {"role": "sample_volume", "unit": "L"},
        {"role": "withdrawal_kind", "labels": {}},
        analyte("lactate_conc", "g/L"),
    ]
    _online(
        lab,
        "sampling.csv",
        "0,0\n10,0\n10.000001,0.10\n20,0.10\n20.000001,0.20\n30,0.20\n30.000001,0.30\n40,0.30\n",
        {"Sampled volume": ("sampled_volume", "L")},
    )
    sample_rows = "".join(
        f"S{i},{t},{v or ''},{kind},{c}\n" for i, (t, c, v, kind) in enumerate(samples)
    )
    _upload(
        lab,
        "product.csv",
        ",".join(headers) + "\n" + sample_rows,
        layout=profile(headers, roles, target="samples", units="none"),
    )
    _inoculate(lab)
    origin = datetime(2026, 1, 1, tzinfo=UTC)
    _write(
        lab,
        "POST",
        "/events",
        201,
        event_type="Harvest",
        event_ts_utc=(origin + timedelta(hours=end)).isoformat(),
    )
    _write(
        lab,
        "POST",
        "/events",
        201,
        event_type="induction",
        event_ts_utc=(origin + timedelta(hours=10)).isoformat(),
    )
    _activate(lab)
    specs = {}
    for variant in expected:
        spec = _spec(lab.metrics["lactate_conc"][0], variant)
        spec["inputs"]["sampled_volume"] = {
            "metric_id": str(lab.metrics["sampled_volume"][0]),
            "source_kind": "measurements",
        }
        specs[variant] = spec
    _define(lab, **specs)
    for variant, value in expected.items():
        reply = _post_preview(lab, specs[variant])
        assert reply.status_code == 200, reply.text
        result = reply.json()["result"]
        assert result["outcome"] == "value", (result["reason"], result["role"])
        assert result["value"] == pytest.approx(value, abs=5e-7)
        assert result["unit"] == "g/(L·h)"
        assert result["actual_end_hours"] == end
        assert result["productivity"]["sample_share"] == pytest.approx(0.125000, abs=5e-7)

        # The assay upload leaves the opening draw blank. Only the channel covers it.
        listed = _post_preview(lab, _spec(lab.metrics["lactate_conc"][0], variant))
        assert listed.status_code == 200, listed.text
        result = listed.json()["result"]
        if variant == "culture_average":
            assert (result["outcome"], result["reason"], result["value"]) == (
                "missing",
                "analytical_withdrawal_missing",
                None,
            )
        else:
            assert result["value"] == pytest.approx(value, abs=5e-7)
            assert result["productivity"]["sample_share"] is None
