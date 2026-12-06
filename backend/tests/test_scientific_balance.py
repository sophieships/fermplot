"""Balance methods through the evaluator, on runs whose answers are derived in closed form.

Every expected value is written out from the run's definition, never read back from the
module. Units are g, L and h throughout.
"""

import math
from uuid import UUID

import pytest

from app.schemas.rate_interval import rate_interval, slope_interval
from app.schemas.retained_inputs import RetainedScalarResult
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.reactor_balance import corrected_log_amounts
from app.services.reactor_record import (
    MeasuredVolume,
    ReactorRecord,
    Series,
    VolumeReading,
)
from app.services.reactor_refusals import RefusalReason
from app.services.scientific_balance import evaluate_balance
from app.services.scientific_methods import (
    Observation,
    ObservationAccounting,
    Outcome,
    RateObservationAccounting,
    ReasonCode,
    ResolvedInterval,
    Unresolved,
    evaluate,
)
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    GAP,
    GROWTH,
    HOURS,
    NET,
    OTHER_RUN,
    PHASE,
    PHASE_WINDOW,
    RUN,
    UNIT,
    YIELD,
)
from tests.scientific_balance_fixtures import (
    balance_spec as _spec,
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


def test_the_growth_fit_and_interval_are_rate_v1s_on_the_corrected_series():
    concentration = _points(HOURS, lambda t: math.exp(0.2 * t + 0.02 * (-1) ** t))
    vessel = _vessel(volume=lambda t: 2 - 0.05 * t, sampled=lambda t: 0.05 * t)
    result = _evaluate(GROWTH, vessel | {"concentration": concentration})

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
        _vessel() | {"concentration": concentration},
        {"kind": "interval", "start_hours": 2.5, "end_hours": 7.5},
    )

    assert _value(result) == pytest.approx(1, rel=1e-12)
    assert result.accounting == {
        "volume": ObservationAccounting(outside_window=4, included=7),
        "concentration": RateObservationAccounting(
            quality_excluded=1,
            missing_value=2,
            untimed=1,
            outside_window=6,
            nonpositive=2,
            included=5,
        ),
    }
    assert result.accounting["concentration"].total == len(concentration)
    assert list(result.accounting) == ["volume", "concentration"]


def test_an_online_reading_on_a_window_bound_is_its_own_bracket():
    result = _evaluate(
        NET,
        _vessel() | {"concentration": _points(HOURS, lambda t: 1 + t)},
        {"kind": "interval", "start_hours": 2, "end_hours": 8},
        inoculation=2,
    )
    assert _value(result) == pytest.approx(2 * (9 - 3), rel=1e-12)
    assert result.accounting["volume"] == ObservationAccounting(outside_window=4, included=7)


