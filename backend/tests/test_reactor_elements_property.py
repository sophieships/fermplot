"""Property coverage for element closure on terms already in moles of the element.

Set ``FERMPLOT_PROPERTY_MAX_EXAMPLES`` for an extended, randomized search.
"""

from __future__ import annotations

import math
import os

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.reactor_elements import ElementTerms, element_closure_from_terms
from app.services.reactor_refusals import Refusal

_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_settings = settings(
    max_examples=int(_EXTENDED or "300"), deadline=None, derandomize=_EXTENDED is None
)

_moles = st.floats(min_value=0.0, max_value=50.0)
_signed = st.floats(min_value=-5.0, max_value=5.0)
_names = st.sampled_from(("glucose", "biomass", "ethanol", "acetate", "carbon_dioxide", "ammonia"))


@st.composite
def _ledgers(draw: st.DrawFn) -> dict[str, ElementTerms]:
    species = draw(st.lists(_names, min_size=1, max_size=6, unique=True))
    return {
        name: ElementTerms(
            start_mol=draw(_moles),
            end_mol=draw(_moles),
            delivered_mol=draw(_moles),
            withdrawn_mol=draw(_moles),
            removed_mol=draw(_signed),
        )
        for name in species
    }


def _pass_through(terms: ElementTerms, amount: float) -> ElementTerms:
    return ElementTerms(
        start_mol=terms.start_mol,
        end_mol=terms.end_mol,
        delivered_mol=terms.delivered_mol + amount,
        withdrawn_mol=terms.withdrawn_mol + amount,
        removed_mol=terms.removed_mol,
    )


@given(
    ledger=_ledgers(),
    amount=st.floats(min_value=0.0, max_value=50.0),
    data=st.data(),
    uptake=_signed,
)
@_settings
def test_a_pass_through_stream_leaves_the_remainder_and_an_admitted_ratio_unchanged(
    ledger, amount, data, uptake
):
    name = data.draw(st.sampled_from(sorted(ledger)))
    flowed = {**ledger, name: _pass_through(ledger[name], amount)}

    before = element_closure_from_terms(ledger, net_oxygen_uptake_mol=uptake)
    after = element_closure_from_terms(flowed, net_oxygen_uptake_mol=uptake)

    if isinstance(before, Refusal):
        return
    assert not isinstance(after, Refusal)
    assert after.unaccounted_mol == pytest.approx(before.unaccounted_mol, abs=1e-9)
    assert after.in_mol == pytest.approx(before.in_mol + amount, abs=1e-9)
    # The 5 % rule compares consumption with `in`, which the stream raises.
    if before.closure is not None and after.closure is not None:
        assert after.closure == pytest.approx(before.closure, rel=1e-9)


# The leftover substrate stays below the 5 % rule's limit, where the ratio is withheld.
@given(
    consumed=st.lists(st.floats(min_value=0.01, max_value=50.0), min_size=1, max_size=4),
    weights=st.lists(st.floats(min_value=0.01, max_value=1.0), min_size=1, max_size=4),
    leftover=st.floats(min_value=0.0, max_value=4.0),
)
@_settings
def test_a_run_that_conserves_the_element_closes_at_one(consumed, weights, leftover):
    total = math.fsum(consumed)
    start = leftover * total
    shares = [weight / math.fsum(weights) for weight in weights]
    formed = [total * share for share in shares]
    substrates = {
        f"substrate {i}": ElementTerms(
            start_mol=start + amount,
            end_mol=start,
            delivered_mol=0.0,
            withdrawn_mol=0.0,
            removed_mol=0.0,
        )
        for i, amount in enumerate(consumed)
    }
    products = {
        f"product {i}": ElementTerms(
            start_mol=0.0,
            end_mol=amount / 2,
            delivered_mol=0.0,
            withdrawn_mol=amount / 4,
            removed_mol=amount / 4,
        )
        for i, amount in enumerate(formed)
    }

    totals = element_closure_from_terms(substrates | products)

    assert not isinstance(totals, Refusal)
    assert totals.closure == pytest.approx(1.0, rel=1e-12)
    assert totals.unaccounted_mol == pytest.approx(0.0, abs=1e-12 * total)
    assert totals.in_mol - totals.out_mol - totals.accumulated_mol == pytest.approx(
        totals.unaccounted_mol, abs=1e-9
    )
