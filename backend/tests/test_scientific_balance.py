"""Balance methods through the evaluator, on runs whose answers are derived in closed form.

Every expected value is written out from the run's definition, never read back from the
module. Units are g, L and h throughout.
"""

import math
from uuid import UUID

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import BalanceRole
from app.schemas.rate_interval import rate_interval, slope_interval
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import RetainedScalarResult
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.balance.evaluator import (
    BalanceInputAccounting,
    evaluate_balance_spec,
    retain_balance_result,
)
from app.services.balance.kernel import (
    MeasuredVolume,
    OpeningContext,
    ReactorRecord,
    Series,
    VolumeReading,
    WithdrawalSource,
    corrected_log_amounts,
)
from app.services.balance.run_facts import RunFacts, Withdrawals
from app.services.response_dependencies import (
    ConsumedDependencies,
    CurrentCellInputs,
    stale_reasons,
)
from app.services.response_implementations import response_implementation_digests
from app.services.response_input_digests import ResponseInputDigests
from app.services.scientific_methods import (
    Observation,
    ResolvedInterval,
    RunEvaluationInput,
    evaluate,
    version_digest,
)
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    GAP,
    GROWTH,
    HOURS,
    NET,
    PHASE,
    PHASE_WINDOW,
    RUN,
    UNIT,
    YIELD,
    balance_spec,
    evaluate_fixture,
)
from tests.scientific_balance_fixtures import (
    balance_value as _value,
)
from tests.scientific_balance_fixtures import (
    evaluate_run as _evaluate,
)
from tests.scientific_balance_fixtures import (
    points as _points,
)
from tests.scientific_balance_fixtures import (
    run_input as _input,
)
from tests.scientific_balance_fixtures import (
    vessel_inputs as _vessel,
)

pytestmark = pytest.mark.reference


@pytest.mark.parametrize(
    ("method", "version"),
    [(NET, 2), (YIELD, 2), ("specific_rate:v1", 5), ("mean_specific_rate:v1", 5)],
)
def test_prior_interval_results_need_refresh_with_unchanged_inputs(method, version):
    inputs = ResponseInputDigests("catalogue", "approval")
    _, resolver = response_implementation_digests(method)
    prior = ConsumedDependencies(
        spec_version_id=UUID(int=11),
        workspace_id=UUID(int=12),
        run_id=RUN,
        spec_version=1,
        method=method,
        evaluator_implementation_digest=version_digest(method, version),
        resolver_implementation_digest=resolver,
        run_data_revision=1,
        catalogue_epoch=1,
        plan_registration_id=UUID(int=13),
        input_digests=inputs,
    )
    current = CurrentCellInputs(prior.spec_version_id, 1, method, 1, inputs)
    assert stale_reasons(prior, current) == ["method_changed"]


def test_exponential_growth_at_constant_volume_is_the_log_slope():
    result = _evaluate(
        GROWTH, _vessel() | {"concentration": _points(HOURS, lambda t: math.exp(0.3 * t))}
    )
    assert _value(result) == pytest.approx(0.3, rel=1e-12)
    assert (result.fit.n, result.fit.degrees_of_freedom) == (11, 9)
    assert result.fit.r_squared == pytest.approx(1, rel=1e-12)
    assert (result.actual_start_hours, result.actual_end_hours) == (0, 10)
    assert result.interval_covers == "scatter_about_fit"
    assert result.interval_withheld is None


def test_growth_on_amounts_recovers_exponential_growth_with_two_listed_draws():
    inputs: dict[BalanceRole, RunEvaluationInput] = {
        "volume": _input([(0, 2.0), (1, 2.0), (2, 1.9), (3, 1.9), (4, 1.52)]),
        "concentration": _input(_points(range(5), lambda t: 2.0 * math.exp(0.3 * t))),
    }
    draws = Withdrawals(WithdrawalSource.SAMPLES, ((1, 0.10), (3, 0.38)))
    result = evaluate_fixture(balance_spec(GROWTH, inputs), inputs, withdrawals=draws)
    assert _value(result) == pytest.approx(0.3, abs=1e-9)


