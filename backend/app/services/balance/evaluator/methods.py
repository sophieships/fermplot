"""Versions and reducers for scientific balance methods."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial

from app.schemas.balance_specs import BalanceRole, ScientificSpecV2, SpecificRateCalculation
from app.schemas.scientific_specs import BalanceMethod
from app.services.balance.evaluator.amounts import (
    _growth,
    _net_formation,
    _yield,
    evaluate_amount,
)
from app.services.balance.evaluator.closure import evaluate_element_closure
from app.services.balance.evaluator.evaluation import BalanceMethodDefinition
from app.services.balance.evaluator.mass import evaluate_mass
from app.services.balance.evaluator.specific_rates import (
    reduce_specific_rate,
    reduce_viable_cell_integrals,
)
from app.services.balance.kernel import OpeningContext
from app.services.scientific_methods import version_digest


def _formation_censored_role(
    _spec: ScientificSpecV2, opening: OpeningContext, role_species: Mapping[str, str | None]
) -> BalanceRole | None:
    return "concentration" if role_species.get("concentration") in opening.substrates else None


def _yield_censored_role(
    _spec: ScientificSpecV2, _opening: OpeningContext, _role_species: Mapping[str, str | None]
) -> BalanceRole:
    return "consumed_concentration"


def _specific_rate_censored_role(
    spec: ScientificSpecV2, _opening: OpeningContext, _role_species: Mapping[str, str | None]
) -> BalanceRole | None:
    calculation = spec.calculation
    assert isinstance(calculation, SpecificRateCalculation)
    return "species" if calculation.parameters.direction == "consumption" else None


BALANCE_METHODS: Mapping[BalanceMethod, BalanceMethodDefinition] = {
    "net_formation:v1": BalanceMethodDefinition(
        2,
        evaluate_amount,
        _net_formation,
        opening_role="concentration",
        species_keyed=True,
        opens_at_inoculation=True,
        censored_role=_formation_censored_role,
        interval_withheld="not_propagated_through_balance",
    ),
    "volumetric_productivity:v1": BalanceMethodDefinition(
        2,
        evaluate_amount,
        opening_role="concentration",
        species_keyed=True,
        opens_at_inoculation=True,
        interval_withheld="not_propagated_through_balance",
    ),
    "yield:v1": BalanceMethodDefinition(
        2,
        evaluate_amount,
        _yield,
        censored_role=_yield_censored_role,
        interval_withheld="not_propagated_through_balance",
    ),
    "growth_rate_on_amounts:v1": BalanceMethodDefinition(
        3,
        evaluate_amount,
        _growth,
        logged_role="concentration",
        interval_covers="scatter_about_fit",
    ),
    "specific_rate:v1": BalanceMethodDefinition(
        4,
        evaluate_amount,
        partial(reduce_specific_rate, fitted=True),
        opening_role="species",
        censored_role=_specific_rate_censored_role,
        interval_withheld="not_propagated_through_balance",
    ),
    "mean_specific_rate:v1": BalanceMethodDefinition(
        4,
        evaluate_amount,
        partial(reduce_specific_rate, fitted=False),
        opening_role="species",
        censored_role=_specific_rate_censored_role,
        interval_withheld="not_propagated_through_balance",
    ),
    "viable_cell_integrals:v1": BalanceMethodDefinition(
        2, evaluate_amount, reduce_viable_cell_integrals
    ),
    "closure:v1": BalanceMethodDefinition(
        3, evaluate_element_closure, interval_withheld="not_propagated_through_balance"
    ),
    "mass_closure:v1": BalanceMethodDefinition(
        4, evaluate_mass, interval_withheld="not_propagated_through_balance"
    ),
}


def method_implementation_digest(method: BalanceMethod) -> str:
    """Return the implementation identity of one balance method's version."""
    return version_digest(method, BALANCE_METHODS[method].version)
