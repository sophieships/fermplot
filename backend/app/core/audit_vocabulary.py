"""Closed action, target, and change-reason vocabularies for the audit trail."""

from enum import StrEnum

CHANGE_REASON_NOTE_MAX_LENGTH = 500


class AuditAction(StrEnum):
    """Allowed audit action identifiers used by log_event and validated by API schemas."""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    REVIEW = "review"
    UPLOAD = "upload"
    INGEST = "ingest"
    VERIFY = "verify"
    REFUSE = "refuse"
    EXPORT = "export"


class ChangeReason(StrEnum):
    """Closed change-reason vocabulary recorded on mutating audit rows."""

    CORRECTION = "correction"
    RECALIBRATION = "recalibration"
    DATA_CURATION = "data_curation"
    PROTOCOL_UPDATE = "protocol_update"
    CLEANUP = "cleanup"
    OTHER = "other"


class TargetType(StrEnum):
    """Allowed audit target identifiers used by log_event and API schemas.

    The identity targets (``access_request``, ``user``) are global events:
    their rows carry no ``workspace_id`` even when the event created one.
    """

    ACCESS_REQUEST = "access_request"
    ARTIFACT = "artifact"
    ARTIFACT_REQUEST = "artifact_request"
    ASSAY_RESULT = "assay_result"
    BOARD = "board"
    CURATION_ACTION = "curation_action"
    DATA_SOURCE = "data_source"
    DELEGATED_CREDENTIAL = "delegated_credential"
    EXPERIMENT = "experiment"
    INGESTION_JOB = "ingestion_job"
    MEASUREMENT = "measurement"
    METRIC = "metric"
    METRIC_QUALITY_RULES = "metric_quality_rules"
    METRIC_MAPPING = "metric_mapping"
    ORGANISM = "organism"
    PILOT_CATALOGUE_PLAN = "pilot_catalogue_plan"
    PROCESS_PHASE = "process_phase"
    REFERENCE_SET = "reference_set"
    REPORT_PUBLICATION = "report_publication"
    RESPONSE_JOB = "response_job"
    RETAINED_STORAGE = "retained_storage"
    RUN = "run"
    RUN_TEMPLATE = "run_template"
    RUN_EVENT = "run_event"
    RUN_GAS_SOURCE = "run_gas_source"
    RUN_VOLUME_SOURCE = "run_volume_source"
    RUN_SOLUTION = "run_solution"
    RUN_SOLUTION_ADDITION = "run_solution_addition"
    RUN_CALIBRATION = "run_calibration"
    SAMPLE = "sample"
    SCIENTIFIC_RATE_UNIT = "scientific_rate_unit"
    SOURCE_PROFILE = "source_profile"
    SPECIES = "species"
    SYSTEM_COMMAND = "system_command"
    SYSTEM_SETTING = "system_setting"
    UNIT = "unit"
    UPLOAD = "upload"
    USER = "user"
    VESSEL = "vessel"
    WORKSPACE = "workspace"
