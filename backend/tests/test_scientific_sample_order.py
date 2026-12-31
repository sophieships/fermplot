"""Sample order at tied event times, through the balance evaluator."""

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.schemas.run_solutions import RunSolutionDeclare
from app.services.balance.evaluator import evaluate_balance_spec
from app.services.balance.kernel import SampleOrder, WithdrawalSource
from app.services.balance.run_facts import RunFacts, SolutionFacts, Withdrawals
from app.services.balance.run_facts.terms import AddedSpecies
from app.services.solution_strengths import Strengths
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    OTHER_RUN,
    RUN,
    UNIT,
    balance_spec,
    run_input,
    vessel_facts,
)

pytestmark = pytest.mark.reference

ORDERS = {"assumed": None, "before": SampleOrder.BEFORE, "after": SampleOrder.AFTER}


def _addition(hour: float, grams: float) -> SolutionFacts:
    return SolutionFacts(
        ACQUISITION,
        RunSolutionDeclare(name="Feed", lines=[]),
        Strengths({}, {"glucose": 400}, None, (), {}),
        additions=AddedSpecies({}, {"glucose": ((hour, grams),)}),
    )


def _evaluate(spec, inputs, volume, **facts):
    run_facts, channels = vessel_facts(RUN, UNIT, volume, **facts)
    assert isinstance(run_facts, RunFacts)
    identities = {
        UNIT: MetricIdentity("concentration", "dry_cell_weight"),
        OTHER_RUN: MetricIdentity("concentration", "glucose"),
    }
    return evaluate_balance_spec(spec, inputs, identities, {}, facts=run_facts, channels=channels)


def _formation(readings, volume, **facts):
    inputs = {"concentration": run_input(readings)}
    spec = balance_spec("net_formation:v1", inputs, gap=22)
    spec.inputs["concentration"] = spec.inputs["concentration"].model_copy(
        update={"metric_id": OTHER_RUN}
    )
    return _evaluate(spec, inputs, volume, **facts)


def _assumption(*, samples=0, additions=0):
    note = {
        "coincident_sample_times": samples,
        "rule_id": "sample_order_default",
        "rule_version": 1,
    }
    return note | ({"coincident_addition_times": additions} if additions else {})


@pytest.mark.parametrize(
    ("order", "volumes"),
    [
        ("assumed", (2, 1.9, 1.8)),
        ("before", (2, 1.9, 1.8)),
        ("after", (1.9, 1.8, 1.7)),
    ],
)
def test_draws_on_the_volume_clock_give_one_amount_in_either_declared_order(order, volumes):
    hours = (0, 10, 20)
    result = _formation(
        [(0, 1), (10, 3), (20, 5)],
        list(zip(hours, volumes, strict=True)),
        withdrawals=Withdrawals(WithdrawalSource.SAMPLES, tuple((hour, 0.1) for hour in hours)),
        sample_hours=frozenset(hours),
        sample_order=ORDERS[order],
    )
    assert result.value == pytest.approx(7.4)
    expected = _assumption(samples=3) if order == "assumed" else None
    assert result.sample_order_assumption == expected


@pytest.mark.parametrize(("order", "amount"), [("assumed", 8.1), ("before", 8.1), ("after", 8.5)])
def test_draws_between_volume_readings_follow_the_declared_order(order, amount):
    result = _formation(
        [(1, 1), (2, 5)],
        [(0, 2), (3, 2)],
        withdrawals=Withdrawals(WithdrawalSource.SAMPLES, ((1, 0.1), (2, 0.1))),
        sample_hours=frozenset({1, 2}),
        sample_order=ORDERS[order],
    )
    assert result.value == pytest.approx(amount)
    expected = _assumption(samples=2) if order == "assumed" else None
    assert result.sample_order_assumption == expected


@pytest.mark.parametrize(("hour", "amount"), [(1, 6), (1.5, 6), (2, 8)])
def test_only_an_addition_on_a_window_bound_needs_an_assumed_order(hour, amount):
    result = _formation([(1, 1), (2, 5)], [(0, 2), (3, 2)], solutions=(_addition(hour, 2),))
    assert result.value == pytest.approx(amount)
    expected = None if hour == 1.5 else _assumption(additions=1)
    assert result.sample_order_assumption == expected


@pytest.mark.parametrize(
    ("middle", "hour", "order", "fitted", "assumed"),
    [
        (1, 1, "assumed", 9 / 14, True),
        (1, 1, "after", 5 / 7, False),
        (1, 2, "assumed", 9 / 14, False),
        (1.5, 1.5, "assumed", 2 / 3, False),
    ],
    ids=["default", "declared-after", "between-readings", "zero-weight"],
)
def test_a_rate_assumes_an_order_only_for_an_addition_that_moves_it(
    middle, hour, order, fitted, assumed
):
    inputs = {
        "species": run_input([(0, 1), (middle, 2), (3, 4)]),
        "biomass": run_input([(0, 1), (middle, 1), (3, 1)]),
    }
    for method, expected in (("specific_rate:v1", fitted), ("mean_specific_rate:v1", 2 / 3)):
        spec = balance_spec(method, inputs, gap=3, direction="formation")
        spec.inputs["species"] = spec.inputs["species"].model_copy(update={"metric_id": OTHER_RUN})
        result = _evaluate(
            spec,
            inputs,
            [(0, 1), (3, 1)],
            solutions=(_addition(hour, 1),),
            sample_order=ORDERS[order],
        )
        assert result.value == pytest.approx(expected)
        moves = assumed and method == "specific_rate:v1"
        assert result.sample_order_assumption == (_assumption(additions=1) if moves else None)
