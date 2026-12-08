"""Job command receipts and cancellation refusals shared by the job routes."""

from fastapi import Response

from app.api.command_routes import command_receipt
from app.api.refusals import TEXT, coded_refusal, refusal_responses
from app.core.commands import apply_receipt_headers
from app.kernel.wire import versioned_etag
from app.models.domain import TargetType
from app.schemas.experiment_responses import JobCommandReceiptRead, JobCommandResultRead
from app.services.command_receipts import CommandOutcome

JOB_CANCEL_RESPONSES = {
    **refusal_responses(428, "If-Match is required", coded_refusal("precondition_required")),
    **refusal_responses(
        412,
        "If-Match does not name the current job control revision",
        coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
    ),
}


def job_receipt(response: Response, outcome: CommandOutcome) -> JobCommandReceiptRead:
    """Return the retained job or batch reference from a job command."""
    receipt = outcome.receipt
    result_id = receipt.result_id
    if result_id is None:
        raise ValueError(f"Job receipt {receipt.id} has no result ID")
    revision = receipt.result_record_revision
    revision_text = None if revision is None else str(revision)
    kind = receipt.result_kind
    if kind == "response_job_batch":
        result = JobCommandResultRead(
            kind=kind,
            id=result_id,
            record_revision=revision_text,
            context_revision=str(receipt.result_context_revision),
        )
    else:
        result = JobCommandResultRead.model_validate(
            {"kind": kind, "id": result_id, "control_revision": revision_text}
        )
    etag = None
    if kind == TargetType.ARTIFACT_REQUEST and revision is not None:
        etag = versioned_etag(kind, result_id, revision)
    apply_receipt_headers(response, receipt, replayed=outcome.replayed, etag=etag)
    return command_receipt(receipt, JobCommandReceiptRead, result=result)