@pytest.mark.parametrize(("withdrawal", "expected"), [(0, 0.346574), (0.1, 0.371574)])
def test_growth_on_amounts_fits_the_inoculation_to_feed_start_span(withdrawal, expected):
    window = {
        "kind": "event_span",
        "start": {"policy": "unique_event_kind:v1", "event_kind": "inoculation"},
        "end": {"policy": "unique_event_kind:v1", "event_kind": "feed_start"},
    }
    instance = ResolvedInterval(None, 0, 4, (UUID(int=11), UUID(int=12)))
    inputs = {
        "volume": [(0, 1), (2, 1), (4, 1)],
        "sampled_volume": [(0, 0), (2, withdrawal), (4, withdrawal)],
        "concentration": [(0, 1), (2, 2), (4, 4), (5, 100)],
    }
    result = _evaluate(
        GROWTH,
        {role: _input(points, instance=instance) for role, points in inputs.items()},
        window,
        gap=2,
    )
    assert _value(result) == pytest.approx(expected, abs=5e-7)


def test_growth_on_amounts_sees_through_feed_dilution():
    result = _evaluate(
        GROWTH,
        _vessel(volume=lambda t: math.exp(0.1 * t))
        | {"concentration": _points(HOURS, lambda t: math.exp(0.1 * t))},
    )
    assert _value(result) == pytest.approx(0.2, rel=1e-12)


def test_withdrawing_half_the_broth_inside_the_window_does_not_look_like_death():
    vessel = _vessel(
        volume=lambda t: 1.0 if t < 5 else 0.5,
        sampled=lambda t: 0.0 if t < 5 else 0.5,
        online=[t / 4 for t in range(41)],
    )
    result = _evaluate(
        GROWTH, vessel | {"concentration": _points(HOURS, lambda t: math.exp(0.1 * t))}
    )
    assert _value(result) == pytest.approx(0.1, rel=1e-12)


@pytest.mark.parametrize(
    ("volume", "sampled", "concentration"),
    [
        (lambda t: 2.0, lambda t: 0.2 * t, lambda t: math.exp((0.25 - 0.1) * t)),
        (
            lambda t: 1 + 0.2 * t,
            lambda t: 0.1 * t,
            lambda t: math.exp(0.25 * t) * (1 + 0.2 * t) ** -1.5,
        ),
    ],
    ids=["constant-volume", "increasing-volume"],
)
def test_growth_on_amounts_is_exact_under_feed_and_continuous_sampling(
    volume, sampled, concentration
):
    result = _evaluate(
        GROWTH, _vessel(volume, sampled) | {"concentration": _points(HOURS, concentration)}
    )
    assert _value(result) == pytest.approx(0.25, rel=1e-12)


@pytest.mark.parametrize(
    ("end_mass", "end_density", "concentrations"),
    [
        (2000, 2000, [(0, 5), (1, 7.5 * math.exp(-0.125)), (2, 10 * math.exp(-0.300))]),
        # With 0.2 L/h sampled and no growth, n(t) = 10 exp(−∫ 0.2 ρ/M dt).
        (2005, 1100, [(0, 5), (1, 4.732924914516268), (2, 4.44827967538489)]),
    ],
)
def test_sampling_at_rising_density_does_not_look_like_growth(
    end_mass, end_density, concentrations
):
    density_id, sampled_id = UUID(int=10), UUID(int=11)
    volume = RunVolumeSourceDeclare(
        source="weight_over_density",
        metric_id=UNIT,
        broth_mass_tared=True,
        density={"form": "series", "metric_id": density_id},
    )
    inputs = {"concentration": _input(concentrations), "sampled_volume": _input([(0, 0), (2, 0.4)])}
    spec = balance_spec(GROWTH, inputs, gap=2)
    spec.inputs["sampled_volume"] = spec.inputs["sampled_volume"].model_copy(
        update={"metric_id": sampled_id}
    )

    result = evaluate_balance_spec(
        spec,
        inputs,
        {
            UNIT: MetricIdentity("concentration", "biomass"),
            sampled_id: MetricIdentity("cumulative_volume_withdrawn", None),
        },
        {},
        facts=RunFacts(OpeningContext(RUN, 0), volume=volume),
        channels={
            UNIT: Series((0, 2), (2000, end_mass)),
            density_id: Series((0, 2), (1000, end_density)),
        },
    )

    assert _value(result) == pytest.approx(0.0, abs=1e-14)
    assert result.fit is not None
    assert result.fit.standard_error == pytest.approx(0.0, abs=1e-12)


