"""Mass closure through a version 2 spec and its run facts."""

from uuid import UUID

import pytest

from app.core.sample_order import SampleOrder
from app.core.withdrawal_kinds import WithdrawalKind
from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.run_solutions import RunSolutionDeclare
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.balance.evaluator import evaluate_balance_spec
from app.services.balance.kernel import OpeningContext, Series
from app.services.balance.run_facts import RunFacts, SampleFacts, SolutionFacts
from app.services.scientific_methods import Observation, ResolvedAcquisition, RunEvaluationInput
from app.services.solution_strengths import Strengths

RUN, SCALE, DRAW, FEED, EVAPORATION = (UUID(int=index) for index in range(1, 6))
DENSITY = {"form": "constant", "g_per_l": 1000, "source": "Pycnometer"}
VOLUME = RunVolumeSourceDeclare(
    source="weight_over_density",
    metric_id=SCALE,
    broth_mass_tared=True,
    density=DENSITY,
    evaporation={"form": "constant", "g_per_h": 0, "source": "Closed vessel"},
)
CHANNELS = {SCALE: Series((0, 10), (1000, 950))}
STRENGTHS = Strengths({}, {}, None, (), {})


def _sample(code, time, ml, kind=WithdrawalKind.ANALYTICAL_SAMPLE):
    return SampleFacts(UUID(int=0), code, time, ml, kind)


def _evaluate(
    *,
    volume=VOLUME,
    channels=CHANNELS,
    samples=(),
    sample_order=None,
    solutions=(),
    sampled=None,
    absent=("oxygen", "carbon_dioxide"),
):
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {}
            if sampled is None
            else {"sampled_volume": {"metric_id": DRAW, "source_kind": "measurements"}},
            "absent_gases": absent,
            "calculation": {
                "method": "mass_closure:v1",
                "parameters": {"max_bracket_gap_hours": 10},
            },
        }
    )
    inputs = (
        {}
        if sampled is None
        else {
            "sampled_volume": RunEvaluationInput(
                run_id=RUN,
                acquisition=ResolvedAcquisition(DRAW),
                values_unit_id=DRAW,
                observations=[
                    Observation(str(time), DRAW, "good", value, time) for time, value in sampled
                ],
            )
        }
    )
    facts = RunFacts(
        OpeningContext(RUN),
        volume=volume,
        samples=samples,
        sample_order=sample_order,
        solutions=solutions,
    )
    return evaluate_balance_spec(
        spec,
        inputs,
        {DRAW: MetricIdentity("cumulative_volume_withdrawn", None)},
        {},
        facts=facts,
        channels=channels,
    )


@pytest.mark.reference
def test_undeclared_evaporation_is_not_a_declaration_of_zero():
    samples = (_sample("sample", 5, 50),)
    result = _evaluate(samples=samples, volume=VOLUME.model_copy(update={"evaporation": None}))
    assert result.mass_closure.closure == 1.0
    assert result.mass_closure.missing_terms == ("evaporation",)
    assert (result.value, result.reason) == (None, "partial_coverage")
    assert _evaluate(volume=VOLUME, samples=samples).value == 1.0


@pytest.mark.reference
def test_the_sampling_channel_replaces_listed_draws_and_keeps_partial_harvests():
    result = _evaluate(
        sampled=[(0, 0), (10, 0.025)],
        samples=(
            _sample("S0", 0, 90),
            _sample("H5", 5, 25, WithdrawalKind.PARTIAL_HARVEST),
            _sample("H10", 10, 75, WithdrawalKind.PARTIAL_HARVEST),
        ),
    )
    assert result.value == pytest.approx(1)
    assert result.mass_closure.sampled_g == pytest.approx(50)
    assert result.mass_closure.withdrawal_source == "channel"


def test_the_first_timed_final_harvest_ends_the_window():
    result = _evaluate(
        samples=(
            _sample("S0", 0, 20),
            _sample("H7", 7, 100, WithdrawalKind.FINAL_HARVEST),
            _sample("H4", 4, None, WithdrawalKind.FINAL_HARVEST),
        ),
    )
    assert result.actual_end_hours == 4
    assert result.value == pytest.approx(1)


def test_partial_harvests_follow_reading_after_sample_at_both_endpoints():
    result = _evaluate(
        sample_order=SampleOrder.AFTER,
        samples=(
            _sample("S0", 0, 50),
            _sample("H0", 0, 50, WithdrawalKind.PARTIAL_HARVEST),
            _sample("H10", 10, 20, WithdrawalKind.PARTIAL_HARVEST),
        ),
    )
    assert result.mass_closure.sampled_g == pytest.approx(20)
    assert result.mass_closure.calculated_end_mass_g == pytest.approx(980)


@pytest.mark.parametrize(("time", "ml"), [(None, 25), (5, None)])
def test_an_uncounted_partial_harvest_keeps_the_other_withdrawals(time, ml):
    result = _evaluate(
        samples=(
            _sample("S0", 0, 20),
            _sample("H2", 2, 30, WithdrawalKind.PARTIAL_HARVEST),
            _sample("H5", time, ml, WithdrawalKind.PARTIAL_HARVEST),
        ),
    )
    assert (result.outcome, result.reason, result.value) == ("missing", "partial_coverage", None)
    assert result.mass_closure.missing_terms == ("partial_harvest",)
    assert result.mass_closure.sampled_g == pytest.approx(50)


@pytest.mark.parametrize("sample", [_sample("S0", None, 30), _sample("S1", 1, None)])
def test_mixed_draw_records_refuse_a_mass_balance(sample):
    result = _evaluate(samples=(sample, _sample("S2", 2, 80)))
    assert (result.value, result.reason) == (None, "analytical_withdrawal_missing")


