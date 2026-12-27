"""Optional arithmetic receipts for complete retained elemental closures."""

from fractions import Fraction
from math import floor
from typing import Literal
from uuid import UUID

from pydantic import FiniteFloat

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.schemas.balance_result_evidence import ClosureTerms
from app.schemas.common import ClosedStrict, Digest
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.balance.kernel import RefusalReason


def _rounded(value: Fraction) -> int:
    return floor(value * 1_000_000_000 + Fraction(1, 2))


class ClosureLedger(ClosedStrict):
    """The admitted primary ledger and report bound to a retained input manifest."""

    root_sha256: Digest
    run_id: UUID
    implementation_digest: Digest
    evaluator_version: int
    element: Literal["carbon", "nitrogen", "electrons"]
    start_hours: FiniteFloat
    end_hours: FiniteFloat
    terms: dict[str, ClosureTerms]
    oxygen_mol: FiniteFloat
    in_mol: FiniteFloat
    out_mol: FiniteFloat
    accumulated_mol: FiniteFloat
    unaccounted_mol: FiniteFloat
    ratio: FiniteFloat | None

    @classmethod
    def from_result(cls, result: RetainedBalanceResult, *, root_sha256: str) -> "ClosureLedger":
        """Project a complete ledger whose published value or withholding matches its totals."""
        ledger = result.closure
        if (
            result.method != "closure:v1"
            or ledger is None
            or result.coverage != "complete"
            or ledger["coverage"] != "complete"
            or ledger["missing_terms"]
        ):
            raise ValueError("A receipt requires a complete elemental closure")
        totals = ledger["totals"]
        ratio = totals["closure"]
        reason = RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE if ratio is None else None
        if (
            result.outcome != ("missing" if ratio is None else "value")
            or result.value != ratio
            or result.reason != reason
            or totals["closure_withheld"] != reason
        ):
            raise ValueError("Retained outcome disagrees with the closure ledger")
        return cls(
            root_sha256=root_sha256,
            run_id=result.run_id,
            implementation_digest=result.implementation_digest,
            evaluator_version=result.evaluator_version,
            element=ledger["element"],
            start_hours=ledger["start_hours"],
            end_hours=ledger["end_hours"],
            terms=ledger["terms"],
            oxygen_mol=totals["oxygen_mol"],
            in_mol=totals["in_mol"],
            out_mol=totals["out_mol"],
            accumulated_mol=totals["accumulated_mol"],
            unaccounted_mol=totals["unaccounted_mol"],
            ratio=ratio,
        )

    def digest(self) -> str:
        return canonical_digest(
            {"profile": ARTIFACT_V1.name, "method": "closure:v1", "ledger": self.model_dump()},
            ARTIFACT_V1,
        )

    def receipt(self) -> "ClosureReceipt":
        """Compute exact witnesses from the stored binary64 molar terms."""
        nets = {
            name: Fraction(row["end_mol"])
            + Fraction(row["withdrawn_mol"])
            + Fraction(row["removed_mol"])
            - Fraction(row["start_mol"])
            - Fraction(row["delivered_mol"])
            for name, row in sorted(self.terms.items())
        }
        # The retained oxygen term already counts four electron equivalents per O₂.
        uptake = Fraction(self.oxygen_mol) / 4 if self.element == "electrons" else Fraction()
        amounts = [4 * uptake, *nets.values()]
        formed = sum((x for x in amounts if x > 0), Fraction())
        consumed = sum((-x for x in amounts if x < 0), Fraction())
        return ClosureReceipt(
            ledger=self,
            uptake=uptake,
            nets=nets,
            formed=formed,
            consumed=consumed,
            deficit=consumed - formed,
        )


class ClosureReceipt(ClosedStrict):
    """Self-contained evidence for the primary closure, including withheld ratios."""

    ledger: ClosureLedger
    uptake: Fraction
    nets: dict[str, Fraction]
    formed: Fraction
    consumed: Fraction
    deficit: Fraction

    def verify(self, expected_digest: str) -> bool:
        """Check against a pin obtained independently from the retained result and manifest."""
        ledger = self.ledger
        if ledger.digest() != expected_digest or self != ledger.receipt():
            return False
        rows = ledger.terms.values()
        incoming = sum(
            (Fraction(r["start_mol"]) + Fraction(r["delivered_mol"]) for r in rows), Fraction()
        )
        outgoing = sum(
            (Fraction(r["withdrawn_mol"]) + Fraction(r["removed_mol"]) for r in rows),
            4 * self.uptake,
        )
        accumulated = sum((Fraction(r["end_mol"]) for r in rows), Fraction())
        if (
            incoming <= 0
            or self.uptake * 4 != ledger.oxygen_mol
            or float(incoming) != ledger.in_mol
            or float(outgoing) != ledger.out_mol
            or float(accumulated) != ledger.accumulated_mol
            or self.deficit != incoming - outgoing - accumulated
            or _rounded(self.deficit) != _rounded(Fraction(ledger.unaccounted_mol))
        ):
            return False
        if self.consumed <= 0 or 20 * self.consumed < incoming:
            return ledger.ratio is None
        return ledger.ratio is not None and _rounded(self.formed / self.consumed) == _rounded(
            Fraction(ledger.ratio)
        )
