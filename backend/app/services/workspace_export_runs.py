"""Run declarations and retained results builders for Workspace Bundle exports."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.ingestion_status import IngestionJobStatus
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    DataSource,
    IngestionJob,
    Run,
    RunCalibration,
    RunGasSource,
    RunOpeningAmount,
    RunSolution,
    RunVolumeSource,
    ScientificInputManifest,
)
from app.portable.fermplot.workspace_bundle_models import (
    RunClosureReceiptRecord,
    RunDeclarationsRecord,
    RunRetainedResultsRecord,
)
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.balance.closure_receipt import ledger_digest, ledger_from_result


def build_run_declarations(db: Session, run: Run) -> RunDeclarationsRecord:
    """Build ``runs/<run_id>/declarations.json``."""
    calibrations = (
        db.query(RunCalibration)
        .filter(RunCalibration.workspace_id == run.workspace_id, RunCalibration.run_id == run.id)
        .order_by(RunCalibration.declared_at, RunCalibration.id)
        .all()
    )
    gas_source = db.get(RunGasSource, run.id)
    opening_amounts = (
        db.query(RunOpeningAmount)
        .filter(
            RunOpeningAmount.workspace_id == run.workspace_id,
            RunOpeningAmount.run_id == run.id,
        )
        .order_by(RunOpeningAmount.species, RunOpeningAmount.id)
        .all()
    )
    solutions = (
        db.query(RunSolution)
        .options(selectinload(RunSolution.lines), selectinload(RunSolution.additions))
        .filter(RunSolution.workspace_id == run.workspace_id, RunSolution.run_id == run.id)
        .order_by(RunSolution.declared_at, RunSolution.id)
        .all()
    )
    volume_source = (
        db.query(RunVolumeSource)
        .filter(RunVolumeSource.workspace_id == run.workspace_id, RunVolumeSource.run_id == run.id)
        .first()
    )

    return RunDeclarationsRecord(
        run_id=run.id,
        operation_mode=run.operation_mode,
        operation_mode_origin=run.operation_mode_origin,
        ph_calibration_buffers=(
            [format(buf, "f") for buf in run.ph_calibration_buffers]
            if run.ph_calibration_buffers is not None
            else None
        ),
        do_calibration=run.do_calibration,
        scale_window=run.scale_window,
        calibrations=[
            {
                "id": str(c.id),
                "metric_id": str(c.metric_id),
                "g_per_l_per_unit": c.g_per_l_per_unit,
                "note": c.note,
                "actor_name": c.actor_name,
                "declared_at": c.declared_at.isoformat(),
            }
            for c in calibrations
        ],
        gas_source=gas_source.declaration if gas_source is not None else None,
        opening_amounts=[
            {
                "id": str(o.id),
                "species": o.species,
                "reason": o.reason,
                "actor_name": o.actor_name,
                "declared_at": o.declared_at.isoformat(),
            }
            for o in opening_amounts
        ],
        solutions=[
            {
                "id": str(s.id),
                "name": s.name,
                "channel_metric_id": (
                    str(s.channel_metric_id) if s.channel_metric_id is not None else None
                ),
                "rate_basis": s.rate_basis,
                "density_g_per_l": s.density_g_per_l,
                "density_source": s.density_source,
                "lot": s.lot,
                "resolution_g": s.resolution_g,
                "bottle_change_hours": s.bottle_change_hours,
                "actor_name": s.actor_name,
                "declared_at": s.declared_at.isoformat(),
                "lines": [
                    {
                        "id": str(line.id),
                        "position": line.position,
                        "species_code": line.species_code,
                        "nested_solution_id": (
                            str(line.nested_solution_id)
                            if line.nested_solution_id is not None
                            else None
                        ),
                        "value": line.value,
                        "unit_id": str(line.unit_id),
                        "used_by_cells": line.used_by_cells,
                        "density_g_per_l": line.density_g_per_l,
                        "density_source": line.density_source,
                    }
                    for line in s.lines
                ],
                "additions": [
                    {
                        "id": str(add.id),
                        "time_hours": add.time_hours,
                        "kind": add.kind,
                        "amount": add.amount,
                        "unit_id": str(add.unit_id),
                        "actor_name": add.actor_name,
                        "declared_at": add.declared_at.isoformat(),
                    }
                    for add in s.additions
                ],
            }
            for s in solutions
        ],
        volume_source=(
            {
                "id": str(volume_source.id),
                "source": volume_source.source,
                "reading": volume_source.reading,
                "metric_id": str(volume_source.metric_id),
                "broth_mass_tared": volume_source.broth_mass_tared,
                "density_form": volume_source.density_form,
                "density_metric_id": (
                    str(volume_source.density_metric_id)
                    if volume_source.density_metric_id is not None
                    else None
                ),
                "density_g_per_l": volume_source.density_g_per_l,
                "density_start_hours": volume_source.density_start_hours,
                "density_end_hours": volume_source.density_end_hours,
                "density_source": volume_source.density_source,
                "gas_and_evaporation": volume_source.gas_and_evaporation,
                "evaporation_metric_id": (
                    str(volume_source.evaporation_metric_id)
                    if volume_source.evaporation_metric_id is not None
                    else None
                ),
                "evaporation_g_per_h": volume_source.evaporation_g_per_h,
                "evaporation_source": volume_source.evaporation_source,
                "liquid_fraction": volume_source.liquid_fraction,
                "actor_name": volume_source.actor_name,
                "declared_at": volume_source.declared_at.isoformat(),
            }
            if volume_source is not None
            else None
        ),
    )


def _closure_receipt(
    arun: AnalysisRun,
    ares: AnalysisResult,
    manifest: ScientificInputManifest | None,
) -> RunClosureReceiptRecord | None:
    if manifest is None or not isinstance(ares.scalar_outputs, dict):
        return None
    if ares.scalar_outputs.get("method") != "closure:v1":
        return None
    try:
        balance = RetainedBalanceResult.model_validate_json(
            canonical_bytes(ares.scalar_outputs, UTF8_COMPACT)
        )
        ledger = ledger_from_result(balance, root_sha256=manifest.root_sha256)
    except (ValidationError, ValueError):
        return None
    return RunClosureReceiptRecord(
        analysis_run_id=arun.id,
        analysis_result_id=ares.id,
        ledger_digest=ledger_digest(ledger),
        ledger=ledger,
    )


def run_superseded_snapshot_jobs(db: Session, run: Run) -> list[IngestionJob]:
    """Return ingestion jobs for ``run`` that carry a persisted superseded snapshot."""
    return (
        db.query(IngestionJob)
        .join(DataSource, DataSource.id == IngestionJob.data_source_id)
        .filter(
            DataSource.workspace_id == run.workspace_id,
            DataSource.run_id == run.id,
            IngestionJob.superseded_snapshot_storage_key.is_not(None),
        )
        .order_by(IngestionJob.created_at, IngestionJob.id)
        .all()
    )


def _reprocessing_lineage(
    db: Session,
    run: Run,
    *,
    include_superseded_snapshots: bool,
) -> list[dict[str, Any]]:
    jobs = (
        db.query(IngestionJob)
        .join(DataSource, DataSource.id == IngestionJob.data_source_id)
        .filter(
            DataSource.workspace_id == run.workspace_id,
            DataSource.run_id == run.id,
            or_(
                IngestionJob.status == IngestionJobStatus.SUPERSEDED,
                IngestionJob.superseded_snapshot_storage_key.is_not(None),
            ),
        )
        .order_by(IngestionJob.created_at, IngestionJob.id)
        .all()
    )
    entries: list[dict[str, Any]] = []
    for job in jobs:
        has_snapshot = job.superseded_snapshot_storage_key is not None
        entries.append(
            {
                "job_id": str(job.id),
                "data_source_id": str(job.data_source_id),
                "status": job.status,
                "actor": job.actor,
                "release": job.release,
                "created_at": job.created_at.isoformat(),
                "started_at": job.started_at.isoformat() if job.started_at is not None else None,
                "completed_at": (
                    job.completed_at.isoformat() if job.completed_at is not None else None
                ),
                "snapshot": (
                    {
                        "format": job.superseded_snapshot_format,
                        "sha256": job.superseded_snapshot_sha256,
                        "bytes": job.superseded_snapshot_bytes,
                        "row_count": job.superseded_snapshot_row_count,
                        "parser_version": job.superseded_snapshot_parser_version,
                        "source_profile_revision": job.superseded_snapshot_source_profile_revision,
                        "bundled_member": (
                            f"runs/{run.id}/superseded/{job.id}.jsonl.gz"
                            if include_superseded_snapshots
                            else None
                        ),
                    }
                    if has_snapshot
                    else None
                ),
            }
        )
    return entries


def build_run_retained_results(
    db: Session,
    run: Run,
    *,
    include_superseded_snapshots: bool = False,
) -> RunRetainedResultsRecord:
    """Build ``runs/<run_id>/retained_results.json`` with analysis runs and closure receipts."""
    rows = (
        db.query(AnalysisRun, ScientificInputManifest)
        .options(selectinload(AnalysisRun.results))
        .outerjoin(
            ScientificInputManifest,
            ScientificInputManifest.id == AnalysisRun.input_manifest_id,
        )
        .filter(AnalysisRun.workspace_id == run.workspace_id, AnalysisRun.run_id == run.id)
        .order_by(AnalysisRun.created_at, AnalysisRun.id)
        .all()
    )
    exported_runs: list[dict[str, Any]] = []
    closure_receipts: list[RunClosureReceiptRecord] = []
    for arun, manifest in rows:
        ordered_results = sorted(arun.results, key=lambda r: (r.created_at, str(r.id)))
        for ares in ordered_results:
            receipt = _closure_receipt(arun, ares, manifest)
            if receipt is not None:
                closure_receipts.append(receipt)
        exported_runs.append(
            {
                "id": str(arun.id),
                "analysis_type": arun.analysis_type,
                "method_version": arun.method_version,
                "parameters": arun.parameters,
                "input_query": arun.input_query,
                "quality_filter": arun.quality_filter,
                "warnings": arun.warnings,
                "status": arun.status,
                "created_at": arun.created_at.isoformat(),
                "created_by": arun.created_by,
                "release": arun.release,
                "input_manifest": (
                    {
                        "id": str(manifest.id),
                        "schema_version": manifest.schema_version,
                        "root_sha256": manifest.root_sha256,
                        "acquisition_id": (
                            str(manifest.acquisition_id)
                            if manifest.acquisition_id is not None
                            else None
                        ),
                        "context": manifest.context,
                        "observed_count": manifest.observed_count,
                        "chunk_count": manifest.chunk_count,
                        "source_count": manifest.source_count,
                        "created_at": manifest.created_at.isoformat(),
                    }
                    if manifest is not None
                    else None
                ),
                "results": [
                    {
                        "id": str(ares.id),
                        "result_type": ares.result_type,
                        "measurement_type_id": (
                            str(ares.measurement_type_id)
                            if ares.measurement_type_id is not None
                            else None
                        ),
                        "variable_code": ares.variable_code,
                        "variable_display_name": ares.variable_display_name,
                        "scalar_outputs": ares.scalar_outputs,
                        "series_outputs": ares.series_outputs,
                        "window_outputs": ares.window_outputs,
                        "warnings": ares.warnings,
                        "catalogue_digest": ares.catalogue_digest,
                        "plan_approval_digest": ares.plan_approval_digest,
                        "created_at": ares.created_at.isoformat(),
                    }
                    for ares in ordered_results
                ],
            }
        )
    return RunRetainedResultsRecord(
        run_id=run.id,
        analysis_runs=exported_runs,
        closure_receipts=closure_receipts,
        reprocessing_lineage=_reprocessing_lineage(
            db,
            run,
            include_superseded_snapshots=include_superseded_snapshots,
        ),
    )