def test_the_growth_fit_and_interval_are_rate_v1s_on_the_corrected_series():
    concentration = _points(HOURS, lambda t: math.exp(0.2 * t + 0.02 * (-1) ** t))
    vessel = _vessel(volume=lambda t: 2 - 0.05 * t, sampled=lambda t: 0.05 * t)
    result = _evaluate(
        GROWTH,
        vessel | {"concentration": [*concentration, (11, 9)]},
        window={"kind": "interval", "start_hours": 0, "end_hours": 10},
    )

    record = ReactorRecord(
        volume=MeasuredVolume(
            Series(*zip(*vessel["volume"], strict=True)), VolumeReading.UNGASSED_VOLUME
        ),
        concentrations_g_per_l={"c": Series(*zip(*concentration, strict=True))},
        sampled_volume_l=Series(*zip(*vessel["sampled_volume"], strict=True)),
    )
    corrected = corrected_log_amounts(record, "c", 0, 10, max_bracket_gap_hours=GAP)
    rate = evaluate(
        ScientificSpecV1.model_validate(
            {
                "input": {"metric_id": str(UNIT), "source_kind": "measurements"},
                "calculation": {
                    "method": "rate:v1",
                    "parameters": {"fit": "linear", "input_basis": {"unit_id": str(UNIT)}},
                },
                "output": {"unit_id": str(UNIT)},
            }
        ),
        _input(list(zip(corrected.times_hours, corrected.values, strict=True))),
    )

    assert (result.value, result.fit) == (rate.value, rate.fit)
    assert result.fit.standard_error > 0
    interval = slope_interval(
        result.value, result.fit.standard_error, result.fit.degrees_of_freedom
    )
    assert interval == rate_interval(RetainedScalarResult.from_result(rate))
    assert interval.interval_low < 0.2 < interval.interval_high
    retained = retain_balance_result(result)
    restored = RetainedBalanceResult.model_validate_json(retained.model_dump_json())
    counts = restored.accounting["concentration"]
    assert (counts["included"], counts["outside_window"]) == (11, 1)
    retained_interval = rate_interval(restored)
    assert retained_interval is not None
    low, high = retained_interval.interval_low, retained_interval.interval_high
    assert low is not None and high is not None
    assert low < 0.2 < high


def test_net_formation_removes_the_feed_and_adds_back_the_samples():
    vessel = _vessel(volume=lambda t: 1 + 0.1 * t, sampled=lambda t: 0.05 * t)
    result = _evaluate(
        NET,
        vessel
        | {
            "concentration": _points([0, 10], lambda t: 4 + 0.2 * t),
            "delivered": _points(HOURS, lambda t: 2 * t),
        },
    )
    withdrawn = 0.05 * (4 * 10 + 0.2 * 10**2 / 2)
    assert _value(result) == pytest.approx(6 * 2 - 4 * 1 - 20 + withdrawn, rel=1e-12)
    assert (result.actual_start_hours, result.actual_end_hours) == (0, 10)
    assert result.fit is None
    assert result.interval_withheld == "not_propagated_through_balance"


