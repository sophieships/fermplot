"""Stored ingestion job payloads are decoded before work begins."""

import pytest

from app.models.domain import IngestionJob
from app.workers.ingestion_payload import WorkerPayloadError, worker_payload


def test_worker_payload_refuses_non_object_selection_query() -> None:
    job = IngestionJob(
        step_details={"worker": {"kind": "remap_metric", "selection_query": ["column"]}},
    )

    with pytest.raises(WorkerPayloadError, match="selection_query must be an object"):
        worker_payload(job)
