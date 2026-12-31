"""Check gas-flow channel bindings, canonical units, and catalog edits."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal
from uuid import UUID

from app.core.gas_references import (
    ADMITTED_MOLAR_FLOW_SYMBOLS,
    GAS_CHECK_VERSION,
    GAS_REFERENCES,
    MOLAR_FLOW_ROOT,
    excluded_quantity_kinds,
    is_gas_volume_rate,
    parse_gas_volume_spelling,
    spelling_admits,
)
from app.core.layout_profile import trailing_unit
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.core.record_producers import unit_may_be_cut
from app.models.domain import MeasurementType, MetricMapping, Unit, UnitResolutionState
from app.services.unit_resolution import (
    UnitResolution,
    UnitResolver,
    _gas_registry_ids,
    _matches_gas_registry,
)

UnitOrigin = Literal["header", "mapping", "profile", "metric_default"]
GasFlowStamp = dict[str, int | str | None]


@dataclass(frozen=True)
class ProposedBinding:
    """The metric, source label, and source or reviewer unit for a channel."""

    metric: MeasurementType | None
    label: str
    stated_symbol: str | None
    chosen_unit: Unit | None
    chosen_by: Literal["mapping", "profile"] | None


class GasProblem(StrEnum):
    """Reasons a proposed metric or unit cannot bind to a channel."""

    SETPOINT_NEEDS_SETPOINT_METRIC = "setpoint_needs_setpoint_metric"
    CHOSEN_UNIT_CONTRADICTS_HEADER = "gas_unit_contradicts_header"
    CHOSEN_UNIT_NOT_MOLAR_FLOW = "gas_unit_not_molar_flow"


@dataclass(frozen=True)
class CheckedBinding:
    """The allowed binding, available gas units, and evidence of a gas-flow check."""

    metric_bound: bool
    unit_id: UUID | None
    unit_state: UnitResolutionState
    unit_origin: UnitOrigin | None
    problem: GasProblem | None
    admissible_unit_ids: tuple[UUID, ...]
    stamp: GasFlowStamp | None
    conflicting_symbol: str | None = None


def canonical_unit_problem(quantity_kind: str | None, unit: Unit | None) -> str | None:
    """Refuse a gas-flow metric unless its canonical unit is the valid molar-flow root."""
    if quantity_kind in GAS_FLOW_KINDS and (
        unit is None or unit.symbol != MOLAR_FLOW_ROOT or not _matches_gas_registry(unit)
    ):
        return "metric_gas_flow_unit_not_molar"
    return None


def validate_gas_catalog(units: Mapping[UUID, Unit]) -> list[str]:
    """List unregistered molar-flow descendants and malformed registered gas units."""
    gas_units = (units[unit_id] for unit_id in _gas_registry_ids(units.values()))
    return sorted(unit.symbol for unit in gas_units if not _matches_gas_registry(unit))


def _admissible_gas_units(stated: UnitResolution, units: UnitResolver) -> tuple[UUID, ...]:
    raw = stated.supplied_symbol
    spelling = (
        parse_gas_volume_spelling(raw) if raw is not None and not unit_may_be_cut(raw) else None
    )
    symbols = [MOLAR_FLOW_ROOT]
    symbols.extend(
        reference.symbol
        for reference in GAS_REFERENCES
        if stated.state is UnitResolutionState.ABSENT
        or (stated.unit is not None and stated.unit.symbol == reference.symbol)
        or (spelling is not None and spelling_admits(spelling, reference))
    )
    return tuple(
        unit.id
        for symbol in symbols
        if (unit := units.resolve(symbol).unit) is not None and unit.symbol == symbol
    )


def _check_source_statements(
    unit_cell: UnitResolution,
    value_header: str | None,
    candidate: Unit | None,
    units: UnitResolver,
    *,
    gas_flow: bool,
    profile_choice: bool,
) -> tuple[tuple[UUID, ...], str | None]:
    reference = (
        candidate
        if candidate is not None
        and candidate.symbol != MOLAR_FLOW_ROOT
        and candidate.symbol in ADMITTED_MOLAR_FLOW_SYMBOLS
        else None
    )
    header = None
    symbol = trailing_unit(value_header) if value_header is not None else None
    if symbol is not None and symbol != unit_cell.supplied_symbol:
        stated = units.resolve_stated(symbol)
        if is_gas_volume_rate(symbol) or (
            stated.unit is not None and stated.unit.symbol in ADMITTED_MOLAR_FLOW_SYMBOLS
        ):
            header = stated

    admissible: tuple[UUID, ...] | None = None
    conflict = None
    for stated in (unit_cell, header):
        if stated is None:
            continue
        if gas_flow or reference is not None:
            choices = _admissible_gas_units(stated, units)
            admissible = (
                choices
                if admissible is None
                else tuple(item for item in admissible if item in choices)
            )
            if reference is not None and reference.id not in choices:
                conflict = conflict or stated.supplied_symbol
        if (
            reference is None
            and profile_choice
            and candidate is not None
            and stated.state is not UnitResolutionState.ABSENT
            and (stated.unit is None or stated.unit.id != candidate.id)
        ):
            conflict = conflict or stated.supplied_symbol
    return admissible or (), conflict


def check_channel_binding(
    proposed: ProposedBinding, units: UnitResolver, *, source_header: str | None = None
) -> CheckedBinding:
    """Resolve a channel's unit and check its compatibility with the gas-flow role."""
    metric = proposed.metric
    kind = metric.quantity_kind if metric is not None else None
    if kind in excluded_quantity_kinds(proposed.label, source_header):
        return CheckedBinding(
            False,
            None,
            UnitResolutionState.EXPLICIT_UNRESOLVED,
            None,
            GasProblem.SETPOINT_NEEDS_SETPOINT_METRIC,
            (),
            None,
        )

    gas_flow = kind in GAS_FLOW_KINDS
    stated = units.resolve_stated(
        "pH"
        if metric is not None and metric.code == "ph" and proposed.stated_symbol == "-"
        else proposed.stated_symbol
    )
    chosen = proposed.chosen_unit
    admissible, conflicting_symbol = _check_source_statements(
        stated,
        source_header,
        chosen if chosen is not None else stated.unit,
        units,
        gas_flow=gas_flow,
        profile_choice=chosen is not None and proposed.chosen_by == "profile",
    )
    problem = None
    unit_id = None
    origin: UnitOrigin | None = None
    if chosen is not None:
        if proposed.chosen_by is None:
            raise ValueError("A chosen unit requires a mapping or profile origin")
        state = UnitResolutionState.EXPLICIT_UNRESOLVED
        if units.binding_by_id(chosen.id) is None or (
            gas_flow and chosen.symbol not in ADMITTED_MOLAR_FLOW_SYMBOLS
        ):
            problem = GasProblem.CHOSEN_UNIT_NOT_MOLAR_FLOW
        elif conflicting_symbol is not None:
            problem = GasProblem.CHOSEN_UNIT_CONTRADICTS_HEADER
        else:
            unit_id = chosen.id
            state = UnitResolutionState.RESOLVED
            origin = proposed.chosen_by
    elif stated.unit is not None:
        state = UnitResolutionState.EXPLICIT_UNRESOLVED
        if conflicting_symbol is None and (
            not gas_flow or stated.unit.symbol in ADMITTED_MOLAR_FLOW_SYMBOLS
        ):
            unit_id = stated.unit.id
            state = UnitResolutionState.RESOLVED
            origin = "header"
    elif gas_flow and stated.state is UnitResolutionState.ABSENT:
        state = UnitResolutionState.EXPLICIT_UNRESOLVED
    else:
        state = stated.state
        if state is UnitResolutionState.ABSENT and metric is not None and metric.default_unit_id:
            unit_id = metric.default_unit_id
            state = UnitResolutionState.ABSENT_DEFAULT
            origin = "metric_default"

    stamp = (
        {"version": GAS_CHECK_VERSION, "role": kind, "unit_origin": origin}
        if gas_flow and problem is None
        else None
    )
    return CheckedBinding(
        metric is not None,
        unit_id,
        state,
        origin,
        problem,
        admissible if gas_flow else (),
        stamp,
        conflicting_symbol=(
            conflicting_symbol
            if problem is None or problem is GasProblem.CHOSEN_UNIT_CONTRADICTS_HEADER
            else None
        ),
    )


