"""Closure arithmetic on amounts of an element, as a published ledger prints them."""

import math

import pytest

from app.services.balance.kernel.elements import (
    ClosureTotals,
    ElementTerms,
    element_closure_from_terms,
)
from app.services.balance.kernel.refusals import Refusal, RefusalReason


def _terms(*, start=0.0, end=0.0, delivered=0.0, withdrawn=0.0, removed=0.0):
    return ElementTerms(start, end, delivered, withdrawn, removed)


def _totals(terms, **amounts):
    totals = element_closure_from_terms(terms, **amounts)
    assert isinstance(totals, ClosureTotals), totals
    return totals


@pytest.mark.core
def test_oxygen_is_on_the_output_side_of_an_electron_closure():
    totals = _totals(
        {"fed": _terms(delivered=262.315), "made": _terms(end=50.0, removed=27.594)},
        net_oxygen_uptake_mol=57.630,
    )
    assert (totals.in_mol, totals.oxygen_mol, totals.out_mol) == pytest.approx(
        (262.315, 230.52, 258.114)
    )
    assert totals.closure == pytest.approx(1.174595, abs=5e-7)
    assert totals.unaccounted_mol == pytest.approx(-45.799)
    assert (totals.closure_if_used, totals.unaccounted_if_used_mol) == (
        totals.closure,
        totals.unaccounted_mol,
    )


@pytest.mark.core
def test_a_negative_net_oxygen_uptake_is_counted_unclipped():
    totals = _totals({"s": _terms(start=10.0, end=12.0)}, net_oxygen_uptake_mol=-0.5)
    assert (totals.oxygen_mol, totals.closure) == pytest.approx((-2.0, 1.0))
    assert totals.unaccounted_mol == pytest.approx(0, abs=1e-12)


def test_left_out_ingredients_change_only_the_closure_if_used():
    totals = _totals({"s": _terms(start=4.0, end=4.0)}, left_out_mol=1.0)
    assert totals.closure is None
    assert totals.closure_withheld is RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE
    assert totals.unaccounted_mol == 0
    assert (totals.closure_if_used, totals.unaccounted_if_used_mol) == (0, 1)
    assert totals.closure_if_used_withheld is None


def test_exactly_five_percent_consumed_gives_a_ratio():
    totals = _totals({"s": _terms(start=100, end=95), "p": _terms(end=4)})
    assert totals.closure == pytest.approx(0.8)
    assert totals.unaccounted_mol == pytest.approx(1)


def test_left_out_ingredients_count_on_each_side_if_used():
    totals = _totals({"s": _terms(start=10, end=5), "p": _terms(end=3)}, left_out_mol=(-1, 2))
    assert (totals.closure, totals.unaccounted_mol) == pytest.approx((0.6, 2))
    assert (totals.closure_if_used, totals.unaccounted_if_used_mol) == pytest.approx((4 / 7, 3))


def test_terms_that_bring_nothing_in_are_refused_and_non_numbers_are_the_callers_defect():
    refused = Refusal(RefusalReason.NON_POSITIVE_INPUT)
    assert element_closure_from_terms({"p": _terms(end=1.0)}) == refused
    assert element_closure_from_terms({}) == refused
    assert element_closure_from_terms({"s": _terms(start=1.0)}, left_out_mol=-1.0) == refused
    with pytest.raises(ValueError, match="start_mol.*finite"):
        _terms(start=math.nan)
    with pytest.raises(ValueError, match="net_oxygen_uptake_mol.*finite"):
        element_closure_from_terms({"s": _terms(start=1.0)}, net_oxygen_uptake_mol=math.inf)