def test_a_fed_batch_yield_counts_the_delivered_substrate():
    result = _evaluate(
        YIELD,
        _vessel(volume=lambda t: 1 + t / 10)
        | {
            "formed_concentration": _points([0, 10], lambda t: t / 2),
            "consumed_concentration": _points([0, 10], lambda t: 20 - t),
            "consumed_delivered": _points(HOURS, lambda t: 10 * t),
        },
    )
    assert _value(result) == pytest.approx((5 * 2) / (20 * 1 + 100 - 10 * 2), rel=1e-12)
    assert result.interval_withheld == "not_propagated_through_balance"


def test_a_yield_above_the_stoichiometric_ceiling_is_still_reported():
    result = _evaluate(
        YIELD,
        _vessel(volume=lambda t: 1.0)
        | {
            "formed_concentration": _points([0, 10], lambda t: t),
            "consumed_concentration": _points([0, 10], lambda t: 20 - t),
        },
    )
    assert _value(result) == pytest.approx(1.0, rel=1e-12)
    assert result.value > 2 * 46.069 / 180.156


@pytest.mark.parametrize(
    ("censoring", "residual", "range_end", "scalar"),
    [
        ("left", 2, 0.25, None),
        ("left", 10, None, None),
        ("left", 12, None, None),
        (None, 2, None, 0.25),
    ],
)
def test_yield_from_ten_grams_of_substrate_with_a_residual(censoring, residual, range_end, scalar):
    result = _evaluate(
        YIELD,
        {
            "volume": [(0, 1), (1, 1)],
            "formed_concentration": [(0, 0), (1, 2)],
            "consumed_concentration": [
                (0, 10),
                Observation("residual", ACQUISITION, "good", residual, 1, censoring=censoring),
            ],
        },
    )
    assert result.value == scalar
    assert result.display_value is None
    if censoring is None:
        assert _value(result) == 0.25
        assert result.bounds is None
        return
    assert result.outcome == "bounded"
    assert result.reason == "residual_below_quantification_limit"
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (0.20, range_end)
    (assay,) = result.bounds.assays
    assert (assay.assay_origin, assay.reporting_limit_g_per_l) == ("residual", residual)


@pytest.mark.reference
def test_yield_does_not_drop_a_censored_product_at_the_start():
    result = _evaluate(
        YIELD,
        {
            "volume": [(0, 1), (12, 1), (24, 1)],
            "formed_concentration": [
                Observation("start", ACQUISITION, "good", 0.1, 0, censoring="left"),
                (12, 2),
                (24, 4),
            ],
            "consumed_concentration": [(0, 10), (12, 7), (24, 4)],
        },
        gap=12,
    )
    assert (result.value, result.reason, result.role) == (
        None,
        "result_censored",
        "formed_concentration",
    )


def test_yield_keeps_its_scalar_when_a_censored_interior_assay_has_no_effect():
    result = _evaluate(
        YIELD,
        {
            "volume": [(0, 1), (2, 1)],
            "formed_concentration": [(0, 0), (1, 1), (2, 2)],
            "consumed_concentration": [
                (0, 10),
                Observation("interior", ACQUISITION, "good", 2, 1, censoring="left"),
                (2, 2),
            ],
        },
        gap=2,
    )
    assert _value(result) == 0.25
    assert result.bounds is None


@pytest.mark.parametrize("limit", [0, -2])
def test_yield_excludes_and_records_a_nonpositive_reporting_limit(limit, caplog):
    result = _evaluate(
        YIELD,
        {
            "volume": [(0, 1), (2, 1)],
            "formed_concentration": [(0, 0), (1, 1), (2, 2)],
            "consumed_concentration": [
                (0, 10),
                Observation("invalid-limit", ACQUISITION, "good", limit, 1, censoring="left"),
                (2, 2),
            ],
        },
        gap=2,
    )
    assert _value(result) == 0.25
    assert result.accounting["consumed_concentration"].missing_value == 1
    assert (
        f"Assay invalid-limit reporting limit must be positive, got {limit} g/L" in caplog.messages
    )


