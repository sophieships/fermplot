"""Preserve corrected assay values and audit their removal during source replacement."""

from uuid import UUID

from sqlalchemy.orm import Session, undefer

from app.core.assay_rows import ParsedAssayRow, RepeatIdentity
from app.models.domain import AssayResult, AuditAction, DataSource, SampleImport, TargetType
from app.services.assay_reads import assay_value_snapshot
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext


def corrected_assays(
    db: Session, run_id: str, data_source_id: str
) -> dict[tuple[UUID, UUID, RepeatIdentity], AssayResult]:
    """Find corrected observations by their stable identity within this assay source."""
    return {
        (
            result.sample_id,
            result.measurement_type_id,
            (result.aliquot, result.injection, result.repeat_ordinal),
        ): result
        for result in db.query(AssayResult).filter(
            AssayResult.run_id == run_id,
            AssayResult.data_source_id == data_source_id,
            AssayResult.correction_history != [],
        )
    }


def matches_corrected_value(result: AssayResult, row: ParsedAssayRow, unit_id: UUID) -> bool:
    """Compare the file's reported value, bound and unit to the corrected observation."""
    return (row.value, row.value_text, row.censoring, unit_id) == (
        result.value_numeric,
        result.value_text,
        result.censoring,
        result.unit_id,
    )


def replace_assay_generation(
    db: Session, source: DataSource, job_id: UUID, ctx: AuditContext
) -> None:
    """Remove older results and import links, recording the evidence for each omitted correction."""
    older = db.query(AssayResult).filter(
        AssayResult.data_source_id == source.id,
        AssayResult.ingestion_job_id.is_distinct_from(job_id),
    )
    for result in (
        older.filter(AssayResult.correction_history != [])
        .options(undefer(AssayResult.correction_history))
        .order_by(AssayResult.id)
    ):
        stage_required_audit(
            db,
            ctx=ctx,
            action=AuditAction.DELETE,
            target_type=TargetType.ASSAY_RESULT,
            target_id=str(result.id),
            workspace_id=source.workspace_id,
            before={
                **assay_value_snapshot(result),
                "sample_id": str(result.sample_id),
                "run_id": str(result.run_id),
                "data_source_id": str(source.id),
                "correction_history": result.correction_history,
            },
            after={
                "reason": "Replacement file omitted this assay result",
                "ingestion_job_id": str(job_id),
            },
        )
    older.delete(synchronize_session=False)
    db.query(SampleImport).filter(
        SampleImport.data_source_id == source.id, SampleImport.ingestion_job_id != job_id
    ).delete(synchronize_session=False)
