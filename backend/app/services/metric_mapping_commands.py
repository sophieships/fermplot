"""Metric mapping edit and confirmation, staged for the scoped command runner."""

from uuid import UUID

from sqlalchemy.orm import Query, Session

from app.auth import workspace_not_found
from app.core.profiled_table import profiled_channel_header
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    DataSource,
    MeasurementType,
    MetricMapping,
    TargetType,
    Unit,
    UnitResolutionState,
)
from app.schemas.metric_mappings import MetricMappingUpdate
from app.services.audit import log_event
from app.services.audit_snapshots import mapping_snapshot
from app.services.command_receipts import CommandContext, CommandResult
from app.services.gas_flow_check import GasProblem, check_mapping_binding
from app.services.unit_resolution import UnitResolver, load_unit_resolver

UNRESOLVED_CONFIRMATION = "Unresolved mappings must be assigned a metric before confirmation"


def candidate_codes(mapping: MetricMapping) -> list[str]:
    """Return the candidate metric codes a mapping recorded, in order."""
    codes: list[str] = []
    for candidate in mapping.candidates_json or []:
        if isinstance(candidate, str) and candidate:
            codes.append(candidate)
        elif isinstance(candidate, dict) and candidate.get("code"):
            codes.append(str(candidate["code"]))
    return codes


def _scoped(db: Session, workspace_id: UUID, mapping_id: UUID) -> Query[MetricMapping]:
    return (
        db.query(MetricMapping)
        .join(DataSource, MetricMapping.data_source_id == DataSource.id)
        .filter(
            DataSource.workspace_id == workspace_id,
            DataSource.removed_at.is_(None),
            MetricMapping.id == mapping_id,
        )
    )


def visible_mapping(db: Session, workspace_id: UUID, mapping_id: UUID) -> MetricMapping:
    """Return the mapping whose source is inside the workspace, or the generic not-found refusal."""
    mapping = _scoped(db, workspace_id, mapping_id).first()
    if mapping is None:
        raise workspace_not_found()
    return mapping


def _locked_mapping(db: Session, context: CommandContext, mapping_id: UUID) -> MetricMapping:
    mapping = (
        _scoped(db, context.workspace_id, mapping_id).with_for_update(of=MetricMapping).first()
    )
    if mapping is None:
        raise workspace_not_found()
    return mapping


def _snapshot(db: Session, mapping: MetricMapping) -> dict[str, object]:
    return dict(
        mapping_snapshot(
            mapping,
            metric=db.get(MeasurementType, mapping.measurement_type_id),
            unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
        )
    )


def _stage_audit(
    db: Session,
    context: CommandContext,
    action: AuditAction,
    mapping: MetricMapping,
    before: dict[str, object],
    after: dict[str, object],
) -> None:
    log_event(
        db,
        ctx=context.audit,
        action=action,
        target_type=TargetType.METRIC_MAPPING,
        target_id=str(mapping.id),
        before=before,
        after=after,
        workspace_id=context.workspace_id,
        strict=True,
    )


def _adopt_operator_unit(mapping: MetricMapping, unit: Unit) -> bool:
    """Record an operator's chosen unit on a mapping, and say whether anything changed.

    The state is rewritten even when the unit is the one already assumed, so confirming
    an `absent_default` guess stops the rows claiming a metric-default assumption.
    """
    resolved = UnitResolutionState.RESOLVED.value
    if (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin) == (
        unit.id,
        resolved,
        "mapping",
    ):
        return False
    mapping.unit_id = unit.id
    mapping.unit_resolution = resolved
    mapping.unit_origin = "mapping"
    return True


def _active_metric(db: Session, code: str) -> MeasurementType:
    metric = (
        db.query(MeasurementType)
        .filter(MeasurementType.code == code, MeasurementType.is_active.is_(True))
        .first()
    )
    if metric is None:
        raise Refusal(
            RefusalKind.INVALID, "metric_not_found", message=f"Active metric '{code}' not found"
        )
    return metric


