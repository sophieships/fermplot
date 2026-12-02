"""Ingestion job and uploaded file vocabularies, their allowed moves and shared predicates."""

from enum import StrEnum
from types import MappingProxyType
from typing import Literal

from app.core.state_machine import Move, Predicate, StateMachine

WorkerJobKind = Literal["ingest", "reprocess", "remap_metric", "reverse_remap", "assay"]
"""What a queued ingestion job's worker payload asks the attempt to do."""


class IngestionJobStatus(StrEnum):
    """Lifecycle statuses of one ingestion generation.

    A queued generation is stored ``pending`` until its job ends; its job's state says
    whether an attempt is running (``IngestionJob.live_status``). ``running`` is stored
    only for a generation run inline, which has no job; the database refuses it for a
    generation that has one.
    """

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
        "failure_kind": lambda _entity: None,
    }
)

INGESTION_JOB = StateMachine(
    name="ingestion_job",
    states=frozenset(IngestionJobStatus),
    moves=(
        Move(IngestionJobStatus.PENDING, IngestionJobStatus.RUNNING, _PIPELINE),
        Move(IngestionJobStatus.PENDING, IngestionJobStatus.COMPLETED, _PIPELINE),
        Move(IngestionJobStatus.PENDING, IngestionJobStatus.SUPERSEDED, _PIPELINE),
        Move(IngestionJobStatus.PENDING, IngestionJobStatus.DEAD_LETTER, _WORKER),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.COMPLETED, _PIPELINE),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.FAILED, _PIPELINE),
        Move(IngestionJobStatus.RUNNING, IngestionJobStatus.SUPERSEDED, _PIPELINE),
        Move(IngestionJobStatus.FAILED, IngestionJobStatus.PENDING, _OPERATOR),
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
