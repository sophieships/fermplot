"""Balance refusals through the evaluator: each names its reason, its input role and the run.

Units are g, L and h throughout.
"""

import math

import pytest

from app.services.balance.evaluator import BalanceInputAccounting
from app.services.balance.kernel import RefusalReason
from app.services.scientific_methods import (
    NonDetect,
    Observation,
    Outcome,
    ReasonCode,
    ResolvedInterval,
    Unresolved,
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
    YIELD,
    evaluate_fixture,
)
from tests.scientific_balance_fixtures import (
    balance_spec as _spec,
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
        "sampled_volume": _input(_points(HOURS, lambda _: 0), instance=instance),
        "concentration": _input(concentration, **{"instance": instance, field: unresolved}),
    }
    result = _evaluate(GROWTH, inputs, window)
    assert (result.reason, result.role) == (unresolved.reason, "concentration")
    assert result.accounting == {
        "sampled_volume": BalanceInputAccounting(),
        "concentration": BalanceInputAccounting(),
    }


def test_inputs_that_contradict_the_spec_or_each_other_are_caller_defects():
    growth = _vessel(sampled=lambda _: 0) | {"concentration": _points(HOURS, math.exp)}
    spec = _spec(GROWTH, growth)
    with pytest.raises(ValueError, match="roles"):
        evaluate_fixture(spec, {"sampled_volume": _input(growth["sampled_volume"])})
    concentration = _input(growth["concentration"])
    for sampled, reason in (
        (_input(growth["sampled_volume"], run=OTHER_RUN), "belongs to one run"),
        (_input(growth["sampled_volume"], unit=None, dimensionless=True), "dimensionless"),
        (
            _input(growth["sampled_volume"], unit=Unresolved(ReasonCode.PHASE_MISSING)),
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
            evaluate_fixture(spec, {"concentration": concentration, "sampled_volume": sampled})
    phase_spec = _spec(GROWTH, growth, PHASE_WINDOW)
    with pytest.raises(ValueError, match="phase instance"):
        evaluate_fixture(
            phase_spec,
            {
                "sampled_volume": _input(
                    growth["sampled_volume"], instance=ResolvedInterval(PHASE, 0, 10)
                ),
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


@pytest.mark.parametrize(
    ("method", "inputs", "role", "time"),
    [
        (
            NET,
            {
                "concentration": [
                    NonDetect("start", ACQUISITION, "good", None, 0),
                    (0.5, 2),
                    (10, 4),
                ]
            },
            "concentration",
            0,
        ),
        (
            NET,
            {
                "concentration": [
                    (0, 2),
                    (8, 4),
                    NonDetect("end", ACQUISITION, "good", None, 10),
                ]
            },
            "concentration",
            10,
        ),
        (
            YIELD,
            {
                "formed_concentration": [(0, 1), (10, 4)],
                "consumed_concentration": [
                    NonDetect("start", ACQUISITION, "good", None, 0),
                    (1, 4),
                    (10, 2),
                ],
            },
            "consumed_concentration",
            0,
        ),
    ],
)
def test_a_missing_endpoint_cannot_shorten_a_balance(method, inputs, role, time):
    result = _evaluate(method, _vessel() | inputs)
    assert (result.value, result.reason, result.role, result.time_hours) == (
        None,
        "assay_not_detected",
        role,
        time,
    )


def test_unknown_last_biomass_cannot_shorten_a_specific_rate():
    result = _evaluate(
        "mean_specific_rate:v1",
        {
            "volume": [(0, 1), (3, 1)],
            "biomass": [(0, 3), (1.5, 3.75), NonDetect("end", ACQUISITION, "good", None, 3)],
            "species": [(0, 0), (1.5, 0.3), (3, 0.90)],
        },
        gap=3,
        direction="formation",
    )
    assert (result.reason, result.role, result.time_hours) == ("assay_not_detected", "biomass", 3)