@pytest.mark.parametrize(
    ("method", "inputs", "gap", "reason", "outcome", "role", "time"),
    [
        pytest.param(
            NET,
            {"volume": [], "concentration": _points(HOURS, lambda t: 1.0)},
            GAP,
            RefusalReason.NO_VOLUME_CHANNEL,
            Outcome.MISSING,
            "volume",
            None,
            id="no-volume",
        ),
        pytest.param(
            NET,
            _vessel() | {"concentration": _points([0, 10.5], lambda t: 1.0)},
            GAP,
            RefusalReason.NO_ONLINE_BRACKET,
            Outcome.MISSING,
            "volume",
            10.5,
            id="no-bracket",
        ),
        pytest.param(
            NET,
            _vessel()
            | {
                "concentration": _points([0, 10], lambda t: 1.0),
                "delivered": _points(HOURS[1:], lambda t: t),
            },
            GAP,
            RefusalReason.NO_ONLINE_BRACKET,
            Outcome.MISSING,
            "delivered",
            0,
            id="no-delivered-bracket",
        ),
        pytest.param(
            GROWTH,
            _vessel(online=[0, 10]) | {"concentration": _points([0, 5, 10], math.exp)},
            GAP,
            RefusalReason.BRACKET_TOO_WIDE,
            Outcome.MISSING,
            "volume",
            None,
            id="too-wide",
        ),
        pytest.param(
            GROWTH,
            _vessel() | {"concentration": _points([0, 4], math.exp)},
            GAP,
            RefusalReason.INSUFFICIENT_OBSERVATIONS,
            Outcome.MISSING,
            "concentration",
            None,
            id="insufficient",
        ),
        pytest.param(
            YIELD,
            _vessel(online=HOURS + [11.0])
            | {
                "formed_concentration": _points([0, 1], lambda t: 1 + t),
                "consumed_concentration": _points([10, 11], lambda t: 30 - t),
            },
            GAP,
            RefusalReason.NO_SHARED_INTERVAL,
            Outcome.MISSING,
            None,
            None,
            id="no-shared",
        ),
        pytest.param(
            YIELD,
            _vessel()
            | {
                "formed_concentration": _points([0, 10], lambda t: 1 + t),
                "consumed_concentration": _points([0, 10], lambda t: 5 + t),
            },
            GAP,
            RefusalReason.NON_POSITIVE_CONSUMPTION,
            Outcome.INCOMPATIBLE,
            "consumed_concentration",
            None,
            id="not-consumed",
        ),
        pytest.param(
            GROWTH,
            _vessel() | {"concentration": [(0, 1.0), (1, 0.0), (2, 2.0), (3, 0.0)]},
            GAP,
            RefusalReason.NON_POSITIVE_AMOUNT,
            Outcome.MISSING,
            "concentration",
            None,
            id="non-positive-amount",
        ),
        pytest.param(
            NET,
            _vessel(volume=lambda t: 10.0 - t) | {"concentration": _points(HOURS, lambda t: 1.0)},
            GAP,
            RefusalReason.NON_POSITIVE_VOLUME,
            Outcome.INCOMPATIBLE,
            "volume",
            10,
            id="non-positive-volume",
        ),
        pytest.param(
            NET,
            _vessel() | {"concentration": [(0, 1.0), (4, 2.0), (4, 3.0), (8, 1.0)]},
            GAP,
            RefusalReason.REPEATED_TIME,
            Outcome.AMBIGUOUS,
            "concentration",
            4,
            id="repeated-concentration-time",
        ),
        pytest.param(
            YIELD,
            _vessel()
            | {
                "formed_concentration": _points([0, 10], lambda t: t),
                "consumed_concentration": _points([0, 10], lambda t: 20 - t),
                "consumed_delivered": [*_points(HOURS, lambda t: t), (3.0, 3.0)],
            },
            GAP,
            RefusalReason.REPEATED_TIME,
            Outcome.AMBIGUOUS,
            "consumed_delivered",
            3,
            id="repeated-delivered-time",
        ),
        pytest.param(
            NET,
            _vessel()
            | {
                "concentration": _points([0, 6], lambda t: 1.0),
                "delivered": _points(HOURS, lambda t: 2.5 * t if t <= 2 else t - 2),
            },
            GAP,
            RefusalReason.DECREASING_COUNTER,
            Outcome.INCOMPATIBLE,
            "delivered",
            2,
            id="decreasing-delivered",
        ),
        pytest.param(
            GROWTH,
            _vessel(sampled=lambda t: 0.1 * t - (0.2 if t >= 5 else 0))
            | {"concentration": _points(HOURS, math.exp)},
            GAP,
            RefusalReason.DECREASING_COUNTER,
            Outcome.INCOMPATIBLE,
            "sampled_volume",
            4,
            id="decreasing-sampled-volume",
        ),
        pytest.param(
            NET,
            _vessel(sampled=lambda t: math.inf if t == 7 else 0.0)
            | {"concentration": _points([0, 10], lambda t: 1.0)},
            GAP,
            ReasonCode.NON_FINITE_VALUE,
            Outcome.INCOMPATIBLE,
            "sampled_volume",
            None,
            id="non-finite",
        ),
    ],
)
def test_each_refusal_is_a_no_result_reason_with_its_role_and_time(
    method, inputs, gap, reason, outcome, role, time
):
    result = _evaluate(method, inputs, gap=gap)
    assert (result.outcome, result.reason, result.role, result.time_hours) == (
        outcome,
        reason,
        role,
        time,
    )
    assert result.value is None


