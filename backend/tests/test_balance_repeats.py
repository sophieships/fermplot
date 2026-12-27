"""Balance admission of repeat assays on hand-calculated glucose runs."""

from dataclasses import replace
from fractions import Fraction
from itertools import permutations
from uuid import UUID

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.services.balance.evaluator import (
    BalanceEvaluationInput,
    BalanceObservation,
    evaluate_balance_spec,
    retain_balance_result,
)
from app.services.balance.kernel import OpeningContext, WithdrawalSource
from app.services.balance.run_facts import Withdrawals
from app.services.scientific_methods import Observation, Outcome, ResolvedAcquisition
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    NET,
    RUN,
    UNIT,
    balance_spec,
    vessel_facts,
)


def _reading(value, injection="1", *, time=10, sample=10, aliquot="A"):
    return BalanceObservation(
        value=value,
        time_hours=time,
        origin_id=f"S{sample}-{aliquot}-{injection}",
        acquisition_id=ACQUISITION,
        quality="good",
        sample_id=UUID(int=sample),
        sample_code=f"S{sample}",
        aliquot=aliquot,
        injection=injection,
    )


def _formation(repeats, *, draws=((10, 0.1),), limit=None):
    run_input = BalanceEvaluationInput(
        RUN,
        ResolvedAcquisition(ACQUISITION),
        UNIT,
        [_reading(10, time=0, sample=1), *repeats, _reading(2, time=20, sample=20)],
        repeat_limit=limit,
    )
    facts, channels = vessel_facts(
        RUN,
        UNIT,
        [(0, 2.0), (10, 1.9), (20, 1.8)],
        opening=OpeningContext(RUN, 0, substrates=frozenset({"glucose"})),
        withdrawals=Withdrawals(WithdrawalSource.SAMPLES, ((0, 0.1), *draws)),
    )
    return evaluate_balance_spec(
        balance_spec(NET, ("concentration",), gap=10),
        {"concentration": run_input},
        {UNIT: MetricIdentity("concentration", "glucose")},
        {},
        facts=facts,
        channels=channels,
    )


@pytest.mark.reference
def test_repeat_injections_supply_one_balance_value():
    result = _formation([_reading(5), _reading(5.4, "2")])

    assert result.outcome is Outcome.VALUE
    assert result.value == pytest.approx(-14.880)
    (group,) = result.repeat_groups["concentration"]
    assert group.value == 5.2
    assert [reading.origin_id for reading in group.readings] == ["S10-A-1", "S10-A-2"]
    assert result.repeat_disagreements == {}
    accounting = result.accounting["concentration"]
    assert (accounting.pooled_groups, accounting.pooled_readings, accounting.total) == (1, 2, 4)


@pytest.mark.parametrize("limit", [None, 0.1])
def test_repeat_spread_warns_or_withholds_with_readings(limit):
    result = _formation([_reading(5), _reading(6.5, "2")], limit=limit)

    (disagreement,) = result.repeat_disagreements["concentration"]
    assert disagreement.level == "injections"
    assert disagreement.time_hours == 10
    assert [reading.value for reading in disagreement.readings] == [5, 6.5]
    assert disagreement.relative_spread == pytest.approx(0.2608695652)
    stored = retain_balance_result(result).model_dump(mode="json")
    (evidence,) = stored["repeat_disagreements"]["concentration"]
    assert evidence["threshold"] == 0.1
    assert evidence["relative_spread"] == pytest.approx(0.2608695652)
    if limit is None:
        assert result.outcome is Outcome.VALUE
        assert result.value == pytest.approx(-14.825)
        assert not disagreement.withheld
        (group,) = result.repeat_groups["concentration"]
        assert group.value == 5.75
    else:
        assert result.outcome is Outcome.INCOMPATIBLE
        assert result.reason == "repeats_disagree"
        assert (result.role, result.time_hours, result.value) == ("concentration", 10, None)
        assert disagreement.withheld
        assert (stored["role"], stored["time_hours"]) == ("concentration", 10)
        assert (evidence["level"], evidence["time_hours"], evidence["withheld"]) == (
            "injections",
            10,
            True,
        )
        assert [(item["origin_id"], item["value"]) for item in evidence["readings"]] == [
            ("S10-A-1", 5),
            ("S10-A-2", 6.5),
        ]


@pytest.mark.parametrize("limit", [None, 0.1])
def test_repeat_spread_at_exactly_ten_percent_is_accepted(limit):
    result = _formation([_reading(0.95), _reading(1.05, "2")], limit=limit)

    assert result.value == pytest.approx(-15.300)
    assert result.repeat_disagreements == {}


