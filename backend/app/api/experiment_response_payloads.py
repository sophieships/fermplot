"""Build response definition and job payloads from retained records."""

import json

from fastapi import Response

from app.api.command_routes import command_receipt
from app.core.commands import apply_receipt_headers
from app.models.domain import (
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    Job,
    ResponseJob,
)
from app.schemas.analysis_choice_records import CHOICE_RECORDS
from app.schemas.experiment_responses import (
    RESPONSE_SPEC,
    JobCommandReceiptRead,
    JobCommandResultRead,
    ResponseDefinitionRead,
    ResponseJobRead,
    ResponseJobResultRead,
    ResponseSpecMetricRead,
    SpecVersionV1Read,
    SpecVersionV2Read,
)
from app.schemas.retained_balance_results import balance_output_identity
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.command_receipts import CommandOutcome
from app.services.response_job_control import job_etag


def response_read(
    row: ExperimentResponseDefinition,
    version: ExperimentResponseSpecVersion,
    inputs: list[ResponseSpecMetricRead] | None = None,
) -> ResponseDefinitionRead:
    """Render a response definition with its active spec and metric pins."""
    decimal = lambda value: None if value is None else format(value, "f")  # noqa: E731
    spec = RESPONSE_SPEC.validate_json(json.dumps(version.spec))  # noqa: TID251 - Keeps the stored key order the editor shows.
    fields = dict(
        id=version.id,
        version=version.version,
        spec=spec,
        choices=(
            CHOICE_RECORDS.validate_json(json.dumps(version.choices))  # noqa: TID251
            if version.choices is not None
            else None
        ),
        spec_digest=version.spec_digest,
        method=version.method,
        metric_id=version.metric_id,
        output_unit_id=version.output_unit_id,
        output_dimensionless=version.output_dimensionless,
        created_at=version.created_at,
    )
    if isinstance(spec, ScientificSpecV1):
        active_spec = SpecVersionV1Read.model_validate(fields)
    else:
        unit, basis = balance_output_identity(spec.calculation.method)
        active_spec = SpecVersionV2Read.model_validate(
            dict(fields, inputs=inputs or [], output_unit_symbol=unit, output_basis=basis)
        )
    return ResponseDefinitionRead(
        id=row.id,
        label=row.label,
        position=row.position,
        objective=row.objective,
        target_value=decimal(row.target_value),
        range_low=decimal(row.range_low),
        range_high=decimal(row.range_high),
        is_primary=row.is_primary,
        analysis_scale=row.analysis_scale,
        retired_at=row.retired_at,
        active_spec=active_spec,
    )


def job_receipt(response: Response, outcome: CommandOutcome) -> JobCommandReceiptRead:
    """Render a response job command receipt and its response headers."""
    receipt = outcome.receipt
    result_id = receipt.result_id
    if result_id is None:
        raise ValueError(f"Response job receipt {receipt.id} has no result ID")
    apply_receipt_headers(response, receipt, replayed=outcome.replayed)
    revision = receipt.result_record_revision
    revision = None if revision is None else str(revision)
    if receipt.result_kind == "response_job":
        result = JobCommandResultRead(kind="response_job", id=result_id, control_revision=revision)
    else:
        result = JobCommandResultRead(
            kind="response_job_batch",
            id=result_id,
            record_revision=revision,
            context_revision=str(receipt.result_context_revision),
        )
    return command_receipt(receipt, JobCommandReceiptRead, result=result)


def job_read(subject: ResponseJob, job: Job) -> ResponseJobRead:
    """Render the current job controls and any retained analysis result."""
    return ResponseJobRead(
        id=subject.id,
        experiment_id=subject.experiment_id,
        batch_id=subject.batch_id,
        run_id=subject.run_id,
        response_id=subject.response_id,
        spec_version_id=subject.spec_version_id,
        state=job.state,
        failure_code=job.error_code,
        failure_detail=job.error_detail,
        attempt_count=job.attempt_count,
        control_revision=str(job.control_revision),
        etag=job_etag(job),
        cancel_requested_at=job.cancel_requested_at,
        created_at=subject.created_at,
        finished_at=job.finished_at,
        result=(
            ResponseJobResultRead(
                analysis_run_id=subject.analysis_run_id,
                analysis_result_id=subject.analysis_result_id,
            )
            if subject.analysis_run_id is not None and subject.analysis_result_id is not None
            else None
        ),
    )
