"""Regression tests for ingestion endpoint auth wiring."""

from uuid import uuid4

import pytest

from app.api.endpoints.ingestion import _job_counts, _retry_allowed, _safe_error_message
from app.models.domain import IngestionJob
from app.schemas.auth import Principal, WorkspaceAccess


@pytest.mark.parametrize("action", ["reprocess", "retry"])
def test_ingestion_writes_refuse_a_request_without_a_session(api_client, action):
    response = api_client(lifespan=False).post(f"/api/ingestions/{uuid4()}/{action}")

    assert response.status_code == 401


def test_terminal_failure_exposes_safe_cause_and_authorized_retry():
    workspace_id = uuid4()
    principal = Principal(
        id=uuid4(),
        display_name="technician",
        principal_type="service",
        roles=["technician"],
        active_workspace=WorkspaceAccess(
            id=workspace_id,
            slug="lab",
            name="Lab",
            role="technician",
        ),
    )
    job = IngestionJob(
        id=uuid4(),
        data_source_id=uuid4(),
        status="dead_letter",
        failure_kind="exhausted",
        error_message="psycopg details that must remain private",
        error_detail={"code": "source_file_missing", "file_path": "/private/source.csv"},
    )

    assert _safe_error_message(job) == "The retained source file is unavailable."
    assert _retry_allowed(job, principal) is True

    # The registry, not the failure kind: a restored file lets the same generation
    # ingest, and no operator action lets a malformed file parse.
    job.failure_kind = "permanent"
    assert _retry_allowed(job, principal) is True

    job.error_detail = {"code": "assay_csv_invalid"}
    assert _retry_allowed(job, principal) is False

    job.error_detail = {"code": "unknown_unit"}
    assert _retry_allowed(job, principal) is True


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        (
            {"parse": {"total_rows": 240}, "curate": {"rows_curated": 1920}},
            {
                "row_count": 1920,
                "rows_processed": 240,
                "samples_created": None,
                "assay_results_created": None,
            },
        ),
        (
            {"parse": {"total_rows": 240}},
            {
                "row_count": None,
                "rows_processed": None,
                "samples_created": None,
                "assay_results_created": None,
            },
        ),
        (
            {
                "assay_ingest": {
                    "rows_parsed": 8,
                    "samples_created": 3,
                    "assay_results_created": 8,
                },
                "result": {"rows_processed": 8},
            },
            {
                "row_count": None,
                "rows_processed": 8,
                "samples_created": 3,
                "assay_results_created": 8,
            },
        ),
    ],
)
def test_job_counts_use_the_ingestion_generations_step_details(details, expected):
    assert _job_counts(IngestionJob(step_details=details)) == expected
