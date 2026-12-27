"""Replay primary closure receipts against the production five-stream kernel."""

from dataclasses import asdict
from fractions import Fraction
from uuid import UUID

from checker import check_records

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.services.balance.closure_receipt import ClosureLedger, ClosureReceipt
from app.services.balance.kernel import ClosureTotals, ElementTerms, element_closure_from_terms


def record(receipt: ClosureReceipt) -> str:
    ledger = receipt.ledger
    words = [int(ledger.element == "electrons")]

    def emit(value: float | Fraction) -> None:
        words.extend(value.as_integer_ratio())

    emit(receipt.uptake)
    emit(ledger.oxygen_mol)
    words.append(len(ledger.terms))
    for name, row in sorted(ledger.terms.items()):
        for key in ("start_mol", "end_mol", "delivered_mol", "withdrawn_mol", "removed_mol"):
            emit(row[key])
        emit(receipt.nets[name])
    for amount in (receipt.formed, receipt.consumed, receipt.deficit, ledger.unaccounted_mol):
        emit(amount)
    words.append(int(ledger.ratio is not None))
    if ledger.ratio is not None:
        emit(ledger.ratio)
    return " ".join(map(str, words))


def cases():
    for biomass in (1.75, 2.0, 2.25):
        yield f"carbon/{biomass}", "carbon", {
            "glucose": ElementTerms(6, 0, 0, 0, 0),
            "biomass": ElementTerms(0, biomass, 0, 0, 0),
            "carbon_dioxide": ElementTerms(0, 0, 0, 0, 4),
        }, 0.0
        yield f"electrons/{biomass}", "electrons", {
            "glucose": ElementTerms(24, 0, 0, 0, 0),
            "biomass": ElementTerms(0, 4.2 * biomass, 0, 0, 0),
        }, 3.9
    for end in (94.99, 95, 95.01, 100):
        yield f"threshold/{end}", "nitrogen", {
            "feed": ElementTerms(90, end, 10, 0, 0),
            "product": ElementTerms(0, 1, 0, 1, 0),
        }, 0.0
    yield "oxygen-return", "electrons", {"cells": ElementTerms(2, 4, 0, 0, 0)}, -0.5


def replay() -> None:
    good, bad = {}, {}
    for name, element, terms, uptake in cases():
        totals = element_closure_from_terms(terms, net_oxygen_uptake_mol=uptake)
        if not isinstance(totals, ClosureTotals):
            raise AssertionError((name, totals))
        ledger = ClosureLedger(
            root_sha256=canonical_digest(name, ARTIFACT_V1),
            run_id=UUID(int=1),
            implementation_digest=canonical_digest("fixture", ARTIFACT_V1),
            evaluator_version=1,
            element=element,
            start_hours=0,
            end_hours=10,
            terms={key: asdict(row) for key, row in terms.items()},
            in_mol=totals.in_mol,
            out_mol=totals.out_mol,
            accumulated_mol=totals.accumulated_mol,
            oxygen_mol=totals.oxygen_mol,
            unaccounted_mol=totals.unaccounted_mol,
            ratio=totals.closure,
        )
        receipt = ClosureReceipt.model_validate_json(ledger.receipt().model_dump_json())
        if not receipt.verify(ledger.digest()) or receipt.uptake != uptake:
            raise AssertionError(name)
        good[name] = record(receipt)
        first = next(key for key, value in receipt.nets.items() if value)
        flipped = {**receipt.nets, first: -receipt.nets[first]}
        faults = {
            "sign": {"nets": flipped},
            "formed": {"formed": receipt.formed + 1},
            "consumed": {"consumed": receipt.consumed + 1},
            "deficit": {"deficit": receipt.deficit + 1},
        }
        if uptake:
            faults["oxygen"] = {"uptake": 2 * receipt.uptake}
        for fault, update in faults.items():
            damaged = receipt.model_copy(update=update)
            if damaged.verify(ledger.digest()):
                raise AssertionError((name, fault))
            bad[f"{name}/{fault}"] = record(damaged)
        for fault, update in {
            "omitted": {"terms": {k: v for k, v in ledger.terms.items() if k != first}},
            "decision": {"ratio": 0.0 if ledger.ratio is None else None},
            "reported": {"unaccounted_mol": ledger.unaccounted_mol + 1},
            "ratio": {"ratio": (ledger.ratio or 0.0) + 1.0},
        }.items():
            other = ledger.model_copy(update=update)
            damaged = receipt.model_copy(update={"ledger": other})
            if damaged.verify(other.digest()):
                raise AssertionError((name, fault))
            bad[f"{name}/{fault}"] = record(damaged)
        bad[f"{name}/extra"] = good[name] + " 0"
        bad[f"{name}/truncated"] = good[name].rsplit(" ", 1)[0]
    check_records("closure", good, bad)
    print(f"Closure receipts: {len(good)} accepted, {len(bad)} rejected")


if __name__ == "__main__":
    replay()