def test_a_counted_harvest_keeps_an_incomplete_analytical_list_not_supplied():
    result = _evaluate(
        samples=(
            _sample("S1", 1, None),
            _sample("S2", 2, 30),
            _sample("H5", 5, 20, WithdrawalKind.PARTIAL_HARVEST),
        )
    )
    assert (result.value, result.reason) == (None, "analytical_withdrawal_missing")


@pytest.mark.parametrize(
    ("source", "reading", "density", "channels", "reason", "outcome"),
    [
        (None, None, None, CHANNELS, "no_volume_channel", "missing"),
        ("measured", "ungassed_volume", None, {}, "no_volume_channel", "missing"),
        ("measured", "ungassed_volume", None, CHANNELS, "broth_density_missing", "missing"),
        ("measured", "gassed_level", DENSITY, CHANNELS, "gassed_level", "incompatible"),
        ("controller", None, None, CHANNELS, "end_mass_not_independent", "incompatible"),
        ("reconstructed", None, None, CHANNELS, "end_mass_not_independent", "incompatible"),
    ],
)
def test_the_run_must_supply_an_independent_mass_basis(
    source, reading, density, channels, reason, outcome
):
    volume = (
        None
        if source is None
        else RunVolumeSourceDeclare(
            source=source,
            metric_id=SCALE,
            reading=reading,
            density=density,
            gas_and_evaporation="counted" if source == "reconstructed" else None,
        )
    )
    result = _evaluate(volume=volume, channels=channels)
    assert (result.outcome, result.reason, result.role, result.value) == (
        outcome,
        reason,
        "run.volume",
        None,
    )


@pytest.mark.parametrize(
    "evaporation",
    [
        {"form": "constant", "g_per_h": 5, "source": "Water loss estimate"},
        {"form": "series", "metric_id": EVAPORATION},
    ],
)
def test_evaporation_counts_as_rate_or_series(evaporation):
    volume = RunVolumeSourceDeclare.model_validate(
        VOLUME.model_dump() | {"evaporation": evaporation}
    )
    result = _evaluate(volume=volume, channels=CHANNELS | {EVAPORATION: Series((0, 10), (40, 90))})
    assert result.value == pytest.approx(1)
    assert result.mass_closure.removed_g == pytest.approx(50)


@pytest.mark.reference
@pytest.mark.parametrize(
    "readings",
    [
        pytest.param(Series((0, 10), (30, 5)), id="reset"),
        pytest.param(Series((0, 5, 10), (30, 10, 35)), id="dip-that-recovers"),
    ],
)
def test_a_falling_evaporation_series_reports_no_closure(readings):
    volume = RunVolumeSourceDeclare.model_validate(
        VOLUME.model_dump() | {"evaporation": {"form": "series", "metric_id": EVAPORATION}}
    )
    result = _evaluate(
        volume=volume, channels={SCALE: Series((0, 10), (1000, 1000)), EVAPORATION: readings}
    )
    assert (result.outcome, result.reason, result.role, result.value) == (
        "incompatible",
        "decreasing_counter",
        "run.evaporation",
        None,
    )
    assert result.mass_closure is None


@pytest.mark.parametrize("density", [None, DENSITY])
def test_a_pumped_solution_uses_its_own_density(density):
    solution = SolutionFacts(
        FEED,
        RunSolutionDeclare(name="Feed", lines=[], channel_metric_id=FEED, density=density),
        STRENGTHS,
        "cumulative_volume_delivered",
    )
    result = _evaluate(channels=CHANNELS | {FEED: Series((0, 10), (0, 0.2))}, solutions=(solution,))
    if density is None:
        assert (result.reason, result.role) == ("solution_density_missing", "solutions.Feed")
    else:
        assert result.mass_closure.delivered_g == {"solutions.Feed": pytest.approx(200)}
        assert result.value == pytest.approx(1.263158, abs=5e-7)


def test_stated_additions_count_inside_the_window():
    solution = SolutionFacts(
        FEED,
        RunSolutionDeclare(name="Feed", lines=[]),
        STRENGTHS,
        addition_amounts=((0, 25, True), (5, 75, True), (10, 100, True)),
    )
    result = _evaluate(solutions=(solution,))
    assert result.mass_closure.delivered_g == {"solutions.Feed": 100}
    assert result.value == pytest.approx(1.157895, abs=5e-7)
    assert result.sample_order_assumption == {
        "coincident_sample_times": 0,
        "coincident_addition_times": 2,
        "rule_id": "sample_order_default",
        "rule_version": 1,
    }


@pytest.mark.reference
@pytest.mark.parametrize(
    ("order", "readings", "delivered"),
    [(SampleOrder.BEFORE, (1000, 1100), 100), (SampleOrder.AFTER, (1100, 1300), 200)],
)
def test_coincident_additions_close_mass_in_the_declared_order(order, readings, delivered):
    solution = SolutionFacts(
        FEED,
        RunSolutionDeclare(name="Feed", lines=[]),
        STRENGTHS,
        addition_amounts=((1, 100, True), (2, 200, True)),
    )
    result = _evaluate(
        channels={SCALE: Series((1, 2), readings)}, sample_order=order, solutions=(solution,)
    )

    assert result.mass_closure.delivered_g == {"solutions.Feed": delivered}
    assert result.mass_closure.unaccounted_g == 0.0
    assert result.value == 1.0
    assert result.sample_order_assumption is None


def test_an_undeclared_carbon_dioxide_term_keeps_evidence_with_no_value():
    result = _evaluate(absent=("oxygen",))
    assert (result.outcome, result.reason, result.value) == ("missing", "partial_coverage", None)
    assert result.mass_closure.calculated_end_mass_g == 1000
    assert result.mass_closure.missing_terms == ("carbon_dioxide",)
