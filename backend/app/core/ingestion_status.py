"""Ingestion job and uploaded file vocabularies, their allowed moves and shared predicates."""

from enum import StrEnum
from types import MappingProxyType

from app.core.state_machine import Move, Predicate, StateMachine


class IngestionJobStatus(StrEnum):
    """Lifecycle statuses of one ingestion generation."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SUPERSEDED = "superseded"
    DEAD_LETTER = "dead_letter"


class IngestionJobOrigin(StrEnum):
    """Whether a job ingests an upload or applies a curation action to stored data."""

    UPLOAD = "upload"
    CURATION = "curation"


class IngestionActor(StrEnum):
    """Who may move an ingestion job or its upload (``docs/contracts/ingestion-worker.md``)."""

    WORKER = "worker"
    PIPELINE = "pipeline"
    OPERATOR = "operator"


class UploadedFileStatus(StrEnum):
    """Processing statuses of an uploaded file, which follow its ingestion job."""

    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


_WORKER = frozenset({IngestionActor.WORKER})
_PIPELINE = frozenset({IngestionActor.PIPELINE})
_OPERATOR = frozenset({IngestionActor.OPERATOR})

INGESTION_ACTIVE = Predicate(frozenset({IngestionJobStatus.PENDING, IngestionJobStatus.RUNNING}))
INGESTION_FAILED = Predicate(frozenset({IngestionJobStatus.FAILED, IngestionJobStatus.DEAD_LETTER}))
INGESTION_SUPERSEDABLE = Predicate(
    frozenset(
        {IngestionJobStatus.COMPLETED, IngestionJobStatus.FAILED, IngestionJobStatus.DEAD_LETTER}
    )
)

_CLEAR_FAILURE = MappingProxyType(
    {
        "error_message": lambda _entity: None,
        "error_detail": lambda _entity: None,
        "terminal_failure": lambda _entity: False,
        "failure_kind": lambda _entity: None,
    }
)

INGESTION_JOB = StateMachine(
    name="ingestion_job",
    states=frozenset(IngestionJobStatus),
    moves=(
        Move(IngestionJobStatus.PENDING, IngestionJobStatus.RUNNING, _WORKER),
        Move(IngestionJobStatus.FAILED, IngestionJobStatus.RUNNING, _WORKER),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.COMPLETED, _PIPELINE),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.FAILED, _PIPELINE),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.SUPERSEDED, _PIPELINE),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.PENDING, _WORKER),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.DEAD_LETTER, _WORKER),
        Move(IngestionJobStatus.FAILED, IngestionJobStatus.DEAD_LETTER, _WORKER),
        Move(IngestionJobStatus.FAILED, IngestionJobStatus.PENDING, _WORKER | _OPERATOR),
        Move(IngestionJobStatus.DEAD_LETTER, IngestionJobStatus.PENDING, _OPERATOR),
        *(
            Move(source, IngestionJobStatus.SUPERSEDED, _PIPELINE, _CLEAR_FAILURE)
            for source in sorted(INGESTION_SUPERSEDABLE.states)
        ),
    ),
)

UPLOADED_FILE = StateMachine(
    name="uploaded_file",
    states=frozenset(UploadedFileStatus),
    moves=(
        Move(UploadedFileStatus.PROCESSING, UploadedFileStatus.COMPLETED, _WORKER | _PIPELINE),
        Move(UploadedFileStatus.PROCESSING, UploadedFileStatus.FAILED, _WORKER | _PIPELINE),
        Move(UploadedFileStatus.FAILED, UploadedFileStatus.COMPLETED, _WORKER | _PIPELINE),
        Move(UploadedFileStatus.FAILED, UploadedFileStatus.PROCESSING, _OPERATOR),
    ),
)
