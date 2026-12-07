"""Options for authoring a stored balance response."""

from typing import Literal, get_args

from pydantic import Field

from app.core.quantity_kinds import QuantityKind
from app.schemas.balance_roles import (
    ENTRY_QUANTITY_KINDS,
    ROLE_QUANTITY_KINDS,
    SOLUTION_QUANTITY_KIND,
)
from app.schemas.balance_specs import (
    OPTICAL_DENSITY_ROLES,
    OPTIONAL_ROLES,
    REQUIRED_ROLES,
    SPECIES_ROLES,
    BalanceRole,
    EntryRole,
    mass_closure_roles,
)
from app.schemas.common import ClosedStrict
from app.schemas.experiment_responses import run_supplies
from app.schemas.gas_specs import EXCHANGE_SPECIES
from app.schemas.retained_balance_results import BalanceBasis, BalanceUnit, balance_output_identity
from app.schemas.run_volumes import VolumeSourceName
from app.schemas.scientific_specs import (
    AmountMethodName,
    BalanceMethod,
    ClosureMethodName,
    MassClosureMethodName,
    SpecificRateMethodName,
)

BalanceMethodFamily = Literal["amount", "specific_rate", "closure", "mass_closure"]
_FAMILIES: dict[BalanceMethod, BalanceMethodFamily] = {
    method: family
    for family, names in (
        ("amount", AmountMethodName),
        ("specific_rate", SpecificRateMethodName),
        ("closure", ClosureMethodName),
        ("mass_closure", MassClosureMethodName),
    )
    for method in get_args(names)
}


class BalanceRoleOption(ClosedStrict):
    """A top-level input and its metric constraints."""

    role: BalanceRole
    quantity_kind: QuantityKind
    required: bool
    same_species_as: BalanceRole | None
    species: str | None
    stands_in_for: BalanceRole | None


class MassClosureVolumeOption(ClosedStrict):
    """A source's required roles and the density input used without a declaration."""

    volume_source: VolumeSourceName
    roles: list[BalanceRoleOption]
    density_role: BalanceRoleOption | None


class BalanceMethodOption(ClosedStrict):
    """The authorable inputs and fixed output identity of one balance method."""

    method: BalanceMethod
    unit: BalanceUnit
    basis: BalanceBasis | None
    family: BalanceMethodFamily
    roles: list[BalanceRoleOption]
    volume_sources: list[MassClosureVolumeOption] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class EntryRoleOption(ClosedStrict):
    """An input and its metric kind within an element closure's species entry."""

    role: EntryRole
    quantity_kind: QuantityKind


class BalanceMethodsRead(ClosedStrict):
    """Methods and metric constraints for balance response authoring."""

    methods: list[BalanceMethodOption]
    entry_roles: list[EntryRoleOption]
    solution_quantity_kind: QuantityKind


def _role_option(role: BalanceRole, required: frozenset[BalanceRole]) -> BalanceRoleOption:
    substitute = OPTICAL_DENSITY_ROLES.get(role)
    paired = next(
        (concentration for concentration in required if SPECIES_ROLES.get(concentration) == role),
        None,
    )
    return BalanceRoleOption(
        role=role,
        quantity_kind=ROLE_QUANTITY_KINDS[role],
        required=role in required,
        same_species_as=paired or substitute,
        species=next((species for gas, species in EXCHANGE_SPECIES.items() if role == gas), None),
        stands_in_for=substitute,
    )


def _volume_options(method: BalanceMethod) -> list[MassClosureVolumeOption]:
    options = []
    for source in get_args(VolumeSourceName):
        required = mass_closure_roles(source, density_declared=False)
        if any(run_supplies(role, method) for role in required):
            continue
        options.append(
            MassClosureVolumeOption(
                volume_source=source,
                roles=[_role_option(role, required) for role in sorted(required - {"density"})],
                density_role=_role_option("density", required) if "density" in required else None,
            )
        )
    return options


def balance_method_options() -> BalanceMethodsRead:
    """Build the authoring options from response validation and output rules."""
    methods = []
    for method, required in REQUIRED_ROLES.items():
        family = _FAMILIES[method]
        unit, basis = balance_output_identity(method)
        methods.append(
            BalanceMethodOption(
                method=method,
                unit=unit,
                basis=basis,
                family=family,
                roles=[
                    _role_option(role, required)
                    for role in sorted(required | OPTIONAL_ROLES[method])
                    if not run_supplies(role, method)
                ],
                volume_sources=_volume_options(method) if family == "mass_closure" else None,
            )
        )
    return BalanceMethodsRead(
        methods=methods,
        entry_roles=[
            EntryRoleOption(role=role, quantity_kind=kind)
            for role, kind in ENTRY_QUANTITY_KINDS.items()
        ],
        solution_quantity_kind=SOLUTION_QUANTITY_KIND,
    )