def _payload_unit(units: UnitResolver, payload: MetricMappingUpdate) -> Unit | None:
    if payload.unit_id is not None:
        unit = units.binding_by_id(payload.unit_id)
        if unit is None:
            raise Refusal(
                RefusalKind.INVALID, "unit_not_found", message=f"Unit {payload.unit_id} not found"
            )
        return unit
    if payload.unit_symbol is not None:
        unit = units.resolve(payload.unit_symbol).unit
        if unit is None:
            raise Refusal(
                RefusalKind.INVALID,
                "unit_not_found",
                message=f"Unit '{payload.unit_symbol}' not found",
            )
        return unit
    return None


def _apply_identity(
    db: Session, mapping: MetricMapping, payload: MetricMappingUpdate
) -> tuple[bool, bool]:
    metric = None
    if payload.measurement_type_code is not None:
        metric = _active_metric(db, payload.measurement_type_code)
    elif mapping.measurement_type_id is not None:
        metric = db.get(MeasurementType, mapping.measurement_type_id)
    units = load_unit_resolver(db)
    chosen = _payload_unit(units, payload)
    source = db.get_one(DataSource, mapping.data_source_id)
    binding = check_mapping_binding(
        mapping,
        metric,
        units,
        source_header=profiled_channel_header(source, mapping.column_name),
        chosen_unit=chosen,
        clear_unit=payload.clear_unit,
    )
    if binding.problem is GasProblem.SETPOINT_NEEDS_SETPOINT_METRIC:
        raise Refusal(
            RefusalKind.INVALID,
            "mapping_setpoint_requires_setpoint_metric",
            message="Choose a setpoint metric for this column.",
        )
    if binding.problem is not None:
        message = "Choose mol/h or a registered gas reference unit."
        if binding.problem is GasProblem.CHOSEN_UNIT_CONTRADICTS_HEADER:
            message = (
                f"The selected unit contradicts the source unit {binding.conflicting_symbol!r}."
            )
        raise Refusal(
            RefusalKind.INVALID,
            binding.problem.value,
            message=message,
            accepted_units=sorted(
                unit.symbol
                for unit_id in binding.admissible_unit_ids
                if (unit := units.binding_by_id(unit_id)) is not None
            ),
        )
    metric_changed = metric is not None and mapping.measurement_type_id != metric.id
    if metric_changed:
        mapping.measurement_type_id = metric.id
    if chosen is not None:
        unit_id_changed = mapping.unit_id != chosen.id
        return metric_changed or unit_id_changed, _adopt_operator_unit(mapping, chosen)
    if not payload.clear_unit and (metric is None or metric.quantity_kind not in GAS_FLOW_KINDS):
        return metric_changed, False
    unit_fields = (binding.unit_id, binding.unit_state.value, binding.unit_origin)
    if unit_fields == (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin):
        return metric_changed, False
    mapping.unit_id, mapping.unit_resolution, mapping.unit_origin = unit_fields
    return True, False


def update_mapping(
    db: Session, context: CommandContext, mapping_id: UUID, payload: MetricMappingUpdate
) -> CommandResult:
    """Point the locked mapping at existing metric and unit identities.

    An update that changes nothing stages no audit row; the receipt alone records it.

    Raises:
        Refusal: 422 for an unknown metric or unit, a measured flow assigned to a setpoint,
            or confirmation without a metric.
    """
    mapping = _locked_mapping(db, context, mapping_id)
    before = _snapshot(db, mapping)
    if payload.dismiss:
        if mapping.measurement_type_id is not None or mapping.ignore_reason is not None:
            raise Refusal(
                RefusalKind.INVALID,
                "mapping_already_bound",
                message="Refresh the mapping before answering.",
            )
        if not mapping.is_confirmed:
            mapping.resolution_method = "manual"
            mapping.candidates_json = []
            mapping.confidence = 0.0
            mapping.is_confirmed = True
            _stage_audit(db, context, AuditAction.REVIEW, mapping, before, _snapshot(db, mapping))
        return CommandResult(200, "metric_mapping", mapping.id, None, None)
    if mapping.measurement_type_id is None and payload.measurement_type_code is not None:
        mapping.is_confirmed = False
    identity_changed, unit_declared = _apply_identity(db, mapping, payload)
    if identity_changed and mapping.resolution_method != "manual":
        mapping.resolution_method = "manual"
        mapping.ignore_reason = None
    changed = identity_changed or unit_declared
    if changed:
        mapping.reuse_layout = False
    if payload.confirm and mapping.measurement_type_id is None:
        raise Refusal(RefusalKind.INVALID, "mapping_unresolved", message=UNRESOLVED_CONFIRMATION)
    if payload.confirm and not mapping.is_confirmed:
        mapping.is_confirmed = True
        changed = True
    if changed:
        _stage_audit(db, context, AuditAction.UPDATE, mapping, before, _snapshot(db, mapping))
    return CommandResult(200, "metric_mapping", mapping.id, None, None)