def check_mapping_binding(
    mapping: MetricMapping,
    metric: MeasurementType | None,
    units: UnitResolver,
    *,
    label: str | None = None,
    source_header: str | None = None,
    chosen_unit: Unit | None = None,
    clear_unit: bool = False,
) -> CheckedBinding:
    """Check a mapping with its stored choice or the operator's replacement."""
    chosen_by: Literal["mapping", "profile"] | None = None
    origin = mapping.unit_origin
    if chosen_unit is not None:
        chosen_by = "mapping"
    elif not clear_unit and (origin == "mapping" or origin == "profile"):
        chosen_unit = units.by_id(mapping.unit_id)
        chosen_by = origin
    binding = check_channel_binding(
        ProposedBinding(
            metric,
            mapping.column_name if label is None else label,
            None if clear_unit else mapping.unit_symbol_raw,
            chosen_unit,
            chosen_by,
        ),
        units,
        source_header=source_header,
    )
    if binding.unit_state is UnitResolutionState.ABSENT_DEFAULT and (
        clear_unit or mapping.unit_resolution == UnitResolutionState.ABSENT
    ):
        # Normalization applies the current default for a mapping saved without a unit.
        return replace(
            binding, unit_id=None, unit_state=UnitResolutionState.ABSENT, unit_origin=None
        )
    return binding


def check_reported_channel_binding(
    mapping: MetricMapping, metric: MeasurementType, units: UnitResolver, *, label: str
) -> CheckedBinding | None:
    """Check a recorded gas choice or resolve the channel's reported unit for evidence."""
    origin = mapping.unit_origin if metric.quantity_kind in GAS_FLOW_KINDS else None
    chosen_by = origin if origin == "mapping" or origin == "profile" else None
    chosen = None
    if chosen_by is not None:
        chosen = units.binding_by_id(mapping.unit_id)
        if chosen is None:
            return None
    return check_channel_binding(
        ProposedBinding(metric, label, mapping.unit_symbol_raw, chosen, chosen_by),
        units,
    )
