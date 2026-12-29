"""The payload an ingestion job carries in its step details, and the refusal of a bad one."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from app.core.ingestion_status import WorkerJobKind
from app.models.domain import IngestionJob
from app.services.audit_snapshots import JsonValue
from app.services.curation_errors import CodedCurationError


class WorkerPayloadError(CodedCurationError):
    """A queued payload no attempt of this job can execute.

    Coded rather than plain, because the retry registry decides on the code: every
    attempt reads the same immutable payload, so retrying refuses again (#661).
    """

    code = "invalid_worker_payload"


@dataclass(frozen=True)
class WorkerJobPayload:
    """Serializable worker payload embedded in IngestionJob.step_details."""

    kind: WorkerJobKind
    file_path: str | None = None
    run_id: str | None = None
    timezone: str | None = None
    mapping_id: str | None = None
    action_id: str | None = None
    reason: str | None = None
    measurement_type_code: str | None = None
    unit_id: str | None = None
    unit_symbol: str | None = None
    clear_unit: bool | None = None
    confirm_mapping: bool | None = None
    selection_query: Mapping[str, JsonValue] | None = None
    workspace_id: str | None = None
    destination_intent_id: str | None = None
    operator_retry: bool = False
    change_reason: str | None = None
    change_reason_note: str | None = None

    def as_dict(self) -> dict[str, object]:
        """Serialize payload fields for JSON storage."""
        payload = {
            "kind": self.kind,
            "file_path": self.file_path,
            "run_id": self.run_id,
            "timezone": self.timezone,
            "mapping_id": self.mapping_id,
            "action_id": self.action_id,
            "reason": self.reason,
            "measurement_type_code": self.measurement_type_code,
            "unit_id": self.unit_id,
            "unit_symbol": self.unit_symbol,
            "clear_unit": self.clear_unit,
            "confirm_mapping": self.confirm_mapping,
            "selection_query": dict(self.selection_query or {}),
            "workspace_id": self.workspace_id,
        }
        if self.destination_intent_id is not None:
            payload["destination_intent_id"] = self.destination_intent_id
        if self.operator_retry:
            payload["operator_retry"] = True
        if self.change_reason is not None:
            payload["change_reason"] = self.change_reason
        if self.change_reason_note is not None:
            payload["change_reason_note"] = self.change_reason_note
        return payload


def worker_payload(job: IngestionJob) -> WorkerJobPayload:
    """Read the job's payload, or refuse one no attempt of the job can execute."""
    details = job.step_details or {}
    raw_payload = details.get("worker") if isinstance(details, dict) else None
    if not isinstance(raw_payload, dict):
        raise WorkerPayloadError(f"Ingestion job {job.id} has no worker payload")
    kind = raw_payload.get("kind")
    if kind not in {"ingest", "reprocess", "remap_metric", "reverse_remap", "assay"}:
        raise WorkerPayloadError(f"Ingestion job {job.id} has unsupported worker kind {kind!r}")
    selection_query = raw_payload.get("selection_query")
    if selection_query is not None and not isinstance(selection_query, dict):
        raise WorkerPayloadError(f"Ingestion job {job.id} selection_query must be an object")
    destination_intent_id = raw_payload.get("destination_intent_id")
    if destination_intent_id is not None:
        try:
            UUID(destination_intent_id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise WorkerPayloadError("Invalid upload destination identity") from exc
        if kind not in {"ingest", "assay"}:
            raise WorkerPayloadError("Unsupported upload destination job kind")
    return WorkerJobPayload(
        kind=kind,
        destination_intent_id=destination_intent_id,
        file_path=raw_payload.get("file_path"),
        run_id=raw_payload.get("run_id"),
        timezone=raw_payload.get("timezone"),
        mapping_id=raw_payload.get("mapping_id"),
        action_id=raw_payload.get("action_id"),
        reason=raw_payload.get("reason"),
        measurement_type_code=raw_payload.get("measurement_type_code"),
        unit_id=raw_payload.get("unit_id"),
        unit_symbol=raw_payload.get("unit_symbol"),
        clear_unit=raw_payload.get("clear_unit"),
        confirm_mapping=raw_payload.get("confirm_mapping"),
        selection_query=selection_query,
        workspace_id=raw_payload.get("workspace_id"),
        operator_retry=raw_payload.get("operator_retry") is True,
        change_reason=raw_payload.get("change_reason"),
        change_reason_note=raw_payload.get("change_reason_note"),
    )


def set_worker_payload(job: IngestionJob, payload: WorkerJobPayload) -> None:
    """Store ``payload`` in the job's step details."""
    details = dict(job.step_details or {})
    details["worker"] = payload.as_dict()
    job.step_details = details