def apply_layout_choice(
    db: Session, context: CommandContext, source_id: UUID, mapping_id: UUID
) -> list[UUID]:
    """Save one decision and return other sources requiring an audited reprocess."""
    choice = _locked_mapping(db, context, mapping_id)
    if choice.data_source_id != source_id:
        raise NotVisible()
    if (
        not choice.is_confirmed
        or choice.measurement_type_id is None
        or choice.unit_id is None
        or choice.column_layout is None
    ):
        raise Refusal(
            RefusalKind.INVALID,
            "mapping_unresolved",
            message="Confirm a metric and unit for this layout first.",
        )
    metric = db.get_one(MeasurementType, choice.measurement_type_id)
    matches = (
        db.query(MetricMapping)
        .join(DataSource, DataSource.id == MetricMapping.data_source_id)
        .filter(
            DataSource.workspace_id == context.workspace_id,
            MetricMapping.column_layout == choice.column_layout,
            MetricMapping.unit_symbol_raw.is_not_distinct_from(choice.unit_symbol_raw),
            MetricMapping.column_name == choice.column_name,
            MetricMapping.ignore_reason.is_(None),
        )
        .order_by(DataSource.run_id, DataSource.id)
        .with_for_update(of=MetricMapping)
    )
    sources = []
    for mapping in matches:
        reuse = mapping.id == choice.id
        if mapping.reuse_layout != reuse:
            _stage_audit(
                db,
                context,
                AuditAction.REVIEW,
                mapping,
                {"reuse_layout": mapping.reuse_layout},
                {"reuse_layout": reuse},
            )
            mapping.reuse_layout = reuse
        if (
            mapping.measurement_type_id is None
            and not mapping.is_confirmed
            and mapping.resolution_method == "unresolved"
        ):
            update_mapping(
                db,
                context,
                mapping.id,
                MetricMappingUpdate(
                    measurement_type_code=metric.code, unit_id=choice.unit_id, confirm=True
                ),
            )
            sources.append(mapping.data_source_id)
    return sources


def confirm_mapping(
    db: Session, context: CommandContext, mapping_id: UUID, note: str | None
) -> CommandResult:
    """Confirm the locked mapping so a data-source reprocess preserves it.

    Confirming a confirmed mapping stages no audit row; the receipt alone records it.

    Raises:
        Refusal: 422 ``mapping_unresolved`` when the mapping names no metric.
    """
    mapping = _locked_mapping(db, context, mapping_id)
    if mapping.measurement_type_id is None:
        raise Refusal(RefusalKind.INVALID, "mapping_unresolved", message=UNRESOLVED_CONFIRMATION)
    if not mapping.is_confirmed:
        before = _snapshot(db, mapping)
        mapping.is_confirmed = True
        after = _snapshot(db, mapping)
        if note is not None and note != "":
            after["note"] = note
        _stage_audit(db, context, AuditAction.REVIEW, mapping, before, after)
    return CommandResult(200, "metric_mapping", mapping.id, None, None)
