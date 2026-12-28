"""Replay primary closure receipts against the production five-stream kernel."""

from fractions import Fraction
from math import inf, nextafter
from uuid import UUID

from checker import check_records

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.portable.fermplot.closure_receipt import (
    ClosureLedger,
    ClosureReceipt,
    ClosureTerms,
)
from app.services.balance.closure_receipt import ledger_digest
from app.services.balance.kernel import (
    ClosureTotals,
    ElementTerms,
    element_closure_from_terms,
)


def record(receipt: ClosureReceipt, ambiguous: bool) -> str:
    ledger = receipt.ledger
    words = [int(ledger.element == "electrons")]

    def emit(value: float | Fraction) -> None:
        words.extend(value.as_integer_ratio())

    emit(receipt.uptake)
    emit(ledger.oxygen_mol)
    words.append(len(ledger.terms))
    for name, row in sorted(ledger.terms.items()):
        for value in (
            row.start_mol,
            row.end_mol,
            row.delivered_mol,
            row.withdrawn_mol,
            row.removed_mol,
        ):
            emit(value)
        emit(receipt.nets[name])
    for amount in (
        receipt.formed,
        receipt.consumed,
        receipt.deficit,
        ledger.unaccounted_mol,
    ):
        emit(amount)
    words.append(int(ledger.ratio is not None))
    if ledger.ratio is not None:
        emit(ledger.ratio)
    words.append(int(ambiguous))
    return " ".join(map(str, words))


def cases():
    for biomass in (1.75, 2.0, 2.25):
        yield (
            f"carbon/{biomass}",
            "carbon",
            {
                "glucose": ElementTerms(6, 0, 0, 0, 0),
                "biomass": ElementTerms(0, biomass, 0, 0, 0),
                "carbon_dioxide": ElementTerms(0, 0, 0, 0, 4),
            },
            0.0,
        )
        yield (
            f"electrons/{biomass}",
            "electrons",
            {
                "glucose": ElementTerms(24, 0, 0, 0, 0),
                "biomass": ElementTerms(0, 4.2 * biomass, 0, 0, 0),
            },
            3.9,
        )
    for end in (94.99, 95, 95.01, 100):
        yield (
            f"threshold/{end}",
            "nitrogen",
            {
                "feed": ElementTerms(90, end, 10, 0, 0),
                "product": ElementTerms(0, 1, 0, 1, 0),
            },
            0.0,
        )
    for used, unchanged in ((0.01, 0.19), (0.13, 2.47)):
        yield (
            f"boundary/{used}",
            "nitrogen",
            {
                "feed": ElementTerms(used, 0, 0, 0, 0),
                "buffer": ElementTerms(unchanged, unchanged, 0, 0, 0),
            },
            0.0,
        )
    yield (
        "cancellation",
        "carbon",
        {
            "feed": ElementTerms(10_000_000, 0, 0.3, 0, 0),
            "product": ElementTerms(0, 10_000_000, 0, 0, 0),
        },
        0.0,
    )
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
            terms={
                key: ClosureTerms.model_validate(row, from_attributes=True)
                for key, row in terms.items()
            },
            in_mol=totals.in_mol,
            out_mol=totals.out_mol,
            accumulated_mol=totals.accumulated_mol,
            oxygen_mol=totals.oxygen_mol,
            unaccounted_mol=totals.unaccounted_mol,
            ratio=totals.closure,
        )
        receipt = ClosureReceipt.model_validate_json(ledger.receipt().model_dump_json())
        ambiguous = name.startswith("boundary/")
        expected = "boundary_rounding_ambiguous" if ambiguous else "agreed"
        pin = ledger_digest(ledger)
        if (
            receipt.verify(pin, digest=ledger_digest) != expected
            or receipt.uptake != uptake
        ):
            raise AssertionError(name)
        good[name] = record(receipt, ambiguous)
        bad[f"{name}/classification"] = record(receipt, not ambiguous)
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
            if damaged.verify(pin, digest=ledger_digest) != "mismatch":
                raise AssertionError((name, fault))
            bad[f"{name}/{fault}"] = record(damaged, ambiguous)
        for fault, update in {
            "omitted": {"terms": {k: v for k, v in ledger.terms.items() if k != first}},
            "decision": {"ratio": 0.0 if ledger.ratio is None else None},
            "reported": {"unaccounted_mol": ledger.unaccounted_mol + 1},
            "one-ulp": {"unaccounted_mol": nextafter(ledger.unaccounted_mol, inf)},
            "ratio": {"ratio": nextafter(ledger.ratio or 0.0, inf)},
        }.items():
            other = ledger.model_copy(update=update)
            damaged = receipt.model_copy(update={"ledger": other})
            if damaged.verify(ledger_digest(other), digest=ledger_digest) != "mismatch":
                raise AssertionError((name, fault))
            bad[f"{name}/{fault}"] = record(damaged, ambiguous)
        bad[f"{name}/extra"] = good[name] + " 0"
        bad[f"{name}/truncated"] = good[name].rsplit(" ", 1)[0]
    check_records("closure", good, bad)
    print(f"Closure receipts: {len(good)} accepted, {len(bad)} rejected")


if __name__ == "__main__":
    replay()
