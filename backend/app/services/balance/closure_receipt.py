"""Bind complete retained elemental closures to portable arithmetic receipts."""

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.portable.fermplot.closure_receipt import ClosureLedger, ClosureTerms
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.balance.kernel import RefusalReason


def ledger_from_result(result: RetainedBalanceResult, *, root_sha256: str) -> ClosureLedger:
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
    return ClosureLedger(
        root_sha256=root_sha256,
        run_id=result.run_id,
        implementation_digest=result.implementation_digest,
        evaluator_version=result.evaluator_version,
        element=ledger["element"],
        start_hours=ledger["start_hours"],
        end_hours=ledger["end_hours"],
        terms={name: ClosureTerms.model_validate(row) for name, row in ledger["terms"].items()},
        oxygen_mol=totals["oxygen_mol"],
        in_mol=totals["in_mol"],
        out_mol=totals["out_mol"],
        accumulated_mol=totals["accumulated_mol"],
        unaccounted_mol=totals["unaccounted_mol"],
        ratio=ratio,
    )


def ledger_digest(ledger: ClosureLedger) -> str:
    return canonical_digest(
        {"profile": ARTIFACT_V1.name, "method": "closure:v1", "ledger": ledger.model_dump()},
        ARTIFACT_V1,
    )
