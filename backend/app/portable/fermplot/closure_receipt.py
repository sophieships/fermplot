"""Arithmetic re-checks for complete primary elemental closure ledgers."""

from collections.abc import Callable
from fractions import Fraction
from math import fsum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Outcome = Literal["agreed", "boundary_rounding_ambiguous", "mismatch"]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ClosureTerms(_Closed):
    start_mol: FiniteFloat
    end_mol: FiniteFloat
    delivered_mol: FiniteFloat
    withdrawn_mol: FiniteFloat
    removed_mol: FiniteFloat


class ClosureLedger(_Closed):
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

    def receipt(self) -> "ClosureReceipt":
        """Compute exact witnesses from the stored binary64 molar terms."""
        nets = {
            name: Fraction(row.end_mol)
            + Fraction(row.withdrawn_mol)
            + Fraction(row.removed_mol)
            - Fraction(row.start_mol)
            - Fraction(row.delivered_mol)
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


class ClosureReceipt(_Closed):
    """Self-contained evidence for the primary closure, including withheld ratios."""

    ledger: ClosureLedger
    uptake: Fraction
    nets: dict[str, Fraction]
    formed: Fraction
    consumed: Fraction
    deficit: Fraction

    def verify(self, expected_digest: str, *, digest: Callable[[ClosureLedger], str]) -> Outcome:
        """Check an independently pinned report against exact and binary64 arithmetic."""
        ledger = self.ledger
        if digest(ledger) != expected_digest or self != ledger.receipt():
            return "mismatch"
        rows = ledger.terms.values()
        incoming = sum(
            (Fraction(r.start_mol) + Fraction(r.delivered_mol) for r in rows), Fraction()
        )
        outgoing = sum(
            (Fraction(r.withdrawn_mol) + Fraction(r.removed_mol) for r in rows),
            4 * self.uptake,
        )
        accumulated = sum((Fraction(r.end_mol) for r in rows), Fraction())
        if (
            incoming <= 0
            or self.uptake * 4 != ledger.oxygen_mol
            or float(incoming) != ledger.in_mol
            or float(outgoing) != ledger.out_mol
            or float(accumulated) != ledger.accumulated_mol
            or self.deficit != incoming - outgoing - accumulated
        ):
            return "mismatch"

        # Cancellation can make the deficit much smaller than either rounded operand.
        error = abs(Fraction(ledger.unaccounted_mol) - self.deficit)
        if error * 2**50 > self.formed + self.consumed:
            return "mismatch"

        # The evaluator rounds each net before summing and uses binary64 0.05.
        nets = [ledger.oxygen_mol, *map(float, self.nets.values())]
        formed = fsum(x for x in nets if x > 0)
        consumed = fsum(-x for x in nets if x < 0)
        publishes = consumed > 0 and consumed >= 0.05 * ledger.in_mol
        if ledger.unaccounted_mol != consumed - formed or ledger.ratio != (
            formed / consumed if publishes else None
        ):
            return "mismatch"
        if publishes != (20 * self.consumed >= incoming):
            return "boundary_rounding_ambiguous"
        return "agreed"
