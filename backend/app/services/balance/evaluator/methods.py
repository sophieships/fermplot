"""Versions and reducers for scientific balance methods."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial

from app.schemas.balance_specs import (
    BalanceParameters,
    BalanceRole,
)
from app.schemas.scientific_specs import BalanceMethod
from app.services.balance.evaluator.amounts import _growth, _net_formation, _yield
from app.services.balance.evaluator.results import (
    BalanceReduction,
    IntervalCovers,
    IntervalWithheld,
)
from app.services.balance.evaluator.specific_rates import reduce_specific_rate
from app.services.balance.kernel import (
    ReactorRecord,
    Refusal,
)
from app.services.scientific_methods import version_digest


@dataclass(frozen=True, slots=True)
class BalanceMethodDefinition:
    """A balance method's version, its reduction and what its uncertainty covers.

    ``logged_role`` is the input whose observations that are not positive are left out of
    a log and counted as ``nonpositive``.
    """

    version: int
    reduce: (
        Callable[[ReactorRecord, float, float, BalanceParameters], BalanceReduction | Refusal]
        | None
    ) = None
    logged_role: BalanceRole | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None


BALANCE_METHODS: Mapping[BalanceMethod, BalanceMethodDefinition] = {
    "net_formation:v1": BalanceMethodDefinition(
        1, _net_formation, interval_withheld="not_propagated_through_balance"
    ),
    "yield:v1": BalanceMethodDefinition(
        1, _yield, interval_withheld="not_propagated_through_balance"
    ),
    "growth_rate_on_amounts:v1": BalanceMethodDefinition(
        1, _growth, logged_role="concentration", interval_covers="scatter_about_fit"
    ),
    "specific_rate:v1": BalanceMethodDefinition(
        1,
        partial(reduce_specific_rate, fitted=True),
        interval_withheld="not_propagated_through_balance",
    ),
    "mean_specific_rate:v1": BalanceMethodDefinition(
        1,
        partial(reduce_specific_rate, fitted=False),
        interval_withheld="not_propagated_through_balance",
    ),
    "closure:v1": BalanceMethodDefinition(2, interval_withheld="not_propagated_through_balance"),
    "mass_closure:v1": BalanceMethodDefinition(
        3, interval_withheld="not_propagated_through_balance"
    ),
}


def method_implementation_digest(method: BalanceMethod) -> str:
    """Return the implementation identity of one balance method's version."""
    return version_digest(method, BALANCE_METHODS[method].version)