def test_negative_repeat_mean_uses_its_magnitude_for_spread():
    result = _formation([_reading(-1), _reading(-3, "2")], limit=0.1)

    assert result.reason == "repeats_disagree"
    assert result.value is None
    (disagreement,) = result.repeat_disagreements["concentration"]
    assert disagreement.relative_spread == 1


@pytest.mark.parametrize("limit", [None, 0.1])
def test_distinct_readings_with_zero_mean_warn_or_withhold(limit):
    result = _formation([_reading(-1), _reading(1, "2")], limit=limit)

    (disagreement,) = result.repeat_disagreements["concentration"]
    assert disagreement.relative_spread is None
    if limit is None:
        assert not disagreement.withheld
        assert result.value == pytest.approx(-15.400)
    else:
        assert disagreement.withheld
        assert result.reason == "repeats_disagree"
        assert result.value is None


def test_aliquots_get_equal_weight_even_with_different_injection_counts():
    result = _formation([_reading(5), _reading(5.2, "2"), _reading(5.6, aliquot="B")])

    (group,) = result.repeat_groups["concentration"]
    assert group.value == 5.35
    assert result.accounting["concentration"].pooled_readings == 3
    assert result.repeat_disagreements == {}


def test_two_samples_at_one_time_supply_one_value_and_two_withdrawals():
    result = _formation(
        [_reading(5), _reading(5.2, sample=11)],
        draws=((10, 0.05), (10, 0.05)),
    )

    assert result.value == pytest.approx(-14.890)
    (group,) = result.repeat_groups["concentration"]
    assert group.value == 5.1
    assert [reading.sample_code for reading in group.readings] == ["S10", "S11"]


@pytest.mark.parametrize(
    ("reading", "level"),
    [(_reading(6.5, aliquot="B"), "aliquots"), (_reading(6.5, sample=11), "samples")],
)
def test_spread_is_checked_between_aliquot_and_sample_means(reading, level):
    result = _formation([_reading(5), reading], limit=0.1)

    assert result.reason == "repeats_disagree"
    (disagreement,) = result.repeat_disagreements["concentration"]
    assert disagreement.level == level
    assert disagreement.relative_spread == pytest.approx(0.2608695652)


def test_repeat_mean_is_identical_for_every_reading_order():
    readings = [_reading(0.1), _reading(0.2, "2"), _reading(0.3, "3")]
    for order in permutations(readings):
        result = _formation(order)
        (group,) = result.repeat_groups["concentration"]
        assert group.value == 0.2


def test_quality_exclusion_precedes_repeat_spread():
    result = _formation(
        [_reading(5), _reading(5.4, "2"), replace(_reading(30, "3"), quality="suspect")],
        limit=0.1,
    )

    assert result.value == pytest.approx(-14.880)
    assert result.repeat_disagreements == {}
    accounting = result.accounting["concentration"]
    assert (accounting.quality_excluded, accounting.pooled_readings) == (1, 2)


@pytest.mark.parametrize(
    "coincident",
    [
        pytest.param(replace(_reading(0.2, "3"), censoring="left"), id="censored"),
        pytest.param(Observation("untagged", ACQUISITION, "good", 5.2, 10), id="untagged"),
    ],
)
def test_censored_or_untagged_readings_prevent_pooling_at_their_time(coincident):
    result = _formation([_reading(5), _reading(5.4, "2"), coincident])

    assert result.outcome is Outcome.AMBIGUOUS
    assert result.reason == "repeated_time"
    assert (result.role, result.time_hours, result.value) == ("concentration", 10, None)
    assert result.repeat_groups == {}
    assert result.accounting["concentration"].included == 5


@pytest.mark.reference
@pytest.mark.parametrize("limit", [None, 0.1])
def test_unbalanced_repeats_check_exact_spread_between_sample_means(limit):
    # The first aliquot averages 31/6. Equal aliquot weights give 16/3 for the first
    # sample, so its spread against the second sample is (6 - 16/3) / (17/3).
    result = _formation(
        [
            _reading(5),
            _reading(5.2, "2"),
            _reading(5.3, "3"),
            _reading(5.5, aliquot="B"),
            _reading(6, sample=11),
        ],
        draws=((10, 0.04), (10, 0.06)),
        limit=limit,
    )
    (group,) = result.repeat_groups["concentration"]
    assert group.value == float(Fraction(17, 3))
    (decision,) = result.repeat_disagreements["concentration"]
    assert (decision.level, decision.relative_spread) == ("samples", Fraction(2, 17))
    if limit is None:
        assert not decision.withheld
        assert result.value == pytest.approx(Fraction(-89, 6))
    else:
        assert decision.withheld
        assert (result.reason, result.value) == ("repeats_disagree", None)