def test_yield_combines_censored_opening_and_closing_assays_in_opposite_directions():
    result = _evaluate(
        YIELD,
        {
            "volume": [(0, 1), (1, 1)],
            "formed_concentration": [(0, 0), (1, 2)],
            "consumed_delivered": [(0, 0), (1, 8)],
            "consumed_concentration": [
                Observation("opening", ACQUISITION, "good", 2, 0, censoring="left"),
                Observation("closing", ACQUISITION, "good", 4, 1, censoring="left"),
            ],
        },
    )
    assert result.outcome == "bounded"
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (0.20, 0.50)
    assert [assay.assay_origin for assay in result.bounds.assays] == ["opening", "closing"]


def test_net_formation_bounds_substrate_consumption_with_a_censored_residual():
    inputs: dict[BalanceRole, RunEvaluationInput] = {
        "volume": _input([(0, 1), (5, 1)]),
        "concentration": _input(
            [(0, 10), Observation("residual", ACQUISITION, "good", 2, 5, censoring="left")]
        ),
    }
    result = evaluate_fixture(
        balance_spec(NET, inputs, gap=5),
        inputs,
        opening=OpeningContext(RUN, 0, substrates=frozenset({"glucose"})),
        formation_species="glucose",
    )
    assert result.outcome == "bounded"
    assert result.opening_amount is not None
    assert result.opening_amount.assay_origin == "0"
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (-10, -8)


