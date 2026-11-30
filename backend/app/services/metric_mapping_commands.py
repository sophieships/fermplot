"""Metric mapping edit and confirmation, staged for the scoped command runner."""

from uuid import UUID

from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy.orm import Query, Session

from app.core.authorization import workspace_not_found
from app.kernel.refusals import Refusal, RefusalKind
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
from app.services.unit_resolution import load_unit_resolver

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


def _scoped(db: Session, workspace_id: UUID, mapping_id: UUID) -> Query:
    return (
        db.query(MetricMapping)
        .join(DataSource, MetricMapping.data_source_id == DataSource.id)
        .filter(DataSource.workspace_id == workspace_id, MetricMapping.id == mapping_id)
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


def _payload_unit(db: Session, payload: MetricMappingUpdate) -> Unit | None:
    if payload.unit_id is not None:
        unit = db.get(Unit, payload.unit_id)
        if unit is None:
            raise Refusal(
                RefusalKind.INVALID, "unit_not_found", message=f"Unit {payload.unit_id} not found"
            )
        return unit
    if payload.unit_symbol is not None:
        unit = load_unit_resolver(db).resolve(payload.unit_symbol).unit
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
    identity_changed = False
    if payload.measurement_type_code is not None:
        metric = _active_metric(db, payload.measurement_type_code)
        if mapping.measurement_type_id != metric.id:
            mapping.measurement_type_id = metric.id
            identity_changed = True
    unit = _payload_unit(db, payload)
    if unit is not None:
        unit_changed = mapping.unit_id != unit.id
        return identity_changed or unit_changed, _adopt_operator_unit(mapping, unit)
    elif payload.clear_unit and (
        mapping.unit_id is not None or mapping.unit_resolution != UnitResolutionState.ABSENT.value
    ):
        mapping.unit_id = None
        mapping.unit_resolution = UnitResolutionState.ABSENT.value
        mapping.unit_origin = None
        identity_changed = True
    return identity_changed, False


def _apply_review_fields(
    mapping: MetricMapping, payload: MetricMappingUpdate, identity_changed: bool
) -> bool:
    changed = False
    method = "manual" if identity_changed else payload.resolution_method
    if method is not MISSING and mapping.resolution_method != method:
        mapping.resolution_method = method
        mapping.ignore_reason = None
        changed = True
    if payload.confidence is not MISSING and mapping.confidence != payload.confidence:
        mapping.confidence = payload.confidence
        changed = True
    if payload.candidates is not None and payload.candidates != candidate_codes(mapping):
        mapping.candidates_json = payload.candidates
        changed = True
    return changed


def update_mapping(
    db: Session, context: CommandContext, mapping_id: UUID, payload: MetricMappingUpdate
) -> CommandResult:
    """Point the locked mapping at existing metric and unit identities.

    An update that changes nothing stages no audit row; the receipt alone records it.

    Raises:
        Refusal: 422 ``metric_not_found``, ``unit_not_found`` or ``mapping_unresolved``.
    """
    mapping = _locked_mapping(db, context, mapping_id)
    before = _snapshot(db, mapping)
    identity_changed, unit_declared = _apply_identity(db, mapping, payload)
    changed = (
        _apply_review_fields(mapping, payload, identity_changed)
        or identity_changed
        or unit_declared
    )
    if payload.confirm and mapping.measurement_type_id is None:
        raise Refusal(RefusalKind.INVALID, "mapping_unresolved", message=UNRESOLVED_CONFIRMATION)
    if payload.confirm and not mapping.is_confirmed:
        mapping.is_confirmed = True
        changed = True
    if changed:
        _stage_audit(db, context, AuditAction.UPDATE, mapping, before, _snapshot(db, mapping))
    return CommandResult(200, "metric_mapping", mapping.id, None, None)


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
        if note:
            after["note"] = note
        _stage_audit(db, context, AuditAction.REVIEW, mapping, before, after)
    return CommandResult(200, "metric_mapping", mapping.id, None, None)
