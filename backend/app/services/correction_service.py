"""Curated measurement correction service."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import null
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Null

from app.core.quality import validate_quality_value
from app.models.domain import AuditAction, CurationAction, Measurement
from app.services.audit import log_event, resolve_audit_actor_name

_UNSET = object()
_MUTATING_ACTIONS = frozenset(
    {"mark_invalid", "mark_suspect", "restore_quality", "edit_value"}
)


class CorrectionService:
    """Apply and journal user-facing corrections to curated measurements."""

    def __init__(self, db: Session):
        self._db = db

    def mark_invalid(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        reason: str,
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Mark curated measurements as bad."""
        return self._apply_quality_action(
            "mark_invalid",
            measurement_ids,
            quality="bad",
            actor=actor,
            reason=reason,
            request=request,
            selection_query=selection_query,
        )

    def mark_suspect(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        reason: str,
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Mark curated measurements as suspect."""
        return self._apply_quality_action(
            "mark_suspect",
            measurement_ids,
            quality="suspect",
            actor=actor,
            reason=reason,
            request=request,
            selection_query=selection_query,
        )

    def restore_quality(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        reason: str,
        quality: str = "good",
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Restore curated measurements to a valid quality value."""
        return self._apply_quality_action(
            "restore_quality",
            measurement_ids,
            quality=quality,
            actor=actor,
            reason=reason,
            request=request,
            selection_query=selection_query,
        )

    def add_deviation_note(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        note: str,
        reason: str | None = None,
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Record a note without mutating curated measurement values."""
        measurements = self._load_measurements(measurement_ids)
        with self._transaction():
            snapshots = [self._measurement_snapshot(measurement) for measurement in measurements]
            return self._record_action(
                action_type="add_deviation_note",
                actor=actor,
                reason=reason,
                note=note,
                measurements=measurements,
                before_state={"measurements": snapshots},
                after_state={"measurements": snapshots},
                request=request,
                selection_query=selection_query,
            )

    def edit_value(
        self,
        measurement_id: str | UUID,
        *,
        actor: object,
        reason: str,
        value_numeric: float | None | object = _UNSET,
        value_text: str | None | object = _UNSET,
        value_json: Mapping[str, Any] | list[Any] | None | object = _UNSET,
        request: Request | None = None,
    ) -> CurationAction:
        """Edit curated value fields while preserving before-state for reversal."""
        updates = {
            field: value
            for field, value in {
                "value_numeric": value_numeric,
                "value_text": value_text,
                "value_json": value_json,
            }.items()
            if value is not _UNSET
        }
        if not updates:
            raise ValueError("edit_value requires at least one value field")
        non_null_updates = [
            field for field, value in updates.items() if value is not None
        ]
        if len(non_null_updates) != 1:
            raise ValueError("edit_value requires exactly one non-null value field")

        measurement = self._load_measurements([measurement_id])[0]
        with self._transaction():
            before = [self._measurement_snapshot(measurement)]
            target_field = non_null_updates[0]
            for field in ("value_numeric", "value_text", "value_json"):
                if field == target_field:
                    setattr(measurement, field, updates[field])
                else:
                    self._clear_value_field(measurement, field)
            after = [self._measurement_snapshot(measurement)]
            return self._record_action(
                action_type="edit_value",
                actor=actor,
                reason=reason,
                note=None,
                measurements=[measurement],
                before_state={"measurements": before},
                after_state={"measurements": after},
                request=request,
            )

    def reverse_action(
        self,
        action_id: str | UUID,
        *,
        actor: object,
        reason: str,
        request: Request | None = None,
    ) -> CurationAction:
        """Reverse a prior correction by restoring its recorded before-state."""
        action = self._db.get(CurationAction, self._coerce_uuid(action_id))
        if action is None:
            raise ValueError(f"CurationAction {action_id} not found")
        if action.action_type == "reverse_action":
            raise ValueError("reverse_action records cannot be reversed")
        if action.status != "applied":
            raise ValueError(f"CurationAction {action_id} is not applied")

        snapshots = (action.before_state or {}).get("measurements", [])
        if action.action_type in _MUTATING_ACTIONS and not snapshots:
            raise ValueError(
                f"CurationAction {action_id} has no reversible measurement state"
            )
        measurement_ids = [snapshot["id"] for snapshot in snapshots]
        measurements = self._load_measurements(measurement_ids) if measurement_ids else []
        with self._transaction():
            before = [self._measurement_snapshot(measurement) for measurement in measurements]

            measurement_map = {str(measurement.id): measurement for measurement in measurements}
            for snapshot in snapshots:
                measurement = measurement_map.get(snapshot["id"])
                if measurement is not None:
                    self._restore_measurement_snapshot(measurement, snapshot)

            after = [self._measurement_snapshot(measurement) for measurement in measurements]
            reversal = self._record_action(
                action_type="reverse_action",
                actor=actor,
                reason=reason,
                note=None,
                measurements=measurements,
                before_state={"measurements": before},
                after_state={"measurements": after},
                request=request,
                reversed_action_id=action.id,
            )
            action.status = "reversed"
            action.reversed_by_action_id = reversal.id
            self._db.flush()
            return reversal

    def _apply_quality_action(
        self,
        action_type: str,
        measurement_ids: Iterable[str | UUID],
        *,
        quality: str,
        actor: object,
        reason: str,
        request: Request | None,
        selection_query: Mapping[str, Any] | None,
    ) -> CurationAction:
        validate_quality_value(quality)
        measurements = self._load_measurements(measurement_ids)
        with self._transaction():
            before = [self._measurement_snapshot(measurement) for measurement in measurements]
            for measurement in measurements:
                measurement.quality = quality
            after = [self._measurement_snapshot(measurement) for measurement in measurements]
            return self._record_action(
                action_type=action_type,
                actor=actor,
                reason=reason,
                note=None,
                measurements=measurements,
                before_state={"measurements": before},
                after_state={"measurements": after},
                request=request,
                selection_query=selection_query,
            )

    def _record_action(
        self,
        *,
        action_type: str,
        actor: object,
        reason: str | None,
        note: str | None,
        measurements: list[Measurement],
        before_state: dict[str, Any],
        after_state: dict[str, Any],
        request: Request | None,
        selection_query: Mapping[str, Any] | None = None,
        reversed_action_id: UUID | None = None,
    ) -> CurationAction:
        actor_name = resolve_audit_actor_name(actor, context="curation")
        affected_ids = [str(measurement.id) for measurement in measurements]
        run_ids = sorted({
            str(measurement.run_id)
            for measurement in measurements
            if measurement.run_id is not None
        })
        file_ids = sorted({
            str(measurement.file_id)
            for measurement in measurements
            if measurement.file_id is not None
        })
        audit_target_metadata = {
            "measurement_count": len(affected_ids),
            "measurement_ids": affected_ids,
            "action_type": action_type,
            "run_ids": run_ids,
            "file_ids": file_ids,
        }
        action = CurationAction(
            action_type=action_type,
            status="applied",
            actor=actor_name,
            reason=reason,
            note=note,
            affected_measurement_ids=affected_ids,
            selection_query=dict(selection_query) if selection_query is not None else None,
            before_state=before_state,
            after_state=after_state,
            audit_target_metadata=audit_target_metadata,
            reversed_action_id=reversed_action_id,
        )
        self._db.add(action)
        self._db.flush()
        audit_written = log_event(
            self._db,
            actor=actor_name,
            action=AuditAction.CREATE,
            target_type="curation_action",
            target_id=str(action.id),
            before=before_state,
            after={
                **after_state,
                "curation_action": {
                    "id": str(action.id),
                    "action_type": action.action_type,
                    "status": action.status,
                    "reason": action.reason,
                    "note": action.note,
                    "reversed_action_id": (
                        str(action.reversed_action_id)
                        if action.reversed_action_id is not None
                        else None
                    ),
                },
            },
            request=request,
        )
        if not audit_written:
            raise RuntimeError("Curation action audit log write failed")
        return action

    def _load_measurements(self, measurement_ids: Iterable[str | UUID]) -> list[Measurement]:
        ids = list(dict.fromkeys(
            self._coerce_uuid(measurement_id) for measurement_id in measurement_ids
        ))
        if not ids:
            raise ValueError("at least one measurement_id is required")

        measurements = []
        for measurement_id in ids:
            measurement = self._db.get(Measurement, measurement_id)
            if measurement is None:
                raise ValueError(f"Measurement {measurement_id} not found")
            measurements.append(measurement)
        return measurements

    def _transaction(self):
        if hasattr(self._db, "begin_nested"):
            return self._db.begin_nested()
        return nullcontext()

    def _measurement_snapshot(self, measurement: Measurement) -> dict[str, Any]:
        return {
            "id": str(measurement.id),
            "quality": measurement.quality,
            "value_numeric": measurement.value_numeric,
            "value_text": measurement.value_text,
            "value_json": (
                None if isinstance(measurement.value_json, Null) else measurement.value_json
            ),
            "measurement_metadata": measurement.measurement_metadata,
        }

    def _restore_measurement_snapshot(
        self,
        measurement: Measurement,
        snapshot: Mapping[str, Any],
    ) -> None:
        measurement.quality = snapshot["quality"]
        measurement.value_numeric = snapshot.get("value_numeric")
        measurement.value_text = snapshot.get("value_text")
        value_json = snapshot.get("value_json")
        if value_json is None:
            self._clear_value_field(measurement, "value_json")
        else:
            measurement.value_json = value_json
        measurement.measurement_metadata = snapshot.get("measurement_metadata")

    def _clear_value_field(self, measurement: Measurement, field: str) -> None:
        if field == "value_json":
            if measurement.value_json is not None:
                measurement.value_json = null()
            return
        setattr(measurement, field, None)

    def _coerce_uuid(self, value: str | UUID) -> UUID:
        return value if isinstance(value, UUID) else UUID(str(value))