def test_net_formation_bounds_keep_a_width_outside_the_number_range():
    # The closing assay adds up to 1.2e308 g in the vessel and 0.6e308 g in the sample.
    residual = Observation("residual", ACQUISITION, "good", 0.3e308, 2, censoring="left")
    inputs: dict[BalanceRole, RunEvaluationInput] = {
        "volume": _input([(0, 4), (2, 4)]),
        "concentration": _input([(0, 0.125e308), residual]),
        "sampled_volume": _input([(0, 0), (2, 4)]),
    }
    result = evaluate_fixture(
        balance_spec(NET, inputs, gap=2),
        inputs,
        opening=OpeningContext(RUN, 0, substrates=frozenset({"glucose"})),
        formation_species="glucose",
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx((-0.25e308, 1.55e308))
    assert [assay.assay_origin for assay in result.bounds.assays] == ["residual"]


def test_yield_keeps_a_finite_endpoint_when_consumption_width_overflows():
    result = _evaluate(
        YIELD,
        {
            "volume": [(0, 4), (2, 4)],
            "formed_concentration": [(0, 0), (2, 1)],
            "consumed_concentration": [
                (0, 0.125e308),
                Observation("residual", ACQUISITION, "good", 0.3e308, 2, censoring="left"),
            ],
            "sampled_volume": [(0, 0), (2, 4)],
        },
        gap=2,
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (6 / 2.5e307, None)


def test_yield_preserves_a_positive_endpoint_after_a_large_change_in_consumption():
    # Consumption is x - 1e17 + 1. Its maximum is 1 even though 1e17 + 1 rounds to 1e17.
    result = retain_balance_result(
        _evaluate(
            YIELD,
            {
                "volume": [(0, 1), (1, 1)],
                "formed_concentration": [(0, 0), (1, 1)],
                "consumed_concentration": [
                    Observation("opening", ACQUISITION, "good", 1e17, 0, censoring="left"),
                    (1, 1e17),
                ],
                "consumed_delivered": [(0, 0), (1, 1)],
            },
        )
    )
    assert result.outcome == "bounded"
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (1, None)


@pytest.mark.parametrize(
    "interior", [(1, 1), Observation("interior", ACQUISITION, "good", 1, 1, censoring="left")]
)
@pytest.mark.parametrize(
    ("volume", "formed", "consumed"),
    [pytest.param(1, 1e308, 0.1, id="ratio"), pytest.param(2, 1, 1e308, id="denominator")],
)
def test_a_scalar_yield_outside_the_number_range_is_refused(interior, volume, formed, consumed):
    result = retain_balance_result(
        _evaluate(
            YIELD,
            {
                "volume": [(0, volume), (2, volume)],
                "formed_concentration": [(0, 0), (2, formed)],
                "consumed_concentration": [(0, consumed), interior, (2, 0)],
            },
            gap=2,
        )
    )
    assert (result.outcome, result.reason) == ("incompatible", "out_of_range")
    assert (result.value, result.bounds, result.display_value) == (None, None, None)


def test_net_formation_refuses_samples_whose_total_is_outside_the_number_range():
    result = _evaluate(
        NET,
        {
            "volume": [(0, 1), (2, 1)],
            "concentration": [(0, 2), (1, 2), (2, 2)],
            "sampled_volume": [(0, 0), (1, 5e307), (2, 1e308)],
        },
        gap=2,
    )
    assert (result.outcome, result.reason) == ("incompatible", "out_of_range")
    assert (result.value, result.bounds) == (None, None)


def test_a_phase_window_reads_the_resolved_phase_like_an_interval():
    def inputs(instance=None):
        return {
            role: _input(points, instance=instance)
            for role, points in (_vessel() | {"concentration": _points(HOURS, math.exp)}).items()
        }

    phase = _evaluate(GROWTH, inputs(ResolvedInterval(PHASE, 2.5, 7.5)), PHASE_WINDOW)
    interval = _evaluate(
        GROWTH, inputs(), {"kind": "interval", "start_hours": 2.5, "end_hours": 7.5}
    )
    assert _value(phase) == _value(interval) == pytest.approx(1, rel=1e-12)
    assert (phase.actual_start_hours, phase.actual_end_hours) == (3, 7)


def test_every_input_accounts_for_every_observation_in_evaluator_order():
    def observation(index, value, time, quality="good"):
        return Observation(
            origin_id=f"o{index}",
            acquisition_id=ACQUISITION,
            quality=quality,
            value=value,
            time_hours=time,
        )

    concentration = [
        *[observation(t, math.exp(t), t) for t in range(11)],
        observation(20, 1.0, 5.5, "bad"),
        observation(21, None, 5.5),
        observation(22, math.nan, 5.5),
        observation(23, 1.0, None),
        observation(24, 0.0, 6.5),
        observation(25, -1.0, 6.25),
    ]
    result = _evaluate(
        GROWTH,
        _vessel(sampled=lambda _: 0) | {"concentration": concentration},
        {"kind": "interval", "start_hours": 2.5, "end_hours": 7.5},
    )

    assert _value(result) == pytest.approx(1, rel=1e-12)
    assert result.accounting == {
        "sampled_volume": BalanceInputAccounting(outside_window=4, included=7),
        "concentration": BalanceInputAccounting(
            quality_excluded=1,
            missing_value=2,
            untimed=1,
            outside_window=6,
            nonpositive=2,
            included=5,
        ),
    }
    assert result.accounting["concentration"].total == len(concentration)
    assert list(result.accounting) == ["sampled_volume", "concentration"]


def test_an_online_reading_on_a_window_bound_is_its_own_bracket():
    result = _evaluate(
        NET,
        _vessel(sampled=lambda _: 0) | {"concentration": _points(HOURS, lambda t: 1 + t)},
        {"kind": "interval", "start_hours": 2, "end_hours": 8},
        inoculation=2,
    )
    assert _value(result) == pytest.approx(2 * (9 - 3), rel=1e-12)
    assert result.accounting["sampled_volume"] == BalanceInputAccounting(
        outside_window=4, included=7
    )
