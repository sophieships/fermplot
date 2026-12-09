"""Implementation identities used for response execution and freshness."""

from typing import cast

from app.schemas.scientific_specs import BalanceMethod
from app.services import retained_execution, scientific_methods
from app.services.balance.evaluator import BALANCE_METHODS, method_implementation_digest
from app.services.balance.retained import balance_resolver_digest


def response_implementation_digests(method: str | None) -> tuple[str, str]:
    """Return evaluator and resolver digests for the response method."""
    if method in BALANCE_METHODS:
        return (
            method_implementation_digest(cast(BalanceMethod, method)),
            balance_resolver_digest(),
        )
    return (
        scientific_methods.IMPLEMENTATION_DIGEST,
        retained_execution.RESOLVER_IMPLEMENTATION_DIGEST,
    )
