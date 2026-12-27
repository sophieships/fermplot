"""Exact arithmetic and provenance of retained primary closures."""

from fractions import Fraction

import pytest

from app.services.balance.closure_receipt import ClosureLedger, ClosureReceipt
from app.services.balance.evaluator import retain_balance_result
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
        ledger = ClosureLedger.from_result(result, root_sha256="a" * 64)
        saved = ledger.receipt().model_dump_json()
        receipt = ClosureReceipt.model_validate_json(saved)
        assert receipt.verify(ledger.digest())
        assert float(receipt.deficit) == pytest.approx(expected, abs=1e-12)
        assert float(receipt.uptake) == pytest.approx(3.9 if element == "electrons" else 0)
        if element == "electrons":
            doubled = ledger.model_copy(update={"oxygen_mol": 2 * ledger.oxygen_mol})
            assert not doubled.receipt().verify(doubled.digest())


def test_retained_withholding_is_distinct_from_a_published_zero():
    run = {"ammonium": {"concentration": [(0, 10.0), (10, 9.9)]}}
    result = retain_balance_result(close("nitrogen", run))
    ledger = ClosureLedger.from_result(result, root_sha256="a" * 64)
    assert ledger.ratio is None
    assert ledger.receipt().verify(ledger.digest())
    wrong = result.model_copy(update={"outcome": "value", "value": 0.0, "reason": None})
    with pytest.raises(ValueError, match="outcome disagrees"):
        ClosureLedger.from_result(wrong, root_sha256="a" * 64)


def test_equal_totals_do_not_allow_substituting_named_species_or_the_manifest():
    result = retain_balance_result(close("nitrogen", NITROGEN))
    ledger = ClosureLedger.from_result(result, root_sha256="b" * 64)
    pin = ledger.digest()
    reordered = ledger.model_copy(update={"terms": dict(reversed(ledger.terms.items()))})
    assert reordered.receipt().verify(pin)
    renamed = {**ledger.terms, "substitute": ledger.terms["biomass"]}
    del renamed["biomass"]
    assert not ledger.model_copy(update={"terms": renamed}).receipt().verify(pin)
    assert not ClosureLedger.from_result(result, root_sha256="c" * 64).receipt().verify(pin)


def test_bad_claims_fail_even_with_the_correct_input_pin():
    result = retain_balance_result(close("nitrogen", NITROGEN))
    ledger = ClosureLedger.from_result(result, root_sha256="a" * 64)
    receipt = ledger.receipt()
    for fault in (
        {"nets": {"biomass": receipt.nets["biomass"]}},
        {"deficit": -receipt.deficit},
        {"formed": receipt.formed + Fraction(1, 10**12)},
    ):
        assert not receipt.model_copy(update=fault).verify(ledger.digest())
    for ratio in (None, 0.950000001):
        wrong = ledger.model_copy(update={"ratio": ratio})
        assert not wrong.receipt().verify(wrong.digest())


def test_partial_coverage_cannot_certify_a_publication_decision():
    result = retain_balance_result(close("carbon", ANAEROBIC))
    with pytest.raises(ValueError, match="complete elemental closure"):
        ClosureLedger.from_result(result, root_sha256="a" * 64)