@pytest.mark.parametrize(
    ("method", "inputs", "role", "segment"),
    [
        pytest.param(
            GROWTH,
            _vessel(online=[0, 10]) | {"concentration": _points([0, 5, 10], math.exp)},
            "volume",
            (0, 10),
            id="value",
        ),
        pytest.param(
            NET,
            _vessel(online=[t / 4 for t in range(41)])
            | {
                "sampled_volume": _points([2, 4, 6], lambda t: 0.1 * t),
                "concentration": _points([2, 4, 6], lambda t: 1.0),
            },
            "sampled_volume",
            (2, 4),
            id="integral",
        ),
    ],
)
def test_a_gap_wider_than_the_cap_names_its_role_and_segment(method, inputs, role, segment):
    result = _evaluate(method, inputs, gap=0.5, inoculation=2)
    assert (result.outcome, result.reason, result.role, result.time_hours) == (
        Outcome.MISSING,
        RefusalReason.BRACKET_TOO_WIDE,
        role,
        None,
    )
    assert (result.segment_start_hours, result.segment_end_hours) == segment


@pytest.mark.parametrize(
    ("field", "unresolved", "window"),
    [
        ("unit", Unresolved(ReasonCode.OUTPUT_UNIT_INCOMPATIBLE), None),
        ("acquisition", Unresolved(ReasonCode.ACQUISITION_AMBIGUOUS), None),
        ("instance", Unresolved(ReasonCode.PHASE_MISSING), PHASE_WINDOW),
    ],
)
def test_unresolved_context_of_any_input_refuses_with_that_input_and_reads_nothing(
    field, unresolved, window
):
    concentration = _points(HOURS, math.exp)
    instance = ResolvedInterval(PHASE, 0, 10) if window else None
    inputs = {
        "volume": _input(_points(HOURS, lambda t: 2.0), instance=instance),
        "concentration": _input(concentration, **{"instance": instance, field: unresolved}),
    }
    result = _evaluate(GROWTH, inputs, window)
    assert (result.reason, result.role) == (unresolved.reason, "concentration")
    assert result.accounting == {
        "volume": ObservationAccounting(),
        "concentration": RateObservationAccounting(),
    }


def test_inputs_that_contradict_the_spec_or_each_other_are_caller_defects():
    growth = _vessel() | {"concentration": _points(HOURS, math.exp)}
    spec = _spec(GROWTH, growth)
    with pytest.raises(ValueError, match="roles"):
        evaluate_balance(spec, {"volume": _input(growth["volume"])})
    concentration = _input(growth["concentration"])
    for volume, reason in (
        (_input(growth["volume"], run=OTHER_RUN), "belongs to one run"),
        (_input(growth["volume"], unit=None, dimensionless=True), "dimensionless"),
        (
            _input(growth["volume"], unit=Unresolved(ReasonCode.PHASE_MISSING)),
            "reason for values_unit_id",
        ),
        (
            _input(
                [
                    Observation(
                        origin_id="x",
                        acquisition_id=OTHER_RUN,
                        quality="good",
                        value=2.0,
                        time_hours=0.0,
                    )
                ]
            ),
            "observation x.*acquisition",
        ),
    ):
        with pytest.raises(ValueError, match=reason):
            evaluate_balance(spec, {"concentration": concentration, "volume": volume})
    phase_spec = _spec(GROWTH, growth, PHASE_WINDOW)
    with pytest.raises(ValueError, match="phase instance"):
        evaluate_balance(
            phase_spec,
            {
                "volume": _input(growth["volume"], instance=ResolvedInterval(PHASE, 0, 10)),
                "concentration": _input(
                    growth["concentration"], instance=ResolvedInterval(PHASE, 0, 9)
                ),
            },
        )


def test_formation_without_an_opening_names_the_run_and_species():
    result = _evaluate(NET, _vessel() | {"concentration": [(5, 2), (10, 4)]})
    assert (result.outcome, result.reason, result.run_id, result.species) == (
        Outcome.MISSING,
        "opening_amount_missing",
        RUN,
        "product",
    )


def test_formation_evidence_distinguishes_missing_inoculation():
    result = _evaluate(NET, _vessel() | {"concentration": [(5, 2), (10, 4)]}, inoculation=None)
    assert (result.outcome, result.reason, result.run_id, result.species) == (
        Outcome.MISSING,
        "inoculation_event_missing",
        RUN,
        "product",
    )
    assert result.inoculation_event_count == 0
