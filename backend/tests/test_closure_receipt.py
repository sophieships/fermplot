"""Exact arithmetic and provenance of retained primary closures."""

from fractions import Fraction
from math import inf, nextafter
from random import Random
from uuid import UUID

import pytest

from app.portable.fermplot.closure_receipt import ClosureLedger, ClosureReceipt, ClosureTerms
from app.services.balance.closure_receipt import ledger_digest, ledger_from_result
from app.services.balance.evaluator import retain_balance_result
from app.services.balance.kernel import ClosureTotals, ElementTerms, element_closure_from_terms
from tests.scientific_closure_fixtures import ANAEROBIC, GLUCOSE_FED, NITROGEN, close, counter


@pytest.mark.reference
@pytest.mark.parametrize(
    ("mass", "carbon", "electrons"),
    [(49.2526, 0.0, 0.0), (43.096025, 0.25, 1.05), (55.409175, -0.25, -1.05)],
)
def test_aerobic_receipts_preserve_signed_deficits(mass, carbon, electrons):
    run = {
        "glucose": GLUCOSE_FED,
        "biomass": {"concentration": [(0, 0.0), (10, mass)]},
        "carbon_dioxide": {"removed": counter("carbon_dioxide", 4)},
        "oxygen": {"delivered": counter("oxygen", 3.9)},
    }
    for element, expected in (("carbon", carbon), ("electrons", electrons)):
        result = retain_balance_result(close(element, run))
        ledger = ledger_from_result(result, root_sha256="a" * 64)
        saved = ledger.receipt().model_dump_json()
        receipt = ClosureReceipt.model_validate_json(saved)
        assert receipt.verify(ledger_digest(ledger), digest=ledger_digest) == "agreed"
        assert float(receipt.deficit) == pytest.approx(expected, abs=1e-12)
        assert float(receipt.uptake) == pytest.approx(3.9 if element == "electrons" else 0)
        if element == "electrons":
            doubled = ledger.model_copy(update={"oxygen_mol": 2 * ledger.oxygen_mol})
            assert (
                doubled.receipt().verify(ledger_digest(doubled), digest=ledger_digest) == "mismatch"
            )


def test_retained_withholding_is_distinct_from_a_published_zero():
    run = {"ammonium": {"concentration": [(0, 10.0), (10, 9.9)]}}
    result = retain_balance_result(close("nitrogen", run))
    ledger = ledger_from_result(result, root_sha256="a" * 64)
    assert ledger.ratio is None
    assert ledger.receipt().verify(ledger_digest(ledger), digest=ledger_digest) == "agreed"
    wrong = result.model_copy(update={"outcome": "value", "value": 0.0, "reason": None})
    with pytest.raises(ValueError, match="outcome disagrees"):
        ledger_from_result(wrong, root_sha256="a" * 64)


def test_equal_totals_do_not_allow_substituting_named_species_or_the_manifest():
    result = retain_balance_result(close("nitrogen", NITROGEN))
    ledger = ledger_from_result(result, root_sha256="b" * 64)
    pin = ledger_digest(ledger)
    reordered = ledger.model_copy(update={"terms": dict(reversed(ledger.terms.items()))})
    assert reordered.receipt().verify(pin, digest=ledger_digest) == "agreed"
    renamed = {**ledger.terms, "substitute": ledger.terms["biomass"]}
    del renamed["biomass"]
    assert (
        ledger.model_copy(update={"terms": renamed}).receipt().verify(pin, digest=ledger_digest)
        == "mismatch"
    )
    assert (
        ledger_from_result(result, root_sha256="c" * 64).receipt().verify(pin, digest=ledger_digest)
        == "mismatch"
    )


def test_bad_claims_fail_even_with_the_correct_input_pin():
    result = retain_balance_result(close("nitrogen", NITROGEN))
    ledger = ledger_from_result(result, root_sha256="a" * 64)
    receipt = ledger.receipt()
    for fault in (
        {"nets": {"biomass": receipt.nets["biomass"]}},
        {"deficit": -receipt.deficit},
        {"formed": receipt.formed + Fraction(1, 10**12)},
    ):
        assert (
            receipt.model_copy(update=fault).verify(ledger_digest(ledger), digest=ledger_digest)
            == "mismatch"
        )
    for ratio in (None, 0.950000001):
        wrong = ledger.model_copy(update={"ratio": ratio})
        assert wrong.receipt().verify(ledger_digest(wrong), digest=ledger_digest) == "mismatch"


def test_partial_coverage_cannot_certify_a_publication_decision():
    result = retain_balance_result(close("carbon", ANAEROBIC))
    with pytest.raises(ValueError, match="complete elemental closure"):
        ledger_from_result(result, root_sha256="a" * 64)


def _live_ledger(terms, uptake=0.0):
    totals = element_closure_from_terms(terms, net_oxygen_uptake_mol=uptake)
    assert isinstance(totals, ClosureTotals)
    return ClosureLedger(
        root_sha256="a" * 64,
        run_id=UUID(int=1),
        implementation_digest="b" * 64,
        evaluator_version=1,
        element="electrons" if uptake else "nitrogen",
        start_hours=0,
        end_hours=10,
        terms={k: ClosureTerms.model_validate(r, from_attributes=True) for k, r in terms.items()},
        oxygen_mol=totals.oxygen_mol,
        in_mol=totals.in_mol,
        out_mol=totals.out_mol,
        accumulated_mol=totals.accumulated_mol,
        unaccounted_mol=totals.unaccounted_mol,
        ratio=totals.closure,
    )


@pytest.mark.reference
@pytest.mark.parametrize(
    ("consumed", "unchanged", "reported", "outcome"),
    [
        (0.01, 0.19, None, "boundary_rounding_ambiguous"),
        (0.13, 2.47, 0.0, "boundary_rounding_ambiguous"),
        (1.0, 19.0, 0.0, "agreed"),
    ],
)
def test_only_the_live_decision_can_pass_at_five_percent(consumed, unchanged, reported, outcome):
    ledger = _live_ledger(
        {
            "feed": ElementTerms(consumed, 0, 0, 0, 0),
            "buffer": ElementTerms(unchanged, unchanged, 0, 0, 0),
        }
    )
    assert ledger.ratio == reported
    assert ledger.receipt().verify(ledger_digest(ledger), digest=ledger_digest) == outcome
    flipped = ledger.model_copy(update={"ratio": 0.0 if reported is None else None})
    assert flipped.receipt().verify(ledger_digest(flipped), digest=ledger_digest) == "mismatch"


@pytest.mark.reference
@pytest.mark.parametrize("scale", [1, 10, 100, 1000, 10_000, 100_000, 1_000_000, 10_000_000])
def test_live_ledgers_and_one_ulp_deficit_edits(scale):
    rng = Random(scale)
    for _ in range(800):
        terms = {
            name: ElementTerms(*(scale * rng.random() for _ in range(5)))
            for name in ("feed", "cells", "product")
        }
        ledger = _live_ledger(terms, rng.uniform(-0.25, 0.25) * scale)
        receipt = ClosureReceipt.model_validate_json(ledger.receipt().model_dump_json())
        assert receipt.verify(ledger_digest(ledger), digest=ledger_digest) == "agreed"
        edited = ledger.model_copy(
            update={"unaccounted_mol": nextafter(ledger.unaccounted_mol, inf)}
        )
        assert edited.receipt().verify(ledger_digest(edited), digest=ledger_digest) == "mismatch"
