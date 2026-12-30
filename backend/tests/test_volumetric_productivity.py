"""Reference productivity balances from declared runs and recorded volume steps."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.withdrawal_kinds import WithdrawalKind
from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ProductivityParameters, ScientificSpecV2
from app.schemas.run_opening_amounts import RunOpeningAmountRead
from app.services.balance.evaluator import evaluate_balance_spec, retain_balance_result
from app.services.balance.kernel import (
    Channel,
    DensityConstant,
    DensitySeries,
    MeasuredVolume,
    OpeningContext,
    ReactorRecord,
    ReconstructedVolume,
    Refusal,
    RefusalReason,
    SampleOrder,
    Series,
    VolumeReading,
    WeightOverDensity,
    productivity_balance,
)
from app.services.balance.run_facts import sample_withdrawals
from app.services.balance.run_facts.terms import SampleFacts
from app.services.scientific_methods import ResolvedEventInstant, ResolvedInterval
from tests.balance_response_fixtures import _define, _inoculate, _write
from tests.balance_response_fixtures import balance_spec as api_balance_spec
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile
from tests.retained_balance_fixtures import _activate, _online, _post_preview, _probe, _upload
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_balance_fixtures import NET, RUN, UNIT, balance_value, run_input, vessel_facts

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
    extra_readings=(),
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
        ResolvedInterval(None, 10, end, (INDUCTION_ID, HARVEST_ID))
        if variant == "production_phase"
        else None
    )
    inputs = {
        "concentration": run_input(
            sorted({(t, c) for t, c, _, _ in samples if c is not None} | set(extra_readings)),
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
def test_final_harvest_between_volume_readings_needs_no_order_assumption():
    case = ([(0, 2), (3, 2), (5, 0.5)], [(4, 5, 1.5, "final_harvest")])
    result = _evaluate(case, closing_hours=4, extra_readings=[(1, 1)])
    assert balance_value(result) == pytest.approx(1)
    assert retain_balance_result(result).sample_order_assumption is None


def _weighed(weights, densities):
    return WeightOverDensity(
        Series.from_points(weights), DensitySeries(Series.from_points(densities))
    )


def _measured(litres):
    return MeasuredVolume(Series.from_points(litres), VolumeReading.UNGASSED_VOLUME)


def _culture_average(volume, *, end=24, draw=1.0, gap=24, order=SampleOrder.BEFORE):
    """Reduce a run whose product concentration rises from 0 to 12 g/L at the final harvest."""
    record = ReactorRecord(
        volume=volume,
        concentrations_g_per_l={"product": Series([0, end], [0.0, 12.0])},
        withdrawals=[],
        harvested=[(end, draw)],
        final_harvest_hours=end,
        sample_order=order,
        opening=OpeningContext(RUN, 0, assay_origins={"product": {0: "assay"}}),
    )
    return productivity_balance(
        record,
        0,
        end,
        ProductivityParameters(max_bracket_gap_hours=gap, variant="culture_average"),
        first_harvest_reading=Fraction(end),
    )


CURVED_DENSITY = [(0, 1000), (12, 1050), (24, 1000)]
FLAT_DENSITY = [(0, 1000), (12, 1000), (24, 1000)]
END_WEIGHTS = [(0, 1000), (24, 1000)]
ALL_WEIGHTS = [(0, 1000), (12, 1000), (24, 1000)]


@pytest.mark.reference
@pytest.mark.parametrize(
    ("volume", "volume_hours"),
    [
        # V = 1, 20/21 and 1 L at 0, 12 and 24 h: 12 * (1 + 20/21) = 164/7 L·h.
        (_weighed(END_WEIGHTS, CURVED_DENSITY), Fraction(164, 7)),
        (_weighed(ALL_WEIGHTS, CURVED_DENSITY), Fraction(164, 7)),
        (_measured([(0, 1), (12, 20 / 21), (24, 1)]), Fraction(164, 7)),
        (_weighed(END_WEIGHTS, FLAT_DENSITY), Fraction(24)),
        (_weighed(ALL_WEIGHTS, FLAT_DENSITY), Fraction(24)),
        (
            WeightOverDensity(Series.from_points(END_WEIGHTS), DensityConstant(1000, "pycnometer")),
            Fraction(24),
        ),
        (_measured([(0, 1), (24, 1)]), Fraction(24)),
    ],
    ids=[
        "density-knot",
        "density-knot-and-redundant-weight",
        "same-volume-measured",
        "flat-density-series",
        "flat-density-series-and-redundant-weight",
        "constant-density",
        "constant-volume-measured",
    ],
)
def test_culture_average_integrates_the_volume_over_every_vessel_reading(volume, volume_hours):
    balance, denominator, _ = _culture_average(volume)
    assert denominator == pytest.approx(float(volume_hours), rel=1e-12)
    assert balance.net_formation_g == pytest.approx(12, rel=1e-12)
    assert balance.net_formation_g / denominator == pytest.approx(
        float(12 / volume_hours), rel=1e-12
    )


@pytest.mark.reference
@pytest.mark.parametrize("litres", [[(0, 2), (24, 2)], [(0, 2), (12, 2), (24, 2)]])
def test_culture_average_bends_a_rebuilt_volume_at_its_correction_readings(litres):
    none = Series([0, 24], [0.0, 0.0])
    volume = ReconstructedVolume(
        Series.from_points(litres),
        "not_counted",
        carbon_dioxide_out_g=none,
        oxygen_in_g=none,
        density=DensityConstant(1000, "pycnometer"),
        evaporation=Series([0, 12, 24], [0.0, 0.0, 100.0]),
    )
    balance, denominator, _ = _culture_average(volume)
    # V = 2, 2 and 1.9 L: 12 * 2 + 12 * 1.95 L·h.
    assert denominator == pytest.approx(47.4, rel=1e-12)
    assert balance.volume_warning is None


@pytest.mark.reference
@pytest.mark.parametrize(
    ("weights", "order"),
    [
        ([(0, 2000), (3, 2000), (5, 500)], SampleOrder.BEFORE),
        ([(0, 2000), (3, 2000), (5, 500)], SampleOrder.AFTER),
        ([(0, 2000), (4, 2000)], SampleOrder.BEFORE),
        ([(0, 2000), (4, 500)], SampleOrder.AFTER),
    ],
    ids=["between-before", "between-after", "on-reading-before", "on-reading-after"],
)
@pytest.mark.parametrize(
    ("density", "volume_hours"),
    # V = 2 L throughout, or 2, 2, 1.6 and 2 L at 0, 3, 3.5 and 4 h.
    [(1000, 8.0), (1250, 7.8)],
)
def test_a_density_reading_before_the_final_harvest_keeps_the_pre_draw_volume(
    weights, order, density, volume_hours
):
    densities = [(0, 1000), (3, 1000), (3.5, density), (4, 1000), (5, 1000)]
    _, denominator, _ = _culture_average(
        _weighed(weights, densities), end=4, draw=1.5, gap=4, order=order
    )
    assert denominator == pytest.approx(volume_hours, rel=1e-12)


def test_a_density_reading_does_not_close_a_gap_between_weight_readings():
    assert _culture_average(_weighed(END_WEIGHTS, CURVED_DENSITY), gap=12) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE, Channel.VOLUME, None, None, 0, 24
    )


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
@pytest.mark.parametrize(
    ("case", "end", "expected"),
    [
        (BATCH, 20, {"final_pre_harvest": 0.500000, "culture_average": 0.500000}),
        (
            INCOMPLETE_FED_BATCH,
            40,
            {
                "final_pre_harvest": 0.386458,
                "culture_average": 0.439560,
                "production_phase": 0.463889,
                "whole_cycle": 0.336051,
            },
        ),
    ],
    ids=["batch", "fed-batch"],
)
def test_responses_api_previews_productivity_reference_runs(lab, case, end, expected):
    volume, samples = case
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
        "0,0\n"
        + (
            "4,0\n4.000001,0.05\n8,0.05\n8.000001,0.10\n"
            "12,0.10\n12.000001,0.15\n16,0.15\n16.000001,0.20\n20,0.20\n"
            if end == 20
            else "10,0\n10.000001,0.10\n20,0.10\n20.000001,0.20\n30,0.20\n30.000001,0.30\n40,0.30\n"
        ),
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
    if "production_phase" in expected:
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
        assert result["productivity"]["sample_share"] == pytest.approx(
            0.250000 if end == 20 else 0.125000, abs=5e-7
        )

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
