"""Resolve the locked mapping for an immediate or queued remap reversal."""

from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import CurationAction, DataSource, MetricMapping
from app.services.audit_snapshots import MappingSnapshot, coerce_uuid, mapping_snapshot
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
)


def _require_latest_remap(db: Session, action: CurationAction) -> None:
    """Refuse reversal if a later applied remap owns the same source column."""
    candidates = db.query(CurationAction).filter(
        CurationAction.workspace_id == action.workspace_id,
        CurationAction.action_type == "remap_metric",
        CurationAction.status == "applied",
        CurationAction.target_identity == action.target_identity,
        CurationAction.created_at >= action.created_at,
    )
    action_order = (action.created_at, action.id)
    if any((candidate.created_at, candidate.id) > action_order for candidate in candidates.all()):
        raise CurationConflictError(
            "Reverse the newer remap on this column before reversing this action.",
            "curation_remap_superseded",
        )


def _load_mapping(db: Session, workspace_id: UUID, mapping_id: str) -> MetricMapping:
    mapping = (
        db.query(MetricMapping)
        .join(DataSource, MetricMapping.data_source_id == DataSource.id)
        .filter(
            DataSource.workspace_id == workspace_id,
            MetricMapping.id == coerce_uuid(mapping_id),
        )
        .with_for_update(of=MetricMapping)
        .populate_existing()
        .first()
    )
    if mapping is None:
        raise CurationNotFoundError("MetricMapping", str(mapping_id))
    return mapping


def remap_reversal_target(
    db: Session, workspace_id: UUID, action: CurationAction
) -> tuple[MappingSnapshot, MetricMapping]:
    """Return the mapping state an applied remap replaced and the mapping to restore it on."""
    if action.workspace_id != workspace_id:
        raise CurationNotFoundError("CurationAction", str(action.id))
    if action.status != "applied":
        raise CurationConflictError(
            f"CurationAction {action.id} is not applied", "curation_action_not_applied"
        )
    before_mapping = cast(
        MappingSnapshot | None,
        (action.before_state or {}).get("mapping"),
    )
    applied = (action.after_state or {}).get("mapping")
    if not before_mapping or not applied:
        raise CurationValidationError(f"CurationAction {action.id} has no reversible mapping state")
    mapping = _load_mapping(db, workspace_id, before_mapping["id"])
    _require_latest_remap(db, action)
    current = mapping_snapshot(mapping)
    if any(
        applied[field] != current.get(field)
        for field in ("measurement_type_id", "unit_id", "unit_resolution", "unit_origin")
        if field in applied
    ):
        raise CurationConflictError(
            "The metric or unit on this column has changed since this remap.",
            "curation_remap_superseded",
        )
    return before_mapping, mapping
